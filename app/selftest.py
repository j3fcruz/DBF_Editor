"""
Release self-test:  PatronHubDevs-DBF-Editor --self-test [report.txt]

Runs inside the installed/compiled program (no development environment) and
exercises the real code paths on DBF files it creates in a private temporary
folder - it never opens or modifies user files. Exit code 0 = all checks
passed. The report is written to the given path, or to
%TEMP%/PatronHubDevs-DBF-Editor-selftest.txt, and printed if a console exists.
"""
from __future__ import annotations

import csv
import datetime as dt
import os
import platform
import shutil
import sys
import tempfile
import traceback
from decimal import Decimal
from pathlib import Path


class _Report:
    def __init__(self):
        self.lines, self.failed, self.passed = [], 0, 0

    def check(self, name, condition, detail=''):
        if condition:
            self.passed += 1
            self.lines.append(f"PASS  {name}")
        else:
            self.failed += 1
            self.lines.append(f"FAIL  {name}  {detail}")
        return condition

    def note(self, text):
        self.lines.append(f"INFO  {text}")


EXPECTED_AFTER_RESTART = {   # SELFTEST.DBF state written by run 1, checked by run 2
    1: {"NAME": "Beta Ñ", "AMT": "1234.56", "DT": "2025-12-31", "OK": "T"},
    2: {"NOTE": "memo line 1\nmemo line 2", "QTY": "99"},
    0: {"NAME": "Alpha", "AMT": "12.50"},
}


def run_selftest(report_path=None, keep_dir=None) -> int:
    """keep_dir: use this (empty) folder and keep the files so a second launch
    can run --verify-persisted on them."""
    rep = _Report()
    if keep_dir:
        work = Path(keep_dir)
        work.mkdir(parents=True, exist_ok=True)
    else:
        work = Path(tempfile.mkdtemp(prefix="phd-dbf-selftest-"))
    try:
        _run(rep, work)
    except Exception:
        rep.check("self-test completed without an unexpected exception", False,
                  traceback.format_exc().replace("\n", " | "))
    finally:
        if not keep_dir:
            shutil.rmtree(work, ignore_errors=True)
    return _finish(rep, report_path, "self-test")


def run_verify_persisted(work_dir, report_path=None) -> int:
    """Second launch: open the table written by a previous --self-test --keep
    run in a fresh process and check every edit is there."""
    rep = _Report()
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
        from core.file_manager import FileManager
        app = QApplication.instance() or QApplication(sys.argv[:1])
        QMessageBox.information = staticmethod(lambda *a, **k: None)
        FileManager.save_recent_file = lambda self, path: None
        from app.main_window import MainWindow
        path = Path(work_dir) / "SELFTEST.DBF"
        rep.check("table from previous launch exists", path.exists(), str(path))
        w = MainWindow()
        rep.check("open table in new process", w._open_database(str(path)))
        m = w.table_model
        for recno, fields in EXPECTED_AFTER_RESTART.items():
            for field, expected in fields.items():
                got = m.dbf_engine.format_value(field, m.records[recno][field])
                rep.check(f"record {recno + 1} {field} persisted across restart", got == expected,
                          f"got {got!r}")
        rep.check("deleted flag persisted across restart", w.dbf_engine.is_deleted(1))
        rep.check("record count persisted across restart", w.dbf_engine.get_record_count() == 5)
        w.close()
        multi = Path(work_dir) / "multi"
        w2 = MainWindow()
        report = w2.open_paths([str(multi / n) for n in MULTI_EXPECTED])
        rep.check("multi: three documents reopen after restart", [r[1] for r in report] == ["opened"] * 3,
                  str(report))
        problems = verify_multi(multi)
        rep.check("multi: all saved changes persisted across restart", not problems, "; ".join(problems))
        w2.close_all()
        w2.close()
    except Exception:
        rep.check("verification completed without an unexpected exception", False,
                  traceback.format_exc().replace("\n", " | "))
    return _finish(rep, report_path, "persistence check")


def _finish(rep, report_path, what) -> int:

    from app.version import PRODUCT_NAME, VERSION
    header = [f"{PRODUCT_NAME} {VERSION} {what}",
              f"executable: {sys.executable}",
              f"frozen/compiled: {bool(getattr(sys, 'frozen', False) or '__compiled__' in globals())}",
              f"python: {platform.python_version()} on {platform.platform()}",
              f"result: {'PASSED' if rep.failed == 0 else 'FAILED'} "
              f"({rep.passed} passed, {rep.failed} failed)", ""]
    text = "\n".join(header + rep.lines) + "\n"
    out = Path(report_path) if report_path else Path(tempfile.gettempdir()) / f"PatronHubDevs-DBF-Editor-{what.replace(' ', '-')}.txt"
    try:
        out.write_text(text, encoding="utf-8")
    except OSError:
        pass
    if sys.stdout is not None:
        try:
            print(text)
        except Exception:
            pass
    return 0 if rep.failed == 0 else 1


def _run(rep: _Report, work: Path):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMessageBox

    app = QApplication.instance() or QApplication(sys.argv[:1])
    rep.check("Qt platform plugin loaded", bool(app.platformName()), "")
    rep.note(f"Qt platform: {app.platformName()}")

    # Dialogs must not block an unattended run: record them instead (restored afterwards).
    # The recent-files list in the user profile is not touched.
    from core.file_manager import FileManager
    messages = []
    saved = {n: QMessageBox.__dict__[n] for n in ("information", "warning", "critical", "question")}
    saved_recent = FileManager.save_recent_file
    for name in ("information", "warning", "critical"):
        setattr(QMessageBox, name, staticmethod(lambda *a, _n=name, **k: messages.append((_n, a[2] if len(a) > 2 else ''))))
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
    FileManager.save_recent_file = lambda self, path: None
    try:
        _checks(rep, work, app, messages)
    finally:
        for n, v in saved.items():
            setattr(QMessageBox, n, v)
        FileManager.save_recent_file = saved_recent


def _checks(rep, work, app, messages):
    from PySide6.QtCore import Qt

    # ---- resources / plugins
    from app.resources import icon, app_icon, asset_path
    rep.check("icon files bundled", asset_path("icons", "app.svg").exists() and
              asset_path("icons", "app.ico").exists(), str(asset_path("icons")))
    rep.check("SVG icon plugin renders toolbar icons", not icon("save").pixmap(32, 32).isNull())
    rep.check("application icon renders", not app_icon().pixmap(64, 64).isNull())

    import dbf
    from core.dbf_engine import DBFEngine, DBFField
    from app.main_window import MainWindow

    # ---- build a test table with the library directly (as a legacy file would be)
    path = work / "SELFTEST.DBF"
    t = dbf.Table(str(path), "NAME C(12); AMT N(10,2); QTY N(5,0); DT D; OK L; NOTE M", codepage="cp1252")
    t.open(dbf.READ_WRITE)
    t.append({"NAME": "Alpha", "AMT": Decimal("12.50"), "QTY": 3, "DT": dt.date(2024, 1, 2), "OK": True, "NOTE": "memo one"})
    t.append({"NAME": "Beta", "AMT": Decimal("0.75"), "QTY": 10, "DT": dt.date(2023, 6, 30), "OK": False, "NOTE": "memo two"})
    t.append({"NAME": "Gamma", "AMT": Decimal("-5.00"), "QTY": 0, "NOTE": ""})
    t.close()
    original_bytes = path.read_bytes()

    w = MainWindow()
    rep.check("main window created", w is not None)
    rep.check("open DBF", w._open_database(str(path)))
    rep.check("records displayed", w.proxy_model.rowCount() == 3, str(w.proxy_model.rowCount()))

    def cell(recno, field):
        src = w.table_model.index(recno, w.table_model.field_names.index(field))
        return w.proxy_model.mapFromSource(src)

    # edits through the real GUI model (same path as typing in a cell)
    rep.check("edit character via GUI", w.proxy_model.setData(cell(1, "NAME"), "Beta Ñ", Qt.EditRole))
    rep.check("edit numeric via GUI", w.proxy_model.setData(cell(1, "AMT"), "1234.56", Qt.EditRole))
    rep.check("edit date via GUI", w.proxy_model.setData(cell(1, "DT"), "2025-12-31", Qt.EditRole))
    rep.check("edit logical via GUI", w.proxy_model.setData(cell(1, "OK"), "T", Qt.EditRole))
    # undo / redo of the last edit (Ctrl+Z / Ctrl+Y actions)
    rep.check("undo/redo shortcuts are Ctrl+Z / Ctrl+Y",
              w.actions["undo"].shortcut().toString() == "Ctrl+Z"
              and w.actions["redo"].shortcut().toString() == "Ctrl+Y")
    w.actions["undo"].trigger()
    rep.check("undo restores previous value", w.table_model.records[1]["OK"] is False)
    w.actions["redo"].trigger()
    rep.check("redo re-applies the change", w.table_model.records[1]["OK"] is True)
    rep.check("invalid numeric rejected", not w.proxy_model.setData(cell(0, "AMT"), "abc", Qt.EditRole))
    rep.check("over-width text rejected", not w.proxy_model.setData(cell(0, "NAME"), "X" * 13, Qt.EditRole))
    rep.check("rejection message shown", any(k == "warning" for k, _ in messages))
    ok, _ = w.active_session.set_value(2, "NOTE", "memo line 1\nmemo line 2")
    rep.check("edit memo", ok)

    # sorting must not change which record is edited
    w.table_view.sortByColumn(w.table_model.field_names.index("NAME"), Qt.DescendingOrder)
    top = w.proxy_model.index(0, w.table_model.field_names.index("QTY"))
    rep.check("edit after sort hits the right record",
              w.proxy_model.setData(top, "99", Qt.EditRole) and w.table_model.records[2]["QTY"] == 99)
    w.table_view.sort_by_record_number(Qt.AscendingOrder)

    w.add_record()
    w.table_view.clearSelection()
    w.table_view.selectRow(cell(0, "NAME").row())
    w.duplicate_record()
    w.active_session.delete_records([1])
    rep.check("document marked modified (tab shows *)", w.tabs.tabText(0).endswith("*"))
    rep.check("nothing written before Save", path.read_bytes() == original_bytes)
    rep.check("Save succeeds", w.save_file() and not w.active_session.is_modified)
    w.close()

    # ---- reopen with a fresh engine and verify persistence
    e = DBFEngine()
    rep.check("reopen after close", e.open(str(path)))
    r = e.get_records()
    rep.check("record count after add + duplicate", len(r) == 5, str(len(r)))
    rep.check("character edit persisted (cp1252 Ñ)", r[1]["NAME"] == "Beta Ñ", repr(r[1]["NAME"]))
    rep.check("numeric edit persisted", f"{r[1]['AMT']:.2f}" == "1234.56", repr(r[1]["AMT"]))
    rep.check("date edit persisted", r[1]["DT"] == dt.date(2025, 12, 31))
    rep.check("logical edit persisted", r[1]["OK"] is True)
    rep.check("memo edit persisted", r[2]["NOTE"] == "memo line 1\nmemo line 2")
    rep.check("rejected edits left record unchanged", r[0]["NAME"] == "Alpha" and r[0]["AMT"] == 12.5)
    rep.check("duplicate copied record incl. memo", r[4]["NAME"] == "Alpha" and r[4]["NOTE"] == "memo one")
    rep.check("delete marked record deleted", e.is_deleted(1))
    rep.check("unrelated record unchanged", r[2]["NAME"] == "Gamma" and r[2]["QTY"] == 99)
    rep.check("unencodable text rejected (code page)", not e.update_field(0, "NAME", "中文")[0])
    e.close()

    # ---- CSV / Excel
    from services.csv_service import CSVService
    from services.excel_service import ExcelService
    src_csv = work / "in.csv"
    src_csv.write_text("Customer Name,Order Total,Order Date,Paid?\nJosé,12.5,2024-01-03,yes\n", encoding="utf-8")
    ok, msg = CSVService.create_dbf_from_csv(str(src_csv), str(work / "imported.dbf"))
    rep.check("CSV import", ok, msg)
    e = DBFEngine(); e.open(str(work / "imported.dbf"))
    rep.check("CSV import values", e.get_record(0)["CUSTOMER_N"] == "José")
    ok, msg = CSVService.export_to_csv(e, str(work / "out.csv"))
    rep.check("CSV export", ok and list(csv.reader((work / "out.csv").open(encoding="utf-8")))[1][0] == "José", msg)
    ok, msg = ExcelService.export_to_excel(e, str(work / "out.xlsx"))
    rep.check("Excel export", ok, msg)
    e.close()
    ok, msg = ExcelService.create_dbf_from_excel(str(work / "out.xlsx"), str(work / "fromxlsx.dbf"))
    rep.check("Excel import", ok, msg)

    # ---- backup / restore
    from core.backup_manager import BackupManager
    bm = BackupManager(str(work / "backups"))
    set_dir = bm.create_backup(path, "self-test")
    rep.check("backup created", set_dir is not None, bm.last_error)
    rep.check("backup verified", set_dir is not None and bm.verify_backup(set_dir)[0])
    e = DBFEngine(); e.open(str(path)); e.update_field(0, "NAME", "Changed"); e.close()
    ok, msg = bm.restore_backup(set_dir, path)
    e = DBFEngine(); e.open(str(path))
    rep.check("restore brings back previous data", ok and e.get_record(0)["NAME"] == "Alpha", msg)
    e.close()

    # ---- malformed input is refused cleanly
    bad = work / "bad.dbf"
    bad.write_bytes(b"not a dbf file" * 4)
    e = DBFEngine()
    rep.check("malformed file refused with message", not e.open(str(bad)) and bool(e.last_error))

    # ---- multi-document workspace (acceptance scenario)
    _multi_document_checks(rep, work, messages)


def make_acceptance_files(folder: Path):
    """customers.dbf (dBASE III + memo), products.dbf (Visual FoxPro, cp1252),
    inventory.dbf (dBASE III, cp850) - different schemas and code pages."""
    import dbf
    specs = {
        "customers.dbf": ("CUSTNO N(6,0); NAME C(30); CITY C(20); NOTE M", "db3", "cp1252",
                          [dict(CUSTNO=i, NAME=f"Customer {i}", CITY="Manila", NOTE=f"note {i}") for i in range(1, 6)]),
        "products.dbf": ("SKU C(10); DESCR C(40); PRICE N(10,2); QTY I", "vfp", "cp1252",
                         [dict(SKU=f"P{i:03d}", DESCR=f"Product {i}", PRICE=Decimal(f"{i}.50"), QTY=i * 10)
                          for i in range(1, 6)]),
        "inventory.dbf": ("ITEM C(10); WHSE C(4); ONHAND N(8,0); COUNTED D", "db3", "cp850",
                          [dict(ITEM=f"P{i:03d}", WHSE="MNL", ONHAND=i * 100, COUNTED=dt.date(2026, 1, i))
                           for i in range(1, 6)]),
    }
    for name, (spec, kind, cp, rows) in specs.items():
        t = dbf.Table(str(folder / name), spec, dbf_type=kind, codepage=cp)
        t.open(dbf.READ_WRITE)
        for r in rows:
            t.append(r)
        t.close()
    return [folder / n for n in specs]


MULTI_EXPECTED = {      # verified after save, and again by --verify-persisted after a restart
    "customers.dbf": {"edits": {(1, "NAME"): "Customer Two (edited)"}, "count": 6,
                      "added": {"NAME": "New Customer"}, "deleted": []},
    "products.dbf": {"edits": {(0, "PRICE"): "19.99"}, "count": 5, "added": None, "deleted": [4]},
    "inventory.dbf": {"edits": {(2, "ONHAND"): "333"}, "count": 5, "added": None, "deleted": []},
}


def _multi_document_checks(rep, work, messages):
    from PySide6.QtCore import Qt
    from app.main_window import MainWindow
    from app.workspace_search import WorkspaceSearchPanel

    folder = work / "multi"
    folder.mkdir(exist_ok=True)
    files = make_acceptance_files(folder)
    before = {p.name: _read(p) for p in files}

    w = MainWindow()
    report = w.open_paths([str(p) for p in files])
    rep.check("multi: three files opened", [r[1] for r in report] == ["opened"] * 3, str(report))
    rep.check("multi: three separate tabs", w.tabs.count() == 3)
    sessions = w.sessions()
    rep.check("multi: independent engines and models",
              len({id(s.engine) for s in sessions}) == 3 and len({id(s.table_model) for s in sessions}) == 3)
    rep.check("multi: schemas correct",
              [s.table_model.field_names for s in sessions] ==
              [["CUSTNO", "NAME", "CITY", "NOTE"], ["SKU", "DESCR", "PRICE", "QTY"],
               ["ITEM", "WHSE", "ONHAND", "COUNTED"]])
    rep.check("multi: record counts correct", [s.record_count for s in sessions] == [5, 5, 5])
    rep.check("multi: independent code pages", [s.encoding for s in sessions] == ["cp1252", "cp1252", "cp850"])
    rep.check("multi: duplicate open activates existing tab",
              w.open_paths([str(files[0])])[0][1] == "already_open" and w.tabs.count() == 3)

    def edit(i, recno, field, value):
        w.tabs.setCurrentIndex(i)
        m = w.table_model
        return w.proxy_model.setData(w.proxy_model.mapFromSource(m.index(recno, m.field_names.index(field))),
                                     value, Qt.EditRole)

    for i, name in enumerate(MULTI_EXPECTED):
        for (recno, field), value in MULTI_EXPECTED[name]["edits"].items():
            rep.check(f"multi: edit {name}", edit(i, recno, field, value))
    w.tabs.setCurrentIndex(0)
    rep.check("multi: add record to customers", w.active_session.append_record({"NAME": "New Customer"})[0])
    w.tabs.setCurrentIndex(1)
    rep.check("multi: delete record in products", w.active_session.delete_records([4])[0])

    # workspace search across all documents, navigate to a result in another document
    hits = w.search_panel.run("P003", WorkspaceSearchPanel.SCOPE_ALL)
    files_hit = sorted({h.file_name for h in hits})
    rep.check("multi: workspace search finds matches in two documents",
              files_hit == ["inventory.dbf", "products.dbf"], str(files_hit))
    w.tabs.setCurrentIndex(0)
    target = next(h for h in hits if h.file_name == "inventory.dbf")
    w.go_to_hit(target)
    rep.check("multi: navigating to a result activates the right tab and record",
              w.active_session.display_name == "inventory.dbf" and w.current_recno() == 2)

    for _ in range(6):
        w.tabs.setCurrentIndex((w.tabs.currentIndex() + 1) % 3)
    rep.check("multi: edits stay with their document after switching tabs",
              sessions[0].table_model.records[1]["NAME"] == "Customer Two (edited)"
              and sessions[1].table_model.records[1]["DESCR"] == "Product 2"
              and sessions[2].table_model.records[0]["ONHAND"] == 100)
    rep.check("multi: all three documents modified, nothing on disk yet",
              all(s.is_modified for s in sessions) and all(_read(p) == before[p.name] for p in files))
    rep.check("multi: Save All", w.save_all() and not any(s.is_modified for s in sessions))
    rep.check("multi: close all", w.close_all() and w.tabs.count() == 0)
    rep.check("multi: file handles released", all(s.engine is None for s in sessions))

    # drag and drop (real QDropEvent through the window's handler)
    from PySide6.QtCore import QMimeData, QPointF, QUrl, QCoreApplication
    from PySide6.QtGui import QDropEvent
    import time
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(p)) for p in files])
    w.dropEvent(QDropEvent(QPointF(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
    deadline = time.time() + 5
    while w.tabs.count() < 3 and time.time() < deadline:
        QCoreApplication.processEvents()
    rep.check("multi: drag and drop opens files", w.tabs.count() == 3)
    w.close_all()

    # file dialog (Qt widget dialog; native OS dialogs cannot be automated)
    from PySide6.QtWidgets import QFileDialog
    fd = QFileDialog(w, "Open DBF Files", str(folder), "DBF Files (*.dbf *.DBF)")
    fd.setOption(QFileDialog.DontUseNativeDialog, True)
    fd.setFileMode(QFileDialog.ExistingFiles)
    rep.check("multi: file dialog builds with DBF filter", fd.nameFilters() == ["DBF Files (*.dbf *.DBF)"])
    fd.deleteLater()
    w.close()
    problems = verify_multi(folder, before)
    rep.check("multi: saved changes correct, unrelated records unchanged", not problems, "; ".join(problems))


def _read(path):
    import dbf
    t = dbf.Table(str(path))
    t.open(dbf.READ_ONLY)
    try:
        return [({n: (r[n].rstrip() if isinstance(r[n], str) else r[n]) for n in t.field_names},
                 dbf.is_deleted(r)) for r in t]
    finally:
        t.close()


def verify_multi(folder: Path, before=None):
    """Check the three acceptance files. `before` (original contents) enables the
    unrelated-records check; without it only the expected changes are checked."""
    from core.dbf_engine import DBFEngine
    problems = []
    for name, exp in MULTI_EXPECTED.items():
        rows = _read(folder / name)
        if len(rows) != exp["count"]:
            problems.append(f"{name}: {len(rows)} records, expected {exp['count']}")
            continue
        e = DBFEngine()
        e.open(str(folder / name), read_only=True)
        for (recno, field), value in exp["edits"].items():
            got = e.format_value(field, rows[recno][0][field])
            if got != value:
                problems.append(f"{name} record {recno + 1} {field}: {got!r} != {value!r}")
        e.close()
        if exp["added"] and rows[-1][0]["NAME"] != exp["added"]["NAME"]:
            problems.append(f"{name}: added record missing")
        for recno, (rec, deleted) in enumerate(rows):
            if deleted != (recno in exp["deleted"]):
                problems.append(f"{name} record {recno + 1}: deleted flag {deleted}")
        if before is not None:
            edited = {r for r, _ in exp["edits"]}
            for recno, (old_rec, _old_del) in enumerate(before[name]):
                if recno not in edited and rows[recno][0] != old_rec:
                    problems.append(f"{name} record {recno + 1} changed unexpectedly")
    return problems
