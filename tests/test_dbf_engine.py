"""Engine tests against real DBF files (no mocks)."""
import datetime as dt

from core.dbf_engine import DBFEngine, DBFField
from tests.conftest import read_disk


def test_create_open_and_field_types(tmp_path):
    p = tmp_path / "new.dbf"
    e = DBFEngine()
    assert e.create(str(p), [DBFField("ID", "N", 5), DBFField("NAME", "C", 50), DBFField("ACTIVE", "L")])
    assert e.get_record_count() == 0
    # empty table must still count as open (regression: Table with 0 rows is falsy)
    ok, msg = e.append_record({"ID": "1", "NAME": "Test", "ACTIVE": "T"})
    assert ok, msg
    e.close()
    e2 = DBFEngine()
    assert e2.open(str(p))
    assert [(f.name, f.field_type, f.width, f.decimals) for f in e2.get_field_definitions()] == \
        [("ID", "N", 5, 0), ("NAME", "C", 50, 0), ("ACTIVE", "L", 1, 0)]
    assert e2.encoding == "cp1252"
    e2.close()


def test_open_rejects_invalid_file(tmp_path):
    bad = tmp_path / "bad.dbf"
    bad.write_bytes(b"this is not a dbf file at all, just text" * 3)
    e = DBFEngine()
    assert not e.open(str(bad))
    assert e.last_error
    assert not e.open(str(tmp_path / "missing.dbf"))


def test_reads_existing_records(legacy_dbf):
    e = DBFEngine()
    assert e.open(str(legacy_dbf))
    recs = e.get_records()
    assert [r["NAME"] for r in recs] == ["Alice", "Bob", "Chloé"]
    assert recs[0]["AMT"] == 12.5 and recs[0]["DT"] == dt.date(2024, 1, 2) and recs[0]["OK"] is True
    assert recs[1]["NOTE"] == "line1\nline2"
    assert e.format_value("AMT", recs[1]["AMT"]) == "0.75"
    e.close()


def test_add_duplicate_delete_undelete_persist(db3_file):
    e = DBFEngine()
    e.open(str(db3_file))
    assert e.append_record({"NAME": "Dan", "AMT": "1.25"})[0]
    assert e.duplicate_record(0)
    assert e.delete_record(1)
    e.close()
    disk = read_disk(db3_file)
    assert len(disk) == 5
    assert disk[3]["NAME"] == "Dan" and disk[3]["AMT"] == 1.25
    assert disk[4]["NAME"] == "Alice" and disk[4]["NOTE"] == "first memo"   # duplicate incl. memo
    assert disk[1]["_deleted"] and disk[1]["NAME"] == "Bob"                 # soft delete keeps data
    e.open(str(db3_file))
    assert e.undelete_record(1)
    e.close()
    assert not read_disk(db3_file)[1]["_deleted"]
