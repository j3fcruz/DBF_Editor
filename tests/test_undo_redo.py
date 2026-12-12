"""Undo / Redo (Ctrl+Z, Ctrl+Y, Ctrl+Shift+Z) - per document, unsaved changes only.
Real DBF files, real MainWindow, real key presses (offscreen)."""
import dbf
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox, QLineEdit

from app import document_session
from app.main_window import MainWindow
from tests.conftest import make_table, read_disk


@pytest.fixture
def win(qtbot, db3_file, monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: shown.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    w.activateWindow()
    assert w._open_database(str(db3_file))
    w.table_view.setFocus()
    w.path = db3_file
    w.shown = shown
    return w


def press(w, key, mods=Qt.ControlModifier):
    QTest.keyClick(w.table_view, key, mods)


def ctrl_z(w):
    press(w, Qt.Key_Z)


def ctrl_y(w):
    press(w, Qt.Key_Y)


def set_cell(w, recno, field, value):
    m = w.table_model
    idx = w.proxy_model.mapFromSource(m.index(recno, m.field_names.index(field)))
    return w.proxy_model.setData(idx, value, Qt.EditRole)


def name(w, recno):
    return w.table_model.records[recno]["NAME"]


def test_shortcuts_are_registered(win):
    assert win.actions["undo"].shortcut().toString() == "Ctrl+Z"
    assert [k.toString() for k in win.actions["redo"].shortcuts()] == ["Ctrl+Y", "Ctrl+Shift+Z"]


def test_ctrl_z_and_ctrl_y_on_a_cell_edit(win):
    raw = win.path.read_bytes()
    assert not win.actions["undo"].isEnabled()
    assert set_cell(win, 1, "NAME", "Bobby")
    assert win.actions["undo"].isEnabled() and win.tabs.tabText(0).endswith("*")
    assert win.actions["undo"].text() == "&Undo edit of NAME in record #2"
    ctrl_z(win)
    assert name(win, 1) == "Bob"
    assert not win.active_session.is_modified and not win.tabs.tabText(0).endswith("*")
    assert win.actions["redo"].isEnabled() and not win.actions["undo"].isEnabled()
    assert win.current_recno() == 1                                  # undone record selected
    ctrl_y(win)
    assert name(win, 1) == "Bobby" and win.active_session.is_modified
    assert win.path.read_bytes() == raw                               # undo/redo never write
    assert win.save_file() and read_disk(win.path)[1]["NAME"] == "Bobby"


def test_ctrl_shift_z_also_redoes(win):
    set_cell(win, 0, "NAME", "Zed")
    ctrl_z(win)
    press(win, Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
    assert name(win, 0) == "Zed"


def test_multiple_steps_in_order_and_save_reflects_undo(win):
    set_cell(win, 0, "NAME", "A1")
    set_cell(win, 0, "NAME", "A2")
    set_cell(win, 1, "QTY", "77")
    ctrl_z(win)
    assert win.table_model.records[1]["QTY"] == 10 and name(win, 0) == "A2"
    ctrl_z(win)
    assert name(win, 0) == "A1"
    ctrl_y(win)
    assert name(win, 0) == "A2" and win.table_model.records[1]["QTY"] == 10
    assert win.save_file()
    disk = read_disk(win.path)
    assert disk[0]["NAME"] == "A2" and disk[1]["QTY"] == 10            # undone change NOT saved


def test_undo_add_and_duplicate_records(win):
    win.add_record()
    win.active_view.select_recno(0)
    win.duplicate_record()
    assert win.active_session.record_count == 5
    ctrl_z(win)                                                       # duplicate gone
    assert win.active_session.record_count == 4 and win.proxy_model.rowCount() == 4
    ctrl_z(win)                                                       # added row gone
    assert win.active_session.record_count == 3 and not win.active_session.is_modified
    ctrl_y(win); ctrl_y(win)
    assert win.active_session.record_count == 5 and name(win, 4) == "Alice"
    assert win.save_file()
    disk = read_disk(win.path)
    assert len(disk) == 5 and disk[4]["NOTE"] == "first memo"


def test_multi_row_delete_is_one_step(win):
    s = win.active_session
    assert s.delete_records([0, 2])[0]
    assert win.proxy_model.rowCount() == 1
    assert win.actions["undo"].text() == "&Undo delete of 2 record(s)"
    ctrl_z(win)
    assert not any(s.table_model.deleted) and win.proxy_model.rowCount() == 3
    ctrl_y(win)
    assert s.table_model.deleted == [True, False, True]


def test_record_editor_change_is_one_step(win):
    from app.dialogs.record_editor import RecordEditorDialog
    dlg = RecordEditorDialog(win.active_session, 1, win)
    dlg.widgets["NAME"].setText("Robert")
    dlg.widgets["QTY"].setText("5")
    dlg.widgets["NOTE"].setPlainText("new memo")
    dlg._save()
    ctrl_z(win)
    rec = win.table_model.records[1]
    assert rec["NAME"] == "Bob" and rec["QTY"] == 10 and rec["NOTE"] == "line1\nline2"
    assert not win.active_session.is_modified


def test_new_edit_clears_redo(win):
    set_cell(win, 0, "NAME", "One")
    ctrl_z(win)
    assert win.actions["redo"].isEnabled()
    set_cell(win, 0, "NAME", "Two")
    assert not win.actions["redo"].isEnabled()
    ctrl_y(win)
    assert name(win, 0) == "Two"


def test_rejected_edit_is_not_an_undo_step(win):
    assert not set_cell(win, 0, "AMT", "abc")
    assert not win.actions["undo"].isEnabled()


def test_history_is_cleared_by_save_discard_and_reload(win):
    set_cell(win, 0, "NAME", "Saved")
    assert win.save_file()
    assert not win.actions["undo"].isEnabled()                       # history = unsaved changes only
    ctrl_z(win)
    assert read_disk(win.path)[0]["NAME"] == "Saved" and name(win, 0) == "Saved"
    set_cell(win, 0, "NAME", "Gone")
    ctrl_z(win)
    assert win.actions["redo"].isEnabled()
    win.reload_active()
    assert not win.actions["redo"].isEnabled()


def test_undo_restores_value_after_sort_and_filter(win):
    tv = win.table_view
    tv.sortByColumn(win.table_model.field_names.index("NAME"), Qt.DescendingOrder)
    win.search_input.setText("b"); win.search_records()
    assert win.proxy_model.setData(win.proxy_model.index(0, 0), "Bert", Qt.EditRole)   # Bob (record 2)
    ctrl_z(win)
    assert name(win, 1) == "Bob" and name(win, 0) == "Alice"


def test_undo_is_per_document(win, tmp_path):
    other = make_table(tmp_path / "other.dbf", "vfp")
    win.open_paths([str(other)])
    sa, sb = win.sessions()
    win.tabs.setCurrentIndex(0); set_cell(win, 0, "NAME", "A edit")
    win.tabs.setCurrentIndex(1); set_cell(win, 0, "NAME", "B edit")
    win.table_view.setFocus()
    ctrl_z(win)                                                       # undoes B only
    assert sb.table_model.records[0]["NAME"] == "Alice" and sa.table_model.records[0]["NAME"] == "A edit"
    assert not win.actions["undo"].isEnabled()                       # B has nothing left
    win.tabs.setCurrentIndex(0)
    assert win.actions["undo"].isEnabled() and win.actions["redo"].isEnabled() is False


def test_ctrl_z_in_open_cell_editor_undoes_typing_only(win):
    set_cell(win, 2, "NAME", "Earlier")                               # a document change exists
    idx = win.proxy_model.mapFromSource(win.table_model.index(0, 0))
    win.table_view.setCurrentIndex(idx)
    win.table_view.edit(idx)
    editor = win.table_view.viewport().findChildren(QLineEdit)[0]
    editor.selectAll()
    QTest.keyClicks(editor, "Typed")
    QTest.keyClick(editor, Qt.Key_Z, Qt.ControlModifier)              # line-edit undo
    assert name(win, 2) == "Earlier"                                  # document change untouched
    assert editor.text() != "Typed"


def test_read_only_document_has_no_undo(qtbot, db3_file, monkeypatch):
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(document_session, "probe_writable", lambda p: "locked")
    w = MainWindow(); qtbot.addWidget(w)
    w._open_database(str(db3_file))
    assert not w.actions["undo"].isEnabled() and not w.actions["redo"].isEnabled()
    w.undo(); w.redo()                                                # harmless no-ops
    assert not w.active_session.is_modified


def test_redo_refused_if_file_changed_on_disk(win):
    set_cell(win, 0, "NAME", "Mine")
    ctrl_z(win)                                                       # back to clean, snapshot dropped
    t = dbf.Table(str(win.path)); t.open(dbf.READ_WRITE)
    with t[1] as r:
        r.NAME = "Theirs"
    t.close()
    ctrl_y(win)
    assert name(win, 0) == "Alice" and not win.active_session.is_modified
    assert win.shown and "changed on disk" in win.shown[-1]
    assert win.actions["redo"].isEnabled()                           # still available after reload decision


def test_undo_everything_drops_snapshot(win):
    s = win.active_session
    set_cell(win, 0, "NAME", "x")
    base = s._base_dir
    assert base.exists()
    ctrl_z(win)
    assert s._base_dir is None and not base.exists()
    ctrl_y(win)
    assert s._base_dir is not None and s._base_dir.exists()
