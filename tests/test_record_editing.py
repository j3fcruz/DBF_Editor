"""
Required record-editing checks (bug fix: 'unable to modify fields individually
except in `with` or `Process()`'). Every check reads the file back through a
fresh dbf handle after closing the editor's handle.
"""
import datetime as dt

import pytest

from core.dbf_engine import DBFEngine
from tests.conftest import read_disk


def edit_and_reopen(path, recno, field, value):
    e = DBFEngine()
    assert e.open(str(path))
    result = e.update_field(recno, field, value)
    e.close()
    return result, read_disk(path)


def test_edit_character(legacy_dbf):
    (ok, msg), disk = edit_and_reopen(legacy_dbf, 1, "NAME", "Bobby")
    assert ok, msg
    assert disk[1]["NAME"] == "Bobby"
    assert disk[0]["NAME"] == "Alice" and disk[2]["NAME"] == "Chloé"   # other records untouched


def test_edit_character_non_ascii_in_codepage(legacy_dbf):
    (ok, msg), disk = edit_and_reopen(legacy_dbf, 0, "NAME", "Zoë")
    assert ok, msg
    assert disk[0]["NAME"] == "Zoë"


def test_edit_numeric_preserves_precision(legacy_dbf):
    (ok, msg), disk = edit_and_reopen(legacy_dbf, 0, "AMT", "12345.67")
    assert ok, msg
    assert f"{disk[0]['AMT']:.2f}" == "12345.67"


def test_edit_date_and_blank_date(legacy_dbf):
    (ok, msg), disk = edit_and_reopen(legacy_dbf, 0, "DT", "2025-12-31")
    assert ok, msg
    assert disk[0]["DT"] == dt.date(2025, 12, 31)
    (ok, msg), disk = edit_and_reopen(legacy_dbf, 0, "DT", "")
    assert ok, msg
    assert disk[0]["DT"] is None


def test_edit_logical(legacy_dbf):
    (ok, _), disk = edit_and_reopen(legacy_dbf, 0, "OK", "F")
    assert ok and disk[0]["OK"] is False
    (ok, _), disk = edit_and_reopen(legacy_dbf, 1, "OK", "true")
    assert ok and disk[1]["OK"] is True


def test_edit_memo(legacy_dbf):
    text = "updated memo\nsecond line\n" + "x" * 600
    (ok, msg), disk = edit_and_reopen(legacy_dbf, 1, "NOTE", text)
    assert ok, msg
    assert disk[1]["NOTE"] == text
    assert disk[0]["NOTE"] == "first memo"          # other memo references intact


def test_field_name_resolution_is_case_insensitive(legacy_dbf):
    (ok, msg), disk = edit_and_reopen(legacy_dbf, 0, "name", "Lower")
    assert ok, msg
    assert disk[0]["NAME"] == "Lower"


@pytest.mark.parametrize("field,value,fragment", [
    ("NAME", "x" * 11, "width is 10"),
    ("AMT", "abc", "not a number"),
    ("AMT", "1.234", "decimal places"),
    ("AMT", "1234567", "width is 8"),
    ("QTY", "1.5", ""),
    ("DT", "2024-02-30", "not a valid date"),
    ("OK", "maybe", "not a logical"),
])
def test_invalid_values_rejected_and_record_unchanged(legacy_dbf, field, value, fragment):
    before = read_disk(legacy_dbf)
    (ok, msg), after = edit_and_reopen(legacy_dbf, 0, field, value)
    assert not ok
    assert fragment in msg
    assert after == before
    assert legacy_dbf.read_bytes()  # file still readable


def test_failed_multi_field_write_is_all_or_nothing(legacy_dbf):
    before = read_disk(legacy_dbf)
    e = DBFEngine()
    e.open(str(legacy_dbf))
    ok, msg = e.update_record_fields(0, {"NAME": "Changed", "AMT": "not-a-number"})
    e.close()
    assert not ok
    assert read_disk(legacy_dbf) == before


def test_library_level_failure_rolls_back(legacy_dbf, monkeypatch):
    """Force the dbf library itself to fail mid-write (after validation passed)."""
    import core.dbf_engine as engine_mod
    e = DBFEngine()
    e.open(str(legacy_dbf))
    before = read_disk(legacy_dbf)
    # bypass validation so the library receives a value it rejects
    monkeypatch.setattr(e, "coerce_record", lambda data: {"NAME": "Half", "AMT": "zzz"})
    ok, msg = e.update_record_fields(0, {"NAME": "x"})
    e.close()
    assert not ok and "DBF write failed" in msg
    assert read_disk(legacy_dbf) == before


def test_deleted_record_cannot_be_edited(db3_file):
    e = DBFEngine()
    e.open(str(db3_file))
    assert e.delete_record(0)
    ok, msg = e.update_field(0, "NAME", "Nope")
    e.close()
    assert not ok and "deleted" in msg
    assert read_disk(db3_file)[0]["NAME"] == "Alice"


def test_unchanged_value_does_not_write(db3_file):
    e = DBFEngine()
    e.open(str(db3_file))
    mtime_bytes = db3_file.read_bytes()
    ok, msg = e.update_field(0, "AMT", "12.50")
    e.close()
    assert ok and msg == "No change"
    assert db3_file.read_bytes() == mtime_bytes


def test_bad_record_number_and_field(db3_file):
    e = DBFEngine()
    e.open(str(db3_file))
    assert not e.update_field(99, "NAME", "x")[0]
    assert not e.update_field(0, "NOPE", "x")[0]
    e.close()


def test_vfp_specific_types(tmp_path):
    from tests.conftest import make_table
    p = make_table(tmp_path / "v.dbf", "vfp")
    e = DBFEngine()
    e.open(str(p))
    assert e.update_field(0, "QTY", "42")[0]
    assert e.update_field(0, "WHEN", "2025-05-06 07:08:09")[0]
    assert not e.update_field(0, "QTY", "1.5")[0]
    e.close()
    disk = read_disk(p)
    assert disk[0]["QTY"] == 42
    assert disk[0]["WHEN"] == dt.datetime(2025, 5, 6, 7, 8, 9)


def test_changes_reach_disk_without_closing(legacy_dbf):
    """dbf buffers writes; the engine must flush so a crash after an edit
    does not lose it. Read with a second handle while the first is still open."""
    e = DBFEngine()
    e.open(str(legacy_dbf))
    assert e.update_field(0, "NAME", "Flushed")[0]
    assert e.update_field(1, "NOTE", "memo flushed")[0]
    assert e.delete_record(2)
    disk = read_disk(legacy_dbf)          # e is still open
    assert disk[0]["NAME"] == "Flushed"
    assert disk[1]["NOTE"] == "memo flushed"
    assert disk[2]["_deleted"] is True
    e.close()
