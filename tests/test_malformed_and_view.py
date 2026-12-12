"""
Regression tests for:
 * crash 'could not convert string to float: b'.'' on legacy files
 * model left in beginResetModel after a load error
 * corner "No." header sorts by record number asc/desc
 * files open in record-number order (not column 0 descending)
 * live search, fitted column widths, trailing spaces in character fields
"""
import shutil

import dbf
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QAbstractButton

from app.main_window import MainWindow
from core.dbf_engine import DBFEngine
from core.validation import UnreadableValue
from tests.conftest import read_disk


def make_malformed(path):
    """Records whose numeric/date bytes the dbf library cannot parse, written
    byte-for-byte as legacy programs leave them."""
    t = dbf.Table(str(path), "NAME C(10); AMT N(10,2); QTY N(5,0); DT D; NOTE M", codepage="cp1252")
    t.open(dbf.READ_WRITE)
    t.append({"NAME": "good", "AMT": 1.5, "QTY": 2, "NOTE": "memo one"})
    t.append({"NAME": "blankdot", "NOTE": "memo two"})
    t.append({"NAME": "garbage", "NOTE": "memo three"})
    t.close()
    raw = bytearray(path.read_bytes())
    hdr = int.from_bytes(raw[8:10], "little")
    rl = int.from_bytes(raw[10:12], "little")
    r1, r2 = hdr + rl, hdr + 2 * rl
    raw[r1 + 11:r1 + 21] = b"         ."      # AMT '.'  -> blank
    raw[r1 + 26:r1 + 34] = b"00000000"        # DT zeros -> blank
    raw[r2 + 11:r2 + 21] = b"      12,5"      # AMT comma decimal -> unreadable
    raw[r2 + 21:r2 + 26] = b"  abc"           # QTY letters -> unreadable
    raw[r2 + 26:r2 + 34] = b"2024XX01"        # DT garbage -> unreadable
    path.write_bytes(raw)
    return path


@pytest.fixture
def bad_file(tmp_path):
    return make_malformed(tmp_path / "ANNA6.DBF")


def record_bytes(path, recno):
    raw = path.read_bytes()
    hdr = int.from_bytes(raw[8:10], "little")
    rl = int.from_bytes(raw[10:12], "little")
    return raw[hdr + recno * rl: hdr + (recno + 1) * rl]


def test_dbf_library_itself_cannot_read_this_file(bad_file):
    t = dbf.Table(str(bad_file)); t.open(dbf.READ_ONLY)
    with pytest.raises(ValueError):
        t[1]["AMT"]
    t.close()


def test_engine_reads_malformed_values(bad_file):
    e = DBFEngine()
    assert e.open(str(bad_file))
    recs = e.get_records()
    assert recs[1]["AMT"] is None and recs[1]["DT"] is None          # '.' and zeros = blank
    assert isinstance(recs[2]["QTY"], UnreadableValue) and recs[2]["QTY"] == "abc"
    assert recs[2]["AMT"] == "12,5" and recs[2]["DT"] == "2024XX01"
    assert e.unreadable_count == 3
    e.close()


def test_editing_other_field_keeps_malformed_bytes(bad_file):
    before = record_bytes(bad_file, 2)
    e = DBFEngine(); e.open(str(bad_file))
    ok, msg = e.update_field(2, "NAME", "renamed")
    e.close()
    assert ok, msg
    after = record_bytes(bad_file, 2)
    assert after[11:34] == before[11:34]                 # AMT, QTY, DT bytes untouched


def test_replacing_malformed_value(bad_file):
    e = DBFEngine(); e.open(str(bad_file))
    assert e.update_field(2, "QTY", "7")[0]
    assert e.update_field(2, "DT", "2024-05-01")[0]
    e.close()
    e = DBFEngine(); e.open(str(bad_file))
    rec = e.get_record(2)
    assert rec["QTY"] == 7 and str(rec["DT"]) == "2024-05-01"
    assert rec["AMT"] == "12,5"                           # still untouched
    e.close()


def test_duplicate_keeps_raw_bytes_and_gets_own_memo(bad_file):
    e = DBFEngine(); e.open(str(bad_file))
    assert e.duplicate_record(2)
    assert e.update_field(3, "NOTE", "changed copy memo")[0]
    e.close()
    assert record_bytes(bad_file, 3)[11:34] == record_bytes(bad_file, 2)[11:34]
    e = DBFEngine(); e.open(str(bad_file))
    assert e.get_record(2)["NOTE"] == "memo three"        # original memo not overwritten
    assert e.get_record(3)["NOTE"] == "changed copy memo"
    e.close()


def test_migration_refuses_to_drop_unreadable_values(bad_file, tmp_path):
    from core.backup_manager import BackupManager
    from core.migration_engine import MigrationEngine
    from core.dbf_engine import DBFField
    raw = bad_file.read_bytes()
    e = DBFEngine(); e.open(str(bad_file))
    ok, msg = MigrationEngine(e, BackupManager(str(tmp_path / "b"))).add_field(DBFField("X", "C", 3))
    e.close()
    assert not ok and "lose data" in msg
    assert bad_file.read_bytes() == raw


@pytest.fixture
def win(qtbot, monkeypatch):
    infos, warnings = [], []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: infos.append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warnings.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    w = MainWindow()
    qtbot.addWidget(w)
    w.infos, w.warnings = infos, warnings
    return w


def test_gui_opens_malformed_file(win, bad_file, qtbot):
    assert win._open_database(str(bad_file))
    assert win.proxy_model.rowCount() == 3
    m = win.table_model
    qty = m.index(2, m.field_names.index("QTY"))
    assert m.data(qty) == "abc"
    assert m.data(qty, Qt.ForegroundRole) is not None
    assert "could not be read" in m.data(qty, Qt.ToolTipRole)
    assert m.data(m.index(1, m.field_names.index("AMT"))) == ""
    assert win.infos and "3 value(s)" in win.infos[-1]


def test_load_error_does_not_leave_model_half_reset(win, db3_file, monkeypatch, qtbot):
    # the model loads through get_records_with_deleted (single pass); fail the real loader
    monkeypatch.setattr(DBFEngine, "get_records_with_deleted", lambda *a, **k: 1 / 0)
    assert not win._open_database(str(db3_file))
    assert win.warnings and "was not opened" in win.warnings[-1] and "ZeroDivisionError" in win.warnings[-1]
    assert win.tabs.count() == 0
    monkeypatch.undo()
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    assert win._open_database(str(db3_file))               # window still usable
    assert win.proxy_model.rowCount() == 3


def recnos_in_view(w):
    return [w.proxy_model.recno_for_proxy_row(r) for r in range(w.proxy_model.rowCount())]


def test_opens_in_record_number_order(win, db3_file):
    win._open_database(str(db3_file))
    assert recnos_in_view(win) == [0, 1, 2]
    assert win.proxy_model.headerData(0, Qt.Vertical) == "1"


def test_no_header_sorts_by_record_number_both_ways(win, db3_file, qtbot):
    win._open_database(str(db3_file))
    corner = win.table_view.findChild(QAbstractButton)
    win.table_view.sortByColumn(win.table_model.field_names.index("NAME"), Qt.DescendingOrder)
    win.table_view._on_header_clicked(0)
    assert recnos_in_view(win) == [2, 1, 0]                 # Chloé, Bob, Alice
    corner.click()
    assert recnos_in_view(win) == [0, 1, 2]                 # No. lowest -> highest
    corner.click()
    assert recnos_in_view(win) == [2, 1, 0]                 # highest -> lowest
    corner.click()
    assert recnos_in_view(win) == [0, 1, 2]
    assert not win.table_view.selectionModel().hasSelection()   # no longer "select all"
    assert "No. 1 → N" in win.info_label.text()


def test_record_sort_survives_edit_and_add(win, db3_file):
    win._open_database(str(db3_file))
    win.table_view.sort_by_record_number(Qt.DescendingOrder)
    win.add_record()
    assert recnos_in_view(win) == [3, 2, 1, 0]


def test_live_search(win, db3_file, qtbot):
    win._open_database(str(db3_file))
    qtbot.keyClicks(win.search_input, "bo")
    qtbot.waitUntil(lambda: win.proxy_model.rowCount() == 1, timeout=2000)
    assert recnos_in_view(win) == [1]
    win.search_input.clear()
    qtbot.waitUntil(lambda: win.proxy_model.rowCount() == 3, timeout=2000)
    # changing the field selector re-applies the search too
    win.search_input.setText("12.50")
    win.search_field.setCurrentText("AMT")
    qtbot.waitUntil(lambda: win.proxy_model.rowCount() == 1, timeout=2000)


def test_columns_fit_their_content(win, tmp_path):
    t = dbf.Table(str(tmp_path / "w.dbf"), "DESC C(60); TCO N(14,2)", codepage="cp1252")
    t.open(dbf.READ_WRITE)
    t.append({"DESC": "ALUMINUM INGOT ADC-1 (LOCAL) EXTRA LONG DESCRIPTION", "TCO": 2196042.55})
    t.close()
    win._open_database(str(tmp_path / "w.dbf"))
    fm = win.table_view.fontMetrics()
    from app.table_view import MAX_COLUMN_WIDTH      # columns are deliberately capped; text wider
    for col, text in [(0, "ALUMINUM INGOT ADC-1 (LOCAL) EXTRA LONG DESCRIPTION"), (1, "2196042.55")]:
        # than the cap (font dependent: 612 px on Windows) is elided, not given an unbounded column
        assert win.table_view.columnWidth(col) >= min(fm.horizontalAdvance(text), MAX_COLUMN_WIDTH)


def test_trailing_spaces_are_not_counted_in_character_width(db3_file):
    e = DBFEngine(); e.open(str(db3_file))
    ok, msg = e.update_field(0, "NAME", "0123456789 ")     # 10 chars + trailing space
    e.close()
    assert ok, msg
    assert read_disk(db3_file)[0]["NAME"] == "0123456789"