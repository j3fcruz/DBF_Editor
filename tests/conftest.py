import os
import sys
import tempfile
from pathlib import Path

# Keep backups / recent-files / logs out of the real user profile during tests
_HOME = tempfile.mkdtemp(prefix="dbfeditor_home_")
os.environ["HOME"] = _HOME
os.environ["USERPROFILE"] = _HOME
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# pytest creates "%TEMP%\\pytest-of-<user>"; on some Windows profiles that folder exists but
# is not writable ([WinError 5] Access is denied) and every test using tmp_path errors.
# Keep pytest's temp root inside the project instead (honoured by pytest 7-9).
_TEMPROOT = Path(__file__).resolve().parent.parent / ".pytest_tmp"
_TEMPROOT.mkdir(exist_ok=True)
os.environ.setdefault("PYTEST_DEBUG_TEMPROOT", str(_TEMPROOT))

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import datetime as dt
from decimal import Decimal

import dbf
import pytest


def make_table(path, kind="db3"):
    """Create a DBF *directly with the dbf library* (as a legacy file would be),
    not through the code under test."""
    if kind == "db3":
        spec = "NAME C(10); AMT N(8,2); QTY N(5,0); DT D; OK L; NOTE M"
        t = dbf.Table(str(path), spec, codepage="cp1252")
    else:
        spec = "NAME C(10); AMT N(8,2); QTY I; DT D; OK L; NOTE M; WHEN T; PRICE Y"
        t = dbf.Table(str(path), spec, dbf_type="vfp", codepage="cp1252")
    t.open(dbf.READ_WRITE)
    rows = [
        dict(NAME="Alice", AMT=Decimal("12.50"), QTY=3, DT=dt.date(2024, 1, 2), OK=True, NOTE="first memo"),
        dict(NAME="Bob", AMT=Decimal("0.75"), QTY=10, DT=dt.date(2023, 6, 30), OK=False, NOTE="line1\nline2"),
        dict(NAME="Chloé", AMT=Decimal("-5.00"), QTY=0, DT=None, OK=None, NOTE=""),
    ]
    for r in rows:
        if kind == "vfp":
            r = dict(r, WHEN=dt.datetime(2024, 1, 2, 3, 4, 5), PRICE=Decimal("9.99"))
        t.append(r)
    t.close()
    return path


def read_disk(path):
    """Read every record with a fresh, read-only dbf handle."""
    t = dbf.Table(str(path))
    t.open(dbf.READ_ONLY)
    try:
        out = []
        for rec in t:
            d = {n: (rec[n].rstrip() if isinstance(rec[n], str) else rec[n]) for n in t.field_names}
            d["_deleted"] = dbf.is_deleted(rec)
            out.append(d)
        return out
    finally:
        t.close()


@pytest.fixture(params=["db3", "vfp"])
def legacy_dbf(tmp_path, request):
    return make_table(tmp_path / f"legacy_{request.param}.dbf", request.param)


@pytest.fixture
def db3_file(tmp_path):
    return make_table(tmp_path / "legacy.dbf", "db3")


@pytest.fixture(autouse=True)
def modal_guard(monkeypatch):
    """Modal QMessageBox instances (e.g. 'unsaved changes') never block a test:
    each exec() is recorded and answered with `modal_guard.answer` (Discard by
    default, so windows closed at teardown don't hang). Tests can set .answer
    (a StandardButton or a callable(box) -> result) and inspect .calls."""
    from PySide6.QtWidgets import QMessageBox

    class Guard:
        answer = QMessageBox.Discard
        calls = []

    guard = Guard()
    guard.calls = []

    def fake_exec(box):
        guard.calls.append(box.text())
        result = guard.answer(box) if callable(guard.answer) else guard.answer
        if isinstance(result, QMessageBox.StandardButton):
            btn = box.button(result)
            if btn is not None:
                box.setProperty("clicked", True)
                btn.click()
        return result
    monkeypatch.setattr(QMessageBox, "exec", fake_exec)

    # Static helpers run their own C++ event loop and bypass exec(); answer them
    # too (record + safe default) so an unexpected prompt can never hang a run.
    # Tests that patch these themselves override this (later monkeypatch wins).
    def static(name, default):
        def f(*a, **k):
            guard.calls.append(f"{name}: {a[2] if len(a) > 2 else ''}")
            return default
        return staticmethod(f)
    for name, default in (("question", QMessageBox.No), ("warning", QMessageBox.Ok),
                          ("information", QMessageBox.Ok), ("critical", QMessageBox.Ok)):
        monkeypatch.setattr(QMessageBox, name, static(name, default))
    return guard