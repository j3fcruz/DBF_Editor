"""GUI integration tests: a real MainWindow on real DBF files (offscreen).

Editing is buffered per document: every edit test checks the disk is
UNCHANGED before File > Save and changed exactly as expected after it."""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QApplication, QAbstractItemView, QDialog, QLineEdit
from PySide6.QtTest import QTest

from app.main_window import MainWindow
from tests.conftest import read_disk


@pytest.fixture
def window(qtbot, db3_file, monkeypatch):
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warnings.append(a[2]))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    w = MainWindow()
    qtbot.addWidget(w)
    assert w._open_database(str(db3_file))
    w.warnings = warnings
    w.path = db3_file
    yield w
    w.close()


def col(w, name):
    return w.table_model.field_names.index(name)


def proxy_index(w, recno, name):
    src = w.table_model.index(recno, col(w, name))
    return w.proxy_model.mapFromSource(src)


def saved(w):
    """Save the active document and return the file contents."""
    assert w.save_file(), w.last_error
    assert not w.active_session.is_modified
    return read_disk(w.path)


def test_window_displays_records(window):
    w = window
    assert w.proxy_model.rowCount() == 3
    assert w.proxy_model.data(proxy_index(w, 0, "AMT")) == "12.50"
    assert w.proxy_model.data(proxy_index(w, 0, "DT")) == "2024-01-02"
    assert w.proxy_model.data(proxy_index(w, 0, "OK")) == "T"
    assert w.proxy_model.data(proxy_index(w, 1, "NOTE")) == "line1 …"


def test_real_keyboard_edit_then_save(window, qtbot):
    w = window
    w.show()
    before = read_disk(w.path)
    idx = proxy_index(w, 1, "NAME")
    w.table_view.setCurrentIndex(idx)
    w.table_view.edit(idx)
    editors = w.table_view.viewport().findChildren(QLineEdit)
    assert editors, "no cell editor opened"
    editor = editors[0]
    editor.selectAll()
    QTest.keyClicks(editor, "Bobby")
    QTest.keyClick(editor, Qt.Key_Return)
    qtbot.waitUntil(lambda: w.proxy_model.data(idx) == "Bobby", timeout=2000)
    assert w.active_session.is_modified and w.tabs.tabText(0).endswith(" *")
    assert read_disk(w.path) == before                       # nothing written yet
    assert saved(w)[1]["NAME"] == "Bobby"
    assert not w.tabs.tabText(0).endswith("*")
    assert w.writes_this_session == 1
    assert not w.warnings


@pytest.mark.parametrize("field,value,expected", [
    ("AMT", "99.95", 99.95),
    ("QTY", "42", 42),
    ("OK", "F", False),
])
def test_cell_edit_types(window, field, value, expected):
    w = window
    assert w.proxy_model.setData(proxy_index(w, 0, field), value, Qt.EditRole)
    assert read_disk(w.path)[0][field] != expected
    assert saved(w)[0][field] == expected


def test_edit_after_sort_targets_correct_record(window):
    w = window
    w.table_view.sortByColumn(col(w, "NAME"), Qt.DescendingOrder)   # Chloé, Bob, Alice
    top = w.proxy_model.index(0, col(w, "AMT"))
    assert w.proxy_model.data(w.proxy_model.index(0, col(w, "NAME"))) == "Chloé"
    assert w.proxy_model.setData(top, "1.11", Qt.EditRole)
    disk = saved(w)
    assert disk[2]["AMT"] == 1.11 and disk[0]["AMT"] == 12.5


def test_edit_after_filter_targets_correct_record(window):
    w = window
    w.search_input.setText("bob")
    w.search_records()
    assert w.proxy_model.rowCount() == 1
    assert w.proxy_model.setData(w.proxy_model.index(0, col(w, "QTY")), "77", Qt.EditRole)
    disk = saved(w)
    assert disk[1]["QTY"] == 77 and disk[0]["QTY"] == 3


def test_invalid_edit_rejected_shows_error_and_keeps_value(window):
    w = window
    before = read_disk(w.path)
    idx = proxy_index(w, 0, "NAME")
    assert not w.proxy_model.setData(idx, "x" * 11, Qt.EditRole)
    assert w.warnings and "width is 10" in w.warnings[-1]
    assert w.proxy_model.data(idx) == "Alice"
    assert not w.active_session.is_modified                 # a rejected edit never marks modified
    assert not w.tabs.tabText(0).endswith("*")
    assert read_disk(w.path) == before
    assert w.writes_this_session == 0


def test_click_does_not_change_anything(window, qtbot):
    w = window
    w.show()
    raw = w.path.read_bytes()
    rect = w.table_view.visualRect(proxy_index(w, 0, "NAME"))
    QTest.mouseClick(w.table_view.viewport(), Qt.LeftButton, pos=rect.center())
    assert w.path.read_bytes() == raw
    assert not w.active_session.is_modified and not w.warnings


def test_memo_not_inline_editable(window):
    w = window
    assert not (w.proxy_model.flags(proxy_index(w, 0, "NOTE")) & Qt.ItemIsEditable)


def test_add_duplicate_delete_restore_rows(window):
    w = window
    w.add_record()
    assert w.active_session.record_count == 4 and len(read_disk(w.path)) == 3

    w.table_view.clearSelection()
    w.table_view.selectRow(proxy_index(w, 0, "NAME").row())
    w.duplicate_record()

    w.table_view.clearSelection()
    w.table_view.setSelectionMode(QAbstractItemView.MultiSelection)
    w.table_view.selectRow(proxy_index(w, 1, "NAME").row())
    w.table_view.selectRow(proxy_index(w, 2, "NAME").row())
    w.delete_record()
    assert w.proxy_model.rowCount() == 3            # deleted rows hidden
    disk = saved(w)
    assert len(disk) == 5 and disk[4]["NAME"] == "Alice" and disk[4]["NOTE"] == "first memo"
    assert disk[1]["_deleted"] and disk[2]["_deleted"] and not disk[0]["_deleted"]

    w.show_deleted_action.setChecked(True)
    assert w.proxy_model.rowCount() == 5
    w.table_view.clearSelection()
    w.table_view.selectRow(proxy_index(w, 1, "NAME").row())
    w.undelete_record()
    assert not saved(w)[1]["_deleted"]


def test_edit_deleted_row_blocked(window):
    w = window
    ok, _ = w.active_session.delete_records([0])
    assert ok
    w.show_deleted_action.setChecked(True)
    assert not (w.proxy_model.flags(proxy_index(w, 0, "NAME")) & Qt.ItemIsEditable)
    # even a direct write (bypassing the view's flags) is refused by the session
    assert not w.proxy_model.setData(proxy_index(w, 0, "NAME"), "Nope", Qt.EditRole)
    assert "deleted" in w.warnings[-1]


def test_record_editor_dialog_applies_all_types(window):
    from app.dialogs.record_editor import RecordEditorDialog
    w = window
    dlg = RecordEditorDialog(w.active_session, 1, w)
    dlg.widgets["NAME"].setText("Robert")
    dlg.widgets["DT"].setText("2020-02-29")
    dlg.widgets["OK"].setCurrentText("T")
    dlg.widgets["NOTE"].setPlainText("multi\nline\nmemo")
    dlg._save()
    assert dlg.result() == QDialog.Accepted
    assert read_disk(w.path)[1]["NAME"] == "Bob"             # applied, not saved yet
    rec = saved(w)[1]
    assert rec["NAME"] == "Robert" and str(rec["DT"]) == "2020-02-29" and rec["OK"] is True
    assert rec["NOTE"] == "multi\nline\nmemo"


def test_record_editor_rejects_invalid_and_stays_open(window):
    from app.dialogs.record_editor import RecordEditorDialog
    w = window
    dlg = RecordEditorDialog(w.active_session, 0, w)
    dlg.widgets["NAME"].setText("ok")
    dlg.widgets["AMT"].setText("abc")
    dlg._save()
    assert dlg.result() != QDialog.Accepted
    assert not w.active_session.is_modified                 # all-or-nothing: NAME not applied either
    assert w.active_session.table_model.records[0]["NAME"] == "Alice"


def test_refresh_and_save_without_changes(window):
    w = window
    raw = w.path.read_bytes()
    assert w.save_file()                                     # nothing to save: file untouched
    assert w.path.read_bytes() == raw
    w.refresh()
    assert w.proxy_model.rowCount() == 3


def test_gui_csv_import(window, tmp_path):
    from services.csv_service import CSVService
    w = window
    src = tmp_path / "in.csv"
    src.write_text("Customer Name,Total\nAna,5.5\n", encoding="utf-8")
    plan = CSVService.plan_import(str(src))
    out = tmp_path / "in.dbf"
    w._finish_import(plan, "cp1252", str(out))
    assert w.current_file == out and w.tabs.count() == 2      # opened in its own tab
    assert w.proxy_model.rowCount() == 1
    # TOTAL was inferred as N(5,1) from the data: extra decimals are refused, not rounded
    assert not w.proxy_model.setData(w.proxy_model.index(0, 1), "6.25", Qt.EditRole)
    assert "decimal places" in w.warnings[-1]
    assert w.proxy_model.setData(w.proxy_model.index(0, 1), "6.5", Qt.EditRole)
    assert w.save_file()
    assert read_disk(out)[0]["TOTAL"] == 6.5


def test_import_dialog_builds_plan(qtbot, tmp_path):
    from app.dialogs.import_dialog import ImportDialog
    from services.csv_service import CSVService
    src = tmp_path / "d.csv"
    src.write_text("Name,Qty\nA,1\n", encoding="utf-8")
    dlg = ImportDialog("Import CSV", lambda enc, cp: CSVService.plan_import(str(src), enc, codepage=cp))
    qtbot.addWidget(dlg)
    assert dlg.schema.rowCount() == 2
    dlg.schema.item(0, 1).setText("CUSTOMER")
    dlg._accept()
    assert dlg.result() == QDialog.Accepted
    assert [f.name for f in dlg.plan.fields] == ["CUSTOMER", "QTY"]


def test_gui_add_column_via_migration(window):
    from core.dbf_engine import DBFField
    w = window
    assert w._run_migration(w.migration_engine.add_field, DBFField("CITY", "C", 20))
    assert "CITY" in w.table_model.field_names
    assert w.proxy_model.setData(proxy_index(w, 0, "CITY"), "Manila", Qt.EditRole)
    assert saved(w)[0]["CITY"] == "Manila"


def test_add_column_with_unsaved_changes_saves_first(window):
    from core.dbf_engine import DBFField
    w = window
    w.proxy_model.setData(proxy_index(w, 0, "NAME"), "Pending", Qt.EditRole)
    assert w._run_migration(w.migration_engine.add_field, DBFField("X", "C", 2))
    disk = read_disk(w.path)
    assert disk[0]["NAME"] == "Pending" and "X" in disk[0]


def test_closing_window_with_open_editor_asks_and_saves(window, modal_guard):
    w = window
    w.show()
    idx = proxy_index(w, 0, "NAME")
    w.table_view.setCurrentIndex(idx)
    w.table_view.edit(idx)
    editor = w.table_view.viewport().findChildren(QLineEdit)[0]
    editor.setText("Pending")
    modal_guard.answer = QMessageBox.Save
    w.close()
    assert modal_guard.calls and "unsaved change" in modal_guard.calls[-1]
    assert read_disk(w.path)[0]["NAME"] == "Pending"
