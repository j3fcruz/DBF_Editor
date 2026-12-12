"""Multi-document workspace tests - real DBF files, real MainWindow (offscreen)."""
import gc
import os
import weakref
from decimal import Decimal
from pathlib import Path

import dbf
import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QMessageBox

from app import document_session
from app.document_session import DBFDocumentSession
from app.main_window import MainWindow
from app.selftest import MULTI_EXPECTED, make_acceptance_files, verify_multi
from app.workspace_search import WorkspaceSearchPanel
from tests.conftest import make_table, read_disk


@pytest.fixture
def files(tmp_path):
    a = make_table(tmp_path / "customers.dbf", "db3")
    b = make_table(tmp_path / "products.dbf", "vfp")
    t = dbf.Table(str(tmp_path / "inventory.dbf"), "ITEM C(10); QTY N(6,0)", codepage="cp850")
    t.open(dbf.READ_WRITE)
    for i in range(4):
        t.append({"ITEM": f"ITEM{i}", "QTY": i})
    t.close()
    return a, b, tmp_path / "inventory.dbf"


@pytest.fixture
def win(qtbot, monkeypatch):
    shown = {"warning": [], "information": []}
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: shown["warning"].append(a[2]))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown["information"].append(a[2]))
    w = MainWindow()
    qtbot.addWidget(w)
    w.shown = shown
    return w


def edit(w, session, recno, field, value):
    w.tabs.setCurrentIndex(w.index_of(session))
    m = session.table_model
    idx = session.proxy_model.mapFromSource(m.index(recno, m.field_names.index(field)))
    return session.proxy_model.setData(idx, value, Qt.EditRole)


def flush_deletes():
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    gc.collect()


# ================================================================ lifecycle

def test_open_one_and_many(win, files):
    a, b, c = files
    assert win._open_database(str(a)) and win.tabs.count() == 1
    report = win.open_paths([str(b), str(c)])
    assert [r[1] for r in report] == ["opened", "opened"]
    assert win.tabs.count() == 3 and win.active_session.display_name == "inventory.dbf"
    assert win.stack.currentWidget() is win.tabs


def test_duplicate_paths_activate_existing_tab(win, files, tmp_path, monkeypatch):
    a, b, _ = files
    win.open_paths([str(a), str(b)])
    monkeypatch.chdir(tmp_path)
    link = tmp_path / "link.dbf"
    try:
        os.symlink(a, link)
    except (OSError, NotImplementedError) as e:      # Windows needs Developer Mode / admin for symlinks
        pytest.skip(f"symlinks not permitted here: {e}")
    for variant in ["customers.dbf", str(a.parent / ".." / a.parent.name / "customers.dbf"), str(link)]:
        r = win.open_paths([variant])
        assert r[0][1] == "already_open", variant
        assert win.tabs.count() == 2 and win.active_session.file_path.name == "customers.dbf"


def test_hard_link_detected_as_same_file(win, files, tmp_path):
    a, _, _ = files
    hl = tmp_path / "hard.dbf"
    os.link(a, hl)
    win.open_paths([str(a)])
    assert win.open_paths([str(hl)])[0][1] == "already_open" and win.tabs.count() == 1


def test_same_filename_in_different_folders(win, tmp_path):
    (tmp_path / "north").mkdir(); (tmp_path / "south").mkdir()
    n = make_table(tmp_path / "north" / "sales.dbf", "db3")
    s = make_table(tmp_path / "south" / "sales.dbf", "db3")
    win.open_paths([str(n), str(s)])
    assert win.tabs.count() == 2
    titles = [win.tabs.tabText(i) for i in range(2)]
    assert titles == ["sales.dbf — north", "sales.dbf — south"]
    assert win.tabs.tabToolTip(0).startswith(str(n)) and win.tabs.tabToolTip(1).startswith(str(s))
    s1, s2 = win.sessions()
    assert edit(win, s1, 0, "NAME", "North only")
    assert win.save_all()
    assert read_disk(n)[0]["NAME"] == "North only" and read_disk(s)[0]["NAME"] == "Alice"


def test_one_bad_file_does_not_stop_the_others(win, files, tmp_path):
    a, b, c = files
    bad = tmp_path / "broken.dbf"
    bad.write_bytes(b"garbage" * 10)
    win.open_paths([str(a)])
    report = win.open_paths([str(b), str(bad), str(tmp_path / "missing.dbf"), str(c)])
    assert [r[1] for r in report] == ["opened", "failed", "failed", "opened"]
    assert win.tabs.count() == 3                                  # a stays open too
    msg = win.shown["warning"][-1]
    assert "Opened: products.dbf, inventory.dbf" in msg
    assert "broken.dbf was not opened" in msg and "missing.dbf was not opened" in msg


def test_switch_close_close_all_and_reopen(win, files):
    a, b, c = files
    win.open_paths([str(a), str(b), str(c)])
    win.tabs.setCurrentIndex(0)
    assert win.active_session.display_name == "customers.dbf"
    assert win.close_tab(1) and [s.display_name for s in win.sessions()] == ["customers.dbf", "inventory.dbf"]
    win.reopen_closed()
    assert win.active_session.display_name == "products.dbf" and win.tabs.count() == 3
    assert win.close_all() and win.tabs.count() == 0
    assert win.stack.currentWidget() is win.empty_state
    win.reopen_closed()
    assert win.tabs.count() == 1


def test_drag_and_drop_opens_dbf_files_only(win, files, tmp_path, qtbot):
    a, b, _ = files
    txt = tmp_path / "notes.txt"; txt.write_text("x")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(a)), QUrl.fromLocalFile(str(txt)), QUrl.fromLocalFile(str(b))])
    ev = QDropEvent(QPointF(10, 10), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    win.dropEvent(ev)
    qtbot.waitUntil(lambda: win.tabs.count() == 2, timeout=2000)
    assert sorted(s.display_name for s in win.sessions()) == ["customers.dbf", "products.dbf"]


def test_close_other_and_right(win, files, modal_guard):
    a, b, c = files
    win.open_paths([str(a), str(b), str(c)])
    assert win.close_to_right(0) and win.tabs.count() == 1
    win.open_paths([str(b), str(c)])
    assert win.close_others(1) and [s.display_name for s in win.sessions()] == ["products.dbf"]


# ================================================================ independent state

def test_sessions_share_nothing(win, files):
    win.open_paths([str(p) for p in files])
    s = win.sessions()
    for attr in ("engine", "table_model", "proxy_model", "ops"):
        assert len({id(getattr(x, attr)) for x in s}) == 3, attr
    assert len({id(win.view_for(x).table_view) for x in s}) == 3
    assert [x.encoding for x in s] == ["cp1252", "cp1252", "cp850"]
    assert s[0].table_model.field_names != s[2].table_model.field_names


def test_code_page_rules_are_per_document(win, files):
    a, _, c = files
    win.open_paths([str(a), str(c)])
    sa, sc = win.sessions()
    assert sa.set_value(0, "NAME", "5 €")[0]                 # € exists in cp1252
    ok, msg = sc.set_value(0, "ITEM", "5 €")                  # ... not in cp850
    assert not ok and "cp850" in msg
    assert sa.is_modified and not sc.is_modified


def test_selection_filter_sort_are_per_document(win, files):
    a, b, _ = files
    win.open_paths([str(a), str(b)])
    sa, sb = win.sessions()
    va, vb = win.view_for(sa), win.view_for(sb)
    win.tabs.setCurrentIndex(0)
    va.select_recno(2)
    va.search_input.setText("bob"); va.search_records()
    va.table_view.sortByColumn(sa.table_model.field_names.index("NAME"), Qt.DescendingOrder)
    win.tabs.setCurrentIndex(1)
    vb.select_recno(0)
    assert sb.proxy_model.rowCount() == 3 and vb.table_view.sorted_by_record
    win.tabs.setCurrentIndex(0)
    assert sa.proxy_model.rowCount() == 1 and va.search_input.text() == "bob"
    assert not va.table_view.sorted_by_record
    assert vb.current_recno() == 0 and va.current_recno() in (1, None)  # A's selected row 3 was filtered out


def test_dirty_and_error_state_are_per_document(win, files, monkeypatch):
    a, b, _ = files
    win.open_paths([str(a), str(b)])
    sa, sb = win.sessions()
    assert edit(win, sa, 0, "NAME", "A1")
    assert sa.is_modified and not sb.is_modified
    assert win.tabs.tabText(0).endswith("*") and not win.tabs.tabText(1).endswith("*")
    assert not edit(win, sb, 0, "AMT", "oops")                # rejected in B
    assert not sb.is_modified and sa.is_modified
    assert sb.last_error == "" and sa.last_error == ""


# ================================================================ cross-document safety

def test_cross_document_edit_save_reopen(win, files, qtbot):
    a, b, _ = files
    win.open_paths([str(a), str(b)])
    sa, sb = win.sessions()
    raw_b = b.read_bytes()
    assert edit(win, sa, 1, "NAME", "Cust edit")
    assert edit(win, sb, 0, "QTY", "77")
    win.tabs.setCurrentIndex(0)
    assert sa.table_model.records[1]["NAME"] == "Cust edit"
    assert win.save_file()                                       # saves A only
    assert read_disk(a)[1]["NAME"] == "Cust edit"
    assert b.read_bytes() == raw_b and sb.is_modified            # B untouched
    raw_a = a.read_bytes()
    win.tabs.setCurrentIndex(1)
    assert win.save_file()
    assert a.read_bytes() == raw_a                               # A untouched by B's save
    assert win.close_all()
    w2 = MainWindow(); qtbot.addWidget(w2)
    w2.open_paths([str(a), str(b)])
    ra, rb = w2.sessions()
    assert ra.table_model.records[1]["NAME"] == "Cust edit" and ra.table_model.records[0]["NAME"] == "Alice"
    assert rb.table_model.records[0]["QTY"] == 77 and rb.table_model.records[1]["QTY"] == 10


# ================================================================ save behaviour

def test_save_all_saves_only_modified_documents(win, files):
    a, b, c = files
    win.open_paths([str(a), str(b), str(c)])
    sa, sb, sc = win.sessions()
    edit(win, sa, 0, "NAME", "Changed A")
    edit(win, sc, 0, "QTY", "9")
    stat_b = b.stat()
    raw_b = b.read_bytes()
    assert win.save_all()
    assert b.read_bytes() == raw_b and b.stat().st_mtime_ns == stat_b.st_mtime_ns and b.stat().st_ino == stat_b.st_ino
    assert read_disk(a)[0]["NAME"] == "Changed A" and read_disk(c)[0]["QTY"] == 9
    assert not any(s.is_modified for s in win.sessions())


def test_save_all_with_one_failure_reports_and_keeps_changes(win, files, monkeypatch):
    a, b, c = files
    win.open_paths([str(a), str(b), str(c)])
    sa, sb, sc = win.sessions()
    edit(win, sa, 0, "NAME", "A ok")
    edit(win, sb, 0, "NAME", "B fails")
    edit(win, sc, 0, "QTY", "5")
    raw_b = b.read_bytes()
    real = document_session.replace_file_set

    def fail_for_b(new, target, work):
        if Path(target).name == "products.dbf":
            raise PermissionError(32, "The process cannot access the file because it is being used by another process")
        return real(new, target, work)
    monkeypatch.setattr(document_session, "replace_file_set", fail_for_b)
    assert win.save_all() is False                                    # never reported as complete
    msg = win.shown["warning"][-1]
    assert "Saved: customers.dbf, inventory.dbf" in msg and "NOT saved" in msg and "products.dbf" in msg
    assert b.read_bytes() == raw_b                                    # failed file byte-identical
    assert sb.is_modified and sb.table_model.records[0]["NAME"] == "B fails"   # changes kept
    assert not sa.is_modified and not sc.is_modified
    assert read_disk(a)[0]["NAME"] == "A ok" and read_disk(c)[0]["QTY"] == 5
    assert win.tabs.count() == 3 and win.tabs.tabText(1).endswith("*")
    monkeypatch.setattr(document_session, "replace_file_set", real)
    assert win.save_all() and read_disk(b)[0]["NAME"] == "B fails"    # retry works


def test_failure_mid_replay_leaves_file_untouched(win, files, monkeypatch):
    a, _, _ = files
    win.open_paths([str(a)])
    s = win.active_session
    edit(win, s, 0, "NAME", "First")
    edit(win, s, 1, "NAME", "Second")
    raw = a.read_bytes()
    calls = {"n": 0}
    real = DBFDocumentSession._apply

    def flaky(eng, op):
        calls["n"] += 1
        if calls["n"] == 2:
            return False, "simulated disk error"
        return real(eng, op)
    monkeypatch.setattr(DBFDocumentSession, "_apply", staticmethod(flaky))
    r = s.save()
    assert not r.ok and "nothing was changed on disk" in r.message
    assert a.read_bytes() == raw and s.is_modified and len(s.ops) == 2
    assert not list(a.parent.glob(".phd-dbf-work-*"))


def test_file_locked_after_editing(win, files, monkeypatch):
    a, _, _ = files
    win.open_paths([str(a)])
    s = win.active_session
    edit(win, s, 0, "NAME", "Mine")
    raw = a.read_bytes()
    monkeypatch.setattr(document_session, "probe_writable", lambda p: "Another program has it locked.")
    assert not win.save_file()
    assert "locked" in win.shown["warning"][-1] and "Save As" in win.shown["warning"][-1]
    assert a.read_bytes() == raw and s.is_modified


def test_read_only_document_in_workspace(win, files, monkeypatch):
    a, b, _ = files
    monkeypatch.setattr(document_session, "probe_writable",
                        lambda p: "read-only" if Path(p).name == "products.dbf" else None)
    win.open_paths([str(a), str(b)])
    sa, sb = win.sessions()
    assert sb.read_only and not sa.read_only
    assert not edit(win, sb, 0, "NAME", "x") and edit(win, sa, 0, "NAME", "x")
    win.tabs.setCurrentIndex(1)
    assert not win.actions["add_row"].isEnabled()
    win.tabs.setCurrentIndex(0)
    assert win.actions["add_row"].isEnabled()
    assert win.save_all() and read_disk(a)[0]["NAME"] == "x"


def test_save_as_with_pending_changes_leaves_original(win, files, tmp_path):
    a, _, _ = files
    win.open_paths([str(a)])
    s = win.active_session
    edit(win, s, 0, "NAME", "Copy only")
    raw = a.read_bytes()
    ok, msg = win.save_copy_as(tmp_path / "copy.dbf")
    assert ok, msg
    assert a.read_bytes() == raw
    assert read_disk(tmp_path / "copy.dbf")[0]["NAME"] == "Copy only"
    assert s.file_path == tmp_path / "copy.dbf" and not s.is_modified
    assert read_disk(tmp_path / "copy.dbf")[1]["NOTE"] == "line1\nline2"     # memo copied


# ================================================================ external changes

def external_edit(path, recno, name):
    t = dbf.Table(str(path)); t.open(dbf.READ_WRITE)
    with t[recno] as r:
        r.NAME = name
    t.close()


def test_external_change_blocks_save_and_keeps_both(win, files, modal_guard):
    a, _, _ = files
    win.open_paths([str(a)])
    s = win.active_session
    edit(win, s, 0, "NAME", "Mine")
    external_edit(a, 1, "Theirs")
    assert s.changed_on_disk()
    modal_guard.answer = QMessageBox.Cancel
    assert not win.save_file()
    assert any("changed by another program" in c for c in modal_guard.calls)
    assert read_disk(a)[1]["NAME"] == "Theirs" and read_disk(a)[0]["NAME"] == "Alice"
    assert s.is_modified and s.table_model.records[0]["NAME"] == "Mine"


def test_external_change_save_as_keeps_both(win, files, tmp_path, monkeypatch, modal_guard):
    from PySide6.QtWidgets import QFileDialog
    a, _, _ = files
    win.open_paths([str(a)])
    s = win.active_session
    edit(win, s, 0, "NAME", "Mine")
    external_edit(a, 1, "Theirs")

    def choose_save_as(box):
        for b in box.buttons():
            if b.text() == "Save As...":
                b.click()
                return QMessageBox.Ok
        return QMessageBox.Cancel
    modal_guard.answer = choose_save_as
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "mine.dbf"), ""))
    assert win.save_file()
    assert read_disk(a)[1]["NAME"] == "Theirs"
    assert read_disk(tmp_path / "mine.dbf")[0]["NAME"] == "Mine"


def test_external_change_detected_without_timestamp_change(win, files):
    a, _, _ = files
    win.open_paths([str(a)])
    s = win.active_session
    st = a.stat()
    raw = bytearray(a.read_bytes())
    hdr = int.from_bytes(raw[8:10], "little")
    raw[hdr + 1:hdr + 6] = b"Zelda"                       # same size, content changed
    a.write_bytes(bytes(raw))
    os.utime(a, ns=(st.st_atime_ns, st.st_mtime_ns))      # restore the timestamp
    assert a.stat().st_mtime_ns == st.st_mtime_ns and a.stat().st_size == st.st_size
    assert s.changed_on_disk()


def test_external_change_on_clean_document_offers_reload(win, files, monkeypatch):
    a, _, _ = files
    win.open_paths([str(a)])
    s = win.active_session
    external_edit(a, 0, "Reloaded")
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    assert win.check_external_change(s) == "reloaded"
    assert s.table_model.records[0]["NAME"] == "Reloaded"
    assert win.check_external_change(s) is None             # no repeated prompt


def test_external_change_on_dirty_document_keeps_edits(win, files):
    a, _, _ = files
    win.open_paths([str(a)])
    s = win.active_session
    edit(win, s, 2, "NAME", "Unsaved")
    external_edit(a, 0, "Theirs")
    assert win.check_external_change(s) == "kept"
    assert "unsaved change" in win.shown["warning"][-1]
    assert s.table_model.records[2]["NAME"] == "Unsaved" and s.is_modified


# ================================================================ closing

def test_tab_close_cancel_discard_save(win, files, modal_guard):
    a, b, c = files
    win.open_paths([str(a), str(b), str(c)])
    sa, sb, sc = win.sessions()
    raw_a = a.read_bytes()
    edit(win, sa, 0, "NAME", "Pending A")
    modal_guard.answer = QMessageBox.Cancel
    assert not win.close_tab(0) and win.tabs.count() == 3 and sa.is_modified
    modal_guard.answer = QMessageBox.Discard
    assert win.close_tab(0) and win.tabs.count() == 2 and a.read_bytes() == raw_a
    edit(win, sb, 0, "NAME", "Pending B")
    modal_guard.answer = QMessageBox.Save
    assert win.close_tab(win.index_of(sb)) and read_disk(b)[0]["NAME"] == "Pending B"
    assert "unsaved change" in modal_guard.calls[0]


def test_exit_with_unsaved_changes_lists_documents(win, files, modal_guard):
    a, b, c = files
    win.open_paths([str(a), str(b), str(c)])
    sa, sb, sc = win.sessions()
    edit(win, sa, 0, "NAME", "A")
    edit(win, sc, 0, "QTY", "4")
    modal_guard.answer = QMessageBox.Cancel
    win.close()
    assert win.tabs.count() == 3 and sa.is_modified            # cancelled: nothing closed or lost
    summary = modal_guard.calls[-1]
    assert "2 documents have unsaved changes" in summary
    assert "customers.dbf" in summary and "inventory.dbf" in summary and "products.dbf" not in summary
    modal_guard.answer = QMessageBox.Save
    win.close()
    assert win.tabs.count() == 0
    assert read_disk(a)[0]["NAME"] == "A" and read_disk(c)[0]["QTY"] == 4


def test_exit_save_all_failure_keeps_window_and_document(win, files, modal_guard, monkeypatch):
    a, b, _ = files
    win.open_paths([str(a), str(b)])
    sa, sb = win.sessions()
    edit(win, sa, 0, "NAME", "A")
    edit(win, sb, 0, "NAME", "B")
    monkeypatch.setattr(document_session, "probe_writable",
                        lambda p: "locked" if Path(p).name == "products.dbf" else None)
    modal_guard.answer = QMessageBox.Save
    win.close()
    assert win.tabs.count() == 2 and sb.is_modified            # not closed, not lost
    assert not sa.is_modified and read_disk(a)[0]["NAME"] == "A"
    assert "NOT saved" in win.shown["warning"][-1]


def test_close_all_discard_closes_everything(win, files, modal_guard):
    a, b, _ = files
    win.open_paths([str(a), str(b)])
    raw = a.read_bytes()
    edit(win, win.sessions()[0], 0, "NAME", "x")
    modal_guard.answer = QMessageBox.Discard
    assert win.close_all() and win.tabs.count() == 0 and a.read_bytes() == raw


# ================================================================ search

def test_search_active_vs_all(win, files):
    a, b, c = files
    win.open_paths([str(a), str(b)])
    win.tabs.setCurrentIndex(0)
    active = win.search_panel.run("bob", WorkspaceSearchPanel.SCOPE_ACTIVE)
    everywhere = win.search_panel.run("bob", WorkspaceSearchPanel.SCOPE_ALL)
    assert {h.file_name for h in active} == {"customers.dbf"}
    assert {h.file_name for h in everywhere} == {"customers.dbf", "products.dbf"}
    assert all(h.field == "NAME" and h.recno == 1 for h in everywhere)


def test_search_includes_unsaved_edits(win, files):
    a, b, _ = files
    win.open_paths([str(a), str(b)])
    edit(win, win.sessions()[1], 2, "NAME", "Needle")
    hits = win.search_panel.run("needle", WorkspaceSearchPanel.SCOPE_ALL)
    assert [(h.file_name, h.recno) for h in hits] == [("products.dbf", 2)]


def test_navigate_to_result_in_sorted_and_filtered_document(win, files):
    a, b, _ = files
    win.open_paths([str(a), str(b)])
    sa, sb = win.sessions()
    vb = win.view_for(sb)
    win.tabs.setCurrentIndex(1)
    vb.table_view.sortByColumn(sb.table_model.field_names.index("NAME"), Qt.DescendingOrder)
    hits = win.search_panel.run("chlo", WorkspaceSearchPanel.SCOPE_ALL)
    hit = next(h for h in hits if h.file_name == "products.dbf")
    win.tabs.setCurrentIndex(0)
    assert win.go_to_hit(hit) == ""
    assert win.active_session is sb and win.current_recno() == 2
    assert win.table_view.currentIndex().column() == sb.table_model.field_names.index("NAME")
    assert not vb.table_view.sorted_by_record                 # sorting preserved
    # now filter B so the target is hidden: navigation clears the filter and says so
    vb.search_input.setText("alice"); vb.search_records()
    hit_bob = next(h for h in win.search_panel.run("bob", WorkspaceSearchPanel.SCOPE_ALL)
                   if h.file_name == "products.dbf")
    note = win.go_to_hit(hit_bob)
    assert "filter was cleared" in note and win.current_recno() == 1


def test_navigate_to_deleted_record_reveals_it(win, files):
    a, _, _ = files
    win.open_paths([str(a)])
    s = win.active_session
    s.delete_records([1])
    hit = win.search_panel.run("bob", WorkspaceSearchPanel.SCOPE_ALL)[0]
    assert hit.deleted
    note = win.go_to_hit(hit)
    assert "deleted records are now shown" in note and win.current_recno() == 1
    assert win.show_deleted_action.isChecked()


# ================================================================ resources

def _open_fds_for(paths):
    fd_dir = Path("/proc/self/fd")
    if not fd_dir.exists():
        pytest.skip("needs /proc to inspect file handles")
    targets = {str(Path(p).resolve()) for p in paths}
    found = []
    for fd in fd_dir.iterdir():
        try:
            if os.readlink(fd) in targets:
                found.append(os.readlink(fd))
        except OSError:
            pass
    return found


def test_close_releases_handles_and_objects(win, tmp_path):
    paths = []
    for i in range(6):
        paths.append(make_table(tmp_path / f"t{i}.dbf", "db3" if i % 2 else "vfp"))
    all_files = paths + [p.with_suffix(".dbt") for p in paths] + [p.with_suffix(".fpt") for p in paths]
    win.open_paths([str(p) for p in paths])
    assert _open_fds_for(all_files)                               # files are held while open
    refs = [weakref.ref(s) for s in win.sessions()]
    view_refs = [weakref.ref(win.view_for(s)) for s in win.sessions()]
    assert win.close_all()
    flush_deletes()
    assert _open_fds_for(all_files) == []                         # every handle released
    assert all(r() is None for r in refs), "stale document sessions remain"
    assert all(r() is None for r in view_refs), "stale document views remain"
    assert win.find_session(path=paths[0]) is None and win.sessions() == []


def test_repeated_open_close_does_not_accumulate(win, files):
    for _ in range(5):
        win.open_paths([str(p) for p in files])
        assert win.close_all()
    flush_deletes()
    alive = [o for o in gc.get_objects() if isinstance(o, DBFDocumentSession) and not o.closed]
    assert alive == []


# ================================================================ acceptance (spec §16)

def test_acceptance_three_documents_save_all_relaunch(qtbot, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    files = make_acceptance_files(tmp_path)
    before = {p.name: read_disk(p) for p in files}
    w = MainWindow(); qtbot.addWidget(w)
    assert [r[1] for r in w.open_paths([str(p) for p in files])] == ["opened"] * 3
    assert w.tabs.count() == 3
    s = w.sessions()
    assert [x.record_count for x in s] == [5, 5, 5]
    assert [x.table_model.field_names[0] for x in s] == ["CUSTNO", "SKU", "ITEM"]
    for i, name in enumerate(MULTI_EXPECTED):
        for (recno, field), value in MULTI_EXPECTED[name]["edits"].items():
            assert edit(w, s[i], recno, field, value)
    assert s[0].append_record({"NAME": "New Customer"})[0]
    assert s[1].delete_records([4])[0]
    hits = w.search_panel.run("P003", WorkspaceSearchPanel.SCOPE_ALL)
    w.tabs.setCurrentIndex(0)
    w.go_to_hit(next(h for h in hits if h.file_name == "inventory.dbf"))
    assert w.active_session is s[2] and w.current_recno() == 2
    for k in range(9):
        w.tabs.setCurrentIndex(k % 3)
    assert s[0].table_model.records[1]["NAME"] == "Customer Two (edited)"
    assert s[1].table_model.records[1]["DESCR"] == "Product 2"
    assert all(read_disk(p) == before[p.name] for p in files)      # nothing saved yet
    assert w.save_all() and w.close_all()
    w.close()
    # relaunch
    w2 = MainWindow(); qtbot.addWidget(w2)
    assert [r[1] for r in w2.open_paths([str(p) for p in files])] == ["opened"] * 3
    problems = verify_multi(tmp_path, {n: [({k: v for k, v in r.items() if k != "_deleted"}, r["_deleted"])
                                           for r in rows] for n, rows in before.items()})
    assert problems == []


def test_external_change_overwrite_with_my_version_backs_up_theirs(win, files, modal_guard):
    a, _, _ = files
    win.open_paths([str(a)])
    s = win.active_session
    edit(win, s, 0, "NAME", "Mine")
    external_edit(a, 1, "Theirs")

    def overwrite(box):
        next(b for b in box.buttons() if b.text() == "Overwrite with My Version").click()
        return QMessageBox.Ok
    modal_guard.answer = overwrite
    assert win.save_file()
    disk = read_disk(a)
    assert disk[0]["NAME"] == "Mine" and disk[1]["NAME"] == "Bob"        # my version exactly
    backups = win.backup_manager.list_backups(a)
    assert backups and backups[0].reason == "before save"
    from core.dbf_engine import DBFEngine
    e = DBFEngine(); e.open(str(backups[0].path / a.name), read_only=True)
    assert e.get_record(1)["NAME"] == "Theirs"                            # their version recoverable
    e.close()


def test_first_edit_refused_when_file_changed_since_load(win, files):
    a, _, _ = files
    win.open_paths([str(a)])
    s = win.active_session
    external_edit(a, 1, "Theirs")
    ok, msg = s.set_value(0, "NAME", "Mine")
    assert not ok and "Reload" in msg and not s.is_modified
    assert s.reload() and s.set_value(0, "NAME", "Mine")[0]
    assert s.table_model.records[1]["NAME"] == "Theirs"


def test_base_snapshot_is_private_and_removed(win, files):
    a, _, _ = files
    win.open_paths([str(a)])
    s = win.active_session
    assert s._base_dir is None
    edit(win, s, 0, "NAME", "x")
    base = s._base_dir
    assert base is not None and base.exists() and (base / a.name).exists()
    if os.name == "posix":
        assert (base.stat().st_mode & 0o077) == 0                         # mkdtemp: owner-only
    assert win.save_file() and not base.exists() and s._base_dir is None
    edit(win, s, 0, "NAME", "y")
    base2 = s._base_dir
    assert win.close_tab(0)                     # modal guard answers Discard
    assert not base2.exists()


def test_snapshot_removed_when_window_destroyed_without_closing(qtbot, files, monkeypatch, modal_guard):
    a, _, _ = files
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    w = MainWindow()
    w.open_paths([str(a)])
    s = w.active_session
    assert s.set_value(0, "NAME", "pending")[0]
    base = s._base_dir
    assert base.exists()
    modal_guard.answer = QMessageBox.Cancel
    w.close()                                   # user cancels: window stays open
    assert base.exists()
    del s
    w.deleteLater()                             # destroyed without the close path
    w = None
    flush_deletes()
    assert not base.exists()


class FakeSessionManager:
    def __init__(self, interaction):
        self.interaction, self.cancelled, self.released = interaction, False, False

    def allowsInteraction(self):
        return self.interaction

    def release(self):
        self.released = True

    def cancel(self):
        self.cancelled = True


def test_windows_session_end_asks_and_can_cancel(win, files, modal_guard):
    from app.application import DBFEditorApplication
    a, _, _ = files
    win.open_paths([str(a)])
    raw = a.read_bytes()
    edit(win, win.active_session, 0, "NAME", "Pending")
    app_like = type("A", (), {"main_window": win})()

    modal_guard.answer = QMessageBox.Cancel
    m = FakeSessionManager(interaction=True)
    DBFEditorApplication._on_commit_data(app_like, m)
    assert m.cancelled and "unsaved change" in modal_guard.calls[-1]       # logoff cancelled

    m = FakeSessionManager(interaction=False)                              # no interaction allowed
    DBFEditorApplication._on_commit_data(app_like, m)
    assert not m.cancelled and a.read_bytes() == raw and win.active_session.is_modified

    modal_guard.answer = QMessageBox.Save
    m = FakeSessionManager(interaction=True)
    DBFEditorApplication._on_commit_data(app_like, m)
    assert not m.cancelled and read_disk(a)[0]["NAME"] == "Pending"