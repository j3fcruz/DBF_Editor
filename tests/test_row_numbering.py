"""Visible row numbering is the on-screen position (1..N), independent of
physical DBF record numbers. Real 30-record DBF, real MainWindow (offscreen)."""
import dbf
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from app.main_window import MainWindow
from tests.conftest import read_disk


@pytest.fixture
def thirty(tmp_path):
    p = tmp_path / "THIRTY.DBF"
    t = dbf.Table(str(p), "ID N(5,0); NAME C(20); AMT N(8,2)", codepage="cp1252")
    t.open(dbf.READ_WRITE)
    for i in range(1, 31):
        t.append({"ID": i, "NAME": f"Item {i:02d}", "AMT": i * 1.5})
    t.close()
    return p


@pytest.fixture
def win(qtbot, thirty, monkeypatch):
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    w = MainWindow()
    qtbot.addWidget(w)
    assert w._open_database(str(thirty))
    return w


def shown_numbers(w):
    """Exactly what the vertical header paints: its model is the proxy."""
    header = w.table_view.verticalHeader()
    model = header.model()
    return [model.headerData(i, Qt.Vertical, Qt.DisplayRole) for i in range(header.count())]


def physical(w):
    return [w.proxy_model.recno_for_proxy_row(r) for r in range(w.proxy_model.rowCount())]


def seq(n):
    return [str(i) for i in range(1, n + 1)]


def delete_last_two_and_add(w):
    s = w.active_session
    ok, _ = s.delete_records([28, 29])                 # records 29 and 30
    assert ok
    ok, _, recno = s.append_record({"ID": "31", "NAME": "New item"})
    assert ok
    return recno


def test_1_initial_numbering(win):
    assert shown_numbers(win) == seq(30)


def test_2_delete_last_two(win):
    win.active_session.delete_records([28, 29])
    assert shown_numbers(win) == seq(28)


def test_3_insert_after_deletion(win):
    recno = delete_last_two_and_add(win)
    assert shown_numbers(win) == seq(29)
    row = physical(win).index(recno)
    assert shown_numbers(win)[row] == "29"              # the new record shows 29
    assert recno == 30                                  # ... at physical position 31


def test_4_physical_identity_unchanged(win, thirty):
    before = thirty.read_bytes()
    hdr, rl = int.from_bytes(before[8:10], "little"), int.from_bytes(before[10:12], "little")
    delete_last_two_and_add(win)
    assert physical(win) == list(range(28)) + [30]      # identity: physical record numbers
    m = win.active_session.table_model
    assert m.deleted[28] and m.deleted[29] and len(m.records) == 31
    tip = win.proxy_model.headerData(28, Qt.Vertical, Qt.ToolTipRole)
    assert tip == "Row 29 — record #31 in the file"
    assert win.save_file()
    disk = read_disk(thirty)
    assert len(disk) == 31                              # no PACK: deleted records still in the file
    assert disk[28]["_deleted"] and disk[29]["_deleted"] and not disk[30]["_deleted"]
    assert [r["ID"] for r in disk] == list(range(1, 31)) + [31]
    after = thirty.read_bytes()
    for i in range(30):                                 # every original record byte-identical,
        a, b = before[hdr + i * rl:hdr + (i + 1) * rl], after[hdr + i * rl:hdr + (i + 1) * rl]
        if i in (28, 29):
            assert b[:1] == b"*" and a[1:] == b[1:]     # ... except the deletion flag of 29/30
        else:
            assert a == b


def test_5_save_close_reopen(win, thirty, qtbot, monkeypatch):
    delete_last_two_and_add(win)
    assert win.save_file() and win.close_all()
    w2 = MainWindow()
    qtbot.addWidget(w2)
    assert w2._open_database(str(thirty))
    assert shown_numbers(w2) == seq(29)
    assert physical(w2) == list(range(28)) + [30]
    w2.show_deleted_action.setChecked(True)             # deleted records still there, numbered in place
    assert shown_numbers(w2) == seq(31)


def test_6_sorting_and_filtering(win):
    delete_last_two_and_add(win)
    tv = win.table_view
    tv.sortByColumn(win.table_model.field_names.index("NAME"), Qt.DescendingOrder)
    assert shown_numbers(win) == seq(29)
    assert physical(win)[0] == 30                       # "New item" first, still record #31
    tv.toggle_record_number_sort()                      # No. ascending
    tv.toggle_record_number_sort()                      # No. descending
    assert shown_numbers(win) == seq(29) and physical(win)[0] == 30
    win.search_input.setText("Item 1")
    win.search_records()                                 # "Item 10".."Item 19" (names are zero-padded)
    assert win.proxy_model.rowCount() == 10 and shown_numbers(win) == seq(10)
    win.clear_search()
    assert shown_numbers(win) == seq(29)


def test_numbering_follows_reload_and_switching_documents(win, thirty, tmp_path):
    other = tmp_path / "other.dbf"
    t = dbf.Table(str(other), "X C(3)")
    t.open(dbf.READ_WRITE)
    for _ in range(5):
        t.append({"X": "a"})
    t.close()
    delete_last_two_and_add(win)
    assert win.save_file()
    win.open_paths([str(other)])
    assert shown_numbers(win) == seq(5)
    win.tabs.setCurrentIndex(0)
    assert shown_numbers(win) == seq(29)
    win.reload_active()
    assert shown_numbers(win) == seq(29)


def test_status_bar_shows_row_and_physical_record(win):
    recno = delete_last_two_and_add(win)
    win.active_view.select_recno(recno)
    win._update_status()
    assert win.status_parts["selected"].text().startswith("Row 29 (record #31)")
