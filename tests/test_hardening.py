"""Security / integrity hardening tests (real files, no mocked DBF engine)."""
import json
import logging
import os
import shutil
import time

import dbf
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from core.backup_manager import BackupManager
from core.dbf_engine import DBFEngine, DBFField
from core.integrity_validator import inspect_dbf
from core.safe_files import WORK_PREFIX, find_leftovers
from tests.conftest import make_table, read_disk

IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0


# ------------------------------------------------------------ original bug

def test_regression_original_dbferror_and_fix(db3_file):
    """The reported error came from assigning a field outside `with`/Process().
    Show the library still forbids it, and the engine's path works and persists."""
    t = dbf.Table(str(db3_file)); t.open(dbf.READ_WRITE)
    with pytest.raises(dbf.DbfError, match="unable to modify fields individually"):
        t[0]["NAME"] = "direct"
    t.close()
    e = DBFEngine(); e.open(str(db3_file))
    assert e.update_field(0, "NAME", "via engine") == (True, "Saved")
    e.close()
    assert read_disk(db3_file)[0]["NAME"] == "via engine"


# ---------------------------------------------------- structural validation

def corrupt(path, **changes):
    raw = bytearray(path.read_bytes())
    for offset, value in changes.get("bytes", {}).items():
        raw[offset:offset + len(value)] = value
    if "truncate" in changes:
        raw = raw[:changes["truncate"]]
    if "append" in changes:
        raw += changes["append"]
    path.write_bytes(bytes(raw))


def test_truncated_file_refused(db3_file):
    corrupt(db3_file, truncate=db3_file.stat().st_size - 30)
    e = DBFEngine()
    assert not e.open(str(db3_file))
    assert "truncated" in e.last_error and "complete records" in e.last_error


def test_missing_memo_file_refused_with_name(db3_file):
    db3_file.with_suffix(".dbt").unlink()
    e = DBFEngine()
    assert not e.open(str(db3_file))
    assert "memo file" in e.last_error and "LEGACY.DBT" in e.last_error.upper()


@pytest.mark.parametrize("change,fragment", [
    ({"bytes": {0: b"\x6e"}}, "Not a supported DBF"),
    ({"bytes": {8: b"\x05\x00"}}, "Header length"),
    ({"bytes": {10: b"\x07\x00"}}, "add up to"),
    ({"truncate": 20}, "too small"),
])
def test_malformed_headers_refused(db3_file, change, fragment):
    corrupt(db3_file, **change)
    e = DBFEngine()
    assert not e.open(str(db3_file))
    assert fragment in e.last_error


def test_invalid_deletion_marker_and_extra_bytes_warn_but_open(db3_file):
    hdr = int.from_bytes(db3_file.read_bytes()[8:10], "little")
    corrupt(db3_file, bytes={hdr: b"X"}, append=b"\x00" * 10)
    e = DBFEngine()
    assert e.open(str(db3_file))
    assert any("deletion marker" in w for w in e.open_warnings)
    assert any("unexpected bytes" in w for w in e.open_warnings)
    e.close()


def test_unsupported_field_type_refused(db3_file):
    raw = db3_file.read_bytes()
    corrupt(db3_file, bytes={32 + 11: b"Z"})          # first field's type byte
    e = DBFEngine()
    assert not e.open(str(db3_file)) and "unsupported type" in e.last_error


def test_empty_table(tmp_path):
    p = tmp_path / "empty.dbf"
    e = DBFEngine()
    assert e.create(str(p), [DBFField("A", "C", 5)])
    e.close()
    assert inspect_dbf(p).ok
    e = DBFEngine(); assert e.open(str(p))
    assert e.get_records() == []
    assert e.append_record({"A": "x"})[0]
    e.close()
    assert read_disk(p)[0]["A"] == "x"


def test_large_table_open_and_edit_last_record(tmp_path):
    p = tmp_path / "big.dbf"
    t = dbf.Table(str(p), "ID N(8,0); NAME C(30); AMT N(12,2)", codepage="cp1252")
    t.open(dbf.READ_WRITE)
    for i in range(20000):
        t.append({"ID": i, "NAME": f"name {i}", "AMT": i / 4})
    t.close()
    start = time.perf_counter()
    e = DBFEngine(); assert e.open(str(p))
    rows = e.get_records()
    elapsed = time.perf_counter() - start
    assert len(rows) == 20000
    assert e.update_field(19999, "NAME", "last")[0]
    e.close()
    assert read_disk(p)[19999]["NAME"] == "last"
    assert read_disk(p)[19998]["NAME"] == "name 19998"
    assert elapsed < 30, elapsed


# ---------------------------------------------------- read-only / locked

def test_locked_or_unwritable_file_opens_read_only(db3_file, monkeypatch):
    """Simulates Windows sharing violation / no write permission (the dbf
    library raises when opening for write)."""
    real_open = dbf.Table.open

    def deny_write(self, mode=dbf.READ_WRITE):
        if mode == dbf.READ_WRITE:
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return real_open(self, mode)
    monkeypatch.setattr(dbf.Table, "open", deny_write)
    raw = db3_file.read_bytes()
    e = DBFEngine()
    assert e.open(str(db3_file)) and e.read_only
    assert "read-only" in e.read_only_reason
    for result in (e.update_field(0, "NAME", "x"), e.append_record({"NAME": "x"})):
        assert result[0] is False and "read-only" in result[1]
    assert not e.delete_record(0) and not e.duplicate_record(0)
    assert e.get_record(0)["NAME"] == "Alice"
    e.close()
    assert db3_file.read_bytes() == raw


@pytest.mark.skipif(IS_ROOT, reason="root ignores file permissions")
def test_real_read_only_attribute(db3_file):
    for f in (db3_file, db3_file.with_suffix(".dbt")):
        os.chmod(f, 0o444)
    try:
        e = DBFEngine()
        assert e.open(str(db3_file)) and e.read_only
        assert not e.update_field(0, "NAME", "x")[0]
        e.close()
    finally:
        for f in (db3_file, db3_file.with_suffix(".dbt")):
            os.chmod(f, 0o644)


def test_gui_read_only_disables_editing(qtbot, db3_file, monkeypatch):
    """A file the OS will not open for writing (read-only attribute, permission,
    or locked by another program) opens read-only: no editing, no saving."""
    from app import document_session
    from app.main_window import MainWindow
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(document_session, "probe_writable", lambda p: "locked by another program")
    w = MainWindow(); qtbot.addWidget(w)
    assert w._open_database(str(db3_file))
    s = w.active_session
    assert s.read_only and "[read-only]" in w.tabs.tabText(0)
    assert not w.actions["add_row"].isEnabled() and not w.actions["delete_column"].isEnabled()
    assert not (w.proxy_model.flags(w.proxy_model.index(0, 0)) & Qt.ItemIsEditable)
    assert not s.set_value(0, "NAME", "x")[0] and not s.append_record({})[0]
    assert w.actions["export_csv"].isEnabled() and w.actions["save_as"].isEnabled()


# ------------------------------------------------------------ backups

def test_same_name_in_different_folders_keeps_separate_backups(tmp_path):
    a = make_table((tmp_path / "a").mkdir() or tmp_path / "a" / "ANNA6.DBF", "db3")
    b = make_table((tmp_path / "b").mkdir() or tmp_path / "b" / "ANNA6.DBF", "db3")
    bm = BackupManager(str(tmp_path / "bk"), max_backups=2)
    for _ in range(3):
        assert bm.create_backup(a)
    assert bm.create_backup(b)
    assert len(bm.list_backups(a)) == 2          # rotated
    assert len(bm.list_backups(b)) == 1          # untouched by a's rotation
    for info in bm.list_backups(a):
        assert sorted(p.name.lower() for p in info.path.iterdir()) == ["anna6.dbf", "anna6.dbt", "manifest.json"]


def test_backup_verify_detects_tampering(db3_file, tmp_path):
    bm = BackupManager(str(tmp_path / "bk"))
    s = bm.create_backup(db3_file, "test")
    assert bm.verify_backup(s) == (True, "Backup verified")
    (s / db3_file.with_suffix(".dbt").name).write_bytes(b"tampered")
    ok, msg = bm.verify_backup(s)
    assert not ok and "damaged" in msg


def test_restore_round_trip_with_memo_and_pre_restore_backup(db3_file, tmp_path):
    bm = BackupManager(str(tmp_path / "bk"))
    s = bm.create_backup(db3_file, "before edit")
    e = DBFEngine(); e.open(str(db3_file))
    e.update_field(0, "NOTE", "edited memo"); e.update_field(1, "NAME", "Edited"); e.close()
    ok, msg = bm.restore_backup(s, db3_file)
    assert ok, msg
    disk = read_disk(db3_file)
    assert disk[0]["NOTE"] == "first memo" and disk[1]["NAME"] == "Bob"
    reasons = [b.reason for b in bm.list_backups(db3_file)]
    assert "before restore" in reasons                 # edited version was kept
    assert not find_leftovers(db3_file.parent)


def test_restore_refuses_damaged_backup_and_keeps_current(db3_file, tmp_path):
    bm = BackupManager(str(tmp_path / "bk"))
    s = bm.create_backup(db3_file)
    (s / db3_file.name).write_bytes(b"garbage")
    raw = db3_file.read_bytes()
    ok, msg = bm.restore_backup(s, db3_file)
    assert not ok and "damaged" in msg
    assert db3_file.read_bytes() == raw


def test_restore_failure_during_replace_keeps_current(db3_file, tmp_path, monkeypatch):
    bm = BackupManager(str(tmp_path / "bk"))
    s = bm.create_backup(db3_file)
    e = DBFEngine(); e.open(str(db3_file)); e.update_field(0, "NAME", "Current"); e.close()
    before = read_disk(db3_file)
    import core.safe_files as sf
    real = os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 3:                  # after moving old files aside
            raise PermissionError(32, "file in use")
        return real(src, dst)
    monkeypatch.setattr(sf.os, "replace", flaky)
    ok, msg = bm.restore_backup(s, db3_file)
    monkeypatch.setattr(sf.os, "replace", real)
    assert not ok and "left in place" in msg
    assert read_disk(db3_file) == before


# ------------------------------------------------ temp files / leftovers

def test_import_never_deletes_user_file_with_former_temp_name(tmp_path):
    from services.csv_service import CSVService
    precious = tmp_path / "out__import_tmp.dbf"
    precious.write_bytes(b"user data")
    src = tmp_path / "in.csv"; src.write_text("A\n1\n", encoding="utf-8")
    assert CSVService.create_dbf_from_csv(str(src), str(tmp_path / "out.dbf"))[0]
    assert precious.read_bytes() == b"user data"
    assert not find_leftovers(tmp_path)


def test_migration_swap_failure_keeps_original(db3_file, tmp_path, monkeypatch):
    from core.migration_engine import MigrationEngine
    import core.safe_files as sf
    raw, memo = db3_file.read_bytes(), db3_file.with_suffix(".dbt").read_bytes()
    e = DBFEngine(); e.open(str(db3_file))
    m = MigrationEngine(e, BackupManager(str(tmp_path / "bk")))
    real = os.replace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 3:
            raise PermissionError(32, "file in use")
        return real(src, dst)
    monkeypatch.setattr(sf.os, "replace", flaky)
    ok, msg = m.add_field(DBFField("X", "C", 3))
    monkeypatch.setattr(sf.os, "replace", real)
    assert not ok and "Original kept" in msg
    assert db3_file.read_bytes() == raw and db3_file.with_suffix(".dbt").read_bytes() == memo
    assert e.get_record(0)["NAME"] == "Alice"            # engine reopened the original
    e.close()
    assert not find_leftovers(db3_file.parent)


def test_gui_reports_leftover_work_folder(qtbot, db3_file, monkeypatch):
    from app.main_window import MainWindow
    (db3_file.parent / (WORK_PREFIX + "abc")).mkdir()
    notes = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: notes.append(a[2]))
    w = MainWindow(); qtbot.addWidget(w)
    assert w._open_database(str(db3_file))
    assert notes and "interrupted operation" in notes[-1]


# ------------------------------------------------------------- Save As

def test_save_as_copies_memo_and_backs_up_overwritten_target(qtbot, db3_file, tmp_path, monkeypatch):
    from app.main_window import MainWindow
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    target_dir = tmp_path / "other"; target_dir.mkdir()
    target = target_dir / "copy.dbf"
    t = dbf.Table(str(target), "X C(3); M M"); t.open(dbf.READ_WRITE); t.append({"X": "old", "M": "stale"}); t.close()
    w = MainWindow(); qtbot.addWidget(w)
    w._open_database(str(db3_file))
    ok, msg = w.save_copy_as(target)
    assert ok, msg
    disk = read_disk(target)
    assert [r["NAME"] for r in disk] == ["Alice", "Bob", "Chloé"] and disk[1]["NOTE"] == "line1\nline2"
    assert sorted(p.name.lower() for p in target_dir.iterdir()) == ["copy.dbf", "copy.dbt"]
    assert any(b.reason == "overwritten by Save As" for b in w.backup_manager.list_backups(target))


# --------------------------------------------------- export / settings / logs

def test_excel_export_keeps_formula_like_text_as_text(db3_file, tmp_path):
    from openpyxl import load_workbook
    from services.excel_service import ExcelService
    e = DBFEngine(); e.open(str(db3_file))
    e.update_field(0, "NAME", "=1+1")
    ok, _ = ExcelService.export_to_excel(e, str(tmp_path / "x.xlsx"))
    e.close()
    cell = load_workbook(tmp_path / "x.xlsx").active["A2"]
    assert ok and cell.value == "=1+1" and cell.data_type == "s"


def test_malformed_recent_files_json_ignored(tmp_path, monkeypatch):
    from core import file_manager
    monkeypatch.setattr(file_manager.Path, "home", lambda: tmp_path)
    (tmp_path / ".patronhubdevs").mkdir()
    (tmp_path / ".patronhubdevs" / "recent_files.json").write_text(json.dumps([1, "x", {"path": 5}, None]))
    fm = file_manager.FileManager()
    assert fm.get_recent_files() == []


def test_record_values_are_not_logged(db3_file, caplog, qtbot, monkeypatch):
    from app.main_window import MainWindow
    from tests.test_malformed_and_view import make_malformed
    secret = "SECRET-123"
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    caplog.set_level(logging.DEBUG)
    w = MainWindow(); qtbot.addWidget(w)
    w._open_database(str(db3_file))
    w.proxy_model.setData(w.proxy_model.index(0, 1), secret, Qt.EditRole)       # rejected (numeric)
    w.proxy_model.setData(w.proxy_model.index(0, 0), secret + "toolong", Qt.EditRole)
    bad = make_malformed(db3_file.parent / "BAD.DBF")
    w._open_database(str(bad))
    assert secret not in caplog.text
    assert "abc" not in caplog.text and "12,5" not in caplog.text


def test_excepthook_reports_instead_of_silent_failure(qtbot, monkeypatch):
    from app import application
    shown = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: shown.append(a[2]))
    try:
        raise RuntimeError("boom")
    except RuntimeError as exc:
        application._excepthook(RuntimeError, exc, exc.__traceback__)
    assert shown and "RuntimeError" in shown[0]


def test_selftest_passes(qtbot, tmp_path):
    from app.selftest import run_selftest
    report = tmp_path / "selftest.txt"
    assert run_selftest(str(report)) == 0, report.read_text()
    assert "result: PASSED" in report.read_text()


# ------------------------------------------------------------ GUI flows

def test_open_dialog_flow_and_cancel(qtbot, db3_file, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from app.main_window import MainWindow
    w = MainWindow(); qtbot.addWidget(w)
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a, **k: ([], ""))
    w.open_file()
    assert w.dbf_engine is None and not w.actions["add_row"].isEnabled()
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a, **k: ([str(db3_file)], "DBF Files (*.dbf)"))
    w.open_file()
    assert w.current_file == db3_file and w.proxy_model.rowCount() == 3
    assert w.actions["add_row"].isEnabled()
    assert w.actions["save"].shortcut().toString() == "Ctrl+S"


def test_gui_backup_now_then_restore(qtbot, db3_file, monkeypatch, tmp_path):
    from PySide6.QtWidgets import QInputDialog
    from app.main_window import MainWindow
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    w = MainWindow(); qtbot.addWidget(w)
    w.backup_manager = BackupManager(str(tmp_path / "bk"))
    w._open_database(str(db3_file))
    w.backup_now()
    assert "Verified backup saved" in shown[-1]
    assert w.proxy_model.setData(w.proxy_model.index(0, 0), "Changed", Qt.EditRole)
    monkeypatch.setattr(QInputDialog, "getItem", lambda *a, **k: (a[3][0], True))   # newest
    w.restore_from_backup()
    assert read_disk(db3_file)[0]["NAME"] == "Alice"
    assert w.proxy_model.data(w.proxy_model.index(0, 0)) == "Alice"            # view reloaded
    assert any("Restored from backup" in s for s in shown)


def test_validate_dbf_action(qtbot, tmp_path, monkeypatch):
    from app.main_window import MainWindow
    from tests.test_malformed_and_view import make_malformed
    out = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: out.append(("info", a[2])))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: out.append(("warn", a[2])))
    w = MainWindow(); qtbot.addWidget(w)
    w._open_database(str(make_malformed(tmp_path / "BAD.DBF")))
    w.validate_dbf()
    assert out[-1][0] == "warn" and "3 value(s)" in out[-1][1]


def test_persistence_check_detects_a_lost_edit(qtbot, tmp_path):
    from app.selftest import run_selftest, run_verify_persisted
    keep = tmp_path / "keep"
    assert run_selftest(str(tmp_path / "r1.txt"), str(keep)) == 0
    assert run_verify_persisted(str(keep), str(tmp_path / "r2.txt")) == 0
    e = DBFEngine(); e.open(str(keep / "SELFTEST.DBF"))
    assert e.update_field(2, "QTY", "1") == (True, "Saved")   # simulate an edit that did not persist
    e.close()
    assert run_verify_persisted(str(keep), str(tmp_path / "r3.txt")) == 1
    assert "FAIL  record 3 QTY persisted" in (tmp_path / "r3.txt").read_text()


def test_file_name_case_preserved_by_restore_and_migration(tmp_path):
    from core.migration_engine import MigrationEngine
    p = make_table(tmp_path / "ANNA6.DBF", "db3")
    bm = BackupManager(str(tmp_path / "bk"))
    assert bm.restore_backup(bm.create_backup(p), p)[0]
    e = DBFEngine(); e.open(str(p))
    assert MigrationEngine(e, bm).add_field(DBFField("X", "C", 2))[0]
    e.close()
    assert sorted(f.name for f in tmp_path.iterdir() if f.is_file()) == ["ANNA6.DBF", "ANNA6.DBT"]
    assert read_disk(p)[0]["NOTE"] == "first memo"
