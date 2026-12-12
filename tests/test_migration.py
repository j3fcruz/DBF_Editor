"""Schema migration (add / rename / delete column) on real files."""
from core.backup_manager import BackupManager
from core.dbf_engine import DBFEngine, DBFField
from core.migration_engine import MigrationEngine
from tests.conftest import read_disk


def open_with_migration(path, tmp_path):
    e = DBFEngine(); assert e.open(str(path))
    return e, MigrationEngine(e, BackupManager(str(tmp_path / "backups")))


def strip(rows, *drop):
    return [{k: v for k, v in r.items() if k not in drop} for r in rows]


def test_add_field_preserves_data_memo_and_deleted_flag(legacy_dbf, tmp_path):
    e, m = open_with_migration(legacy_dbf, tmp_path)
    e.delete_record(1)
    before = read_disk(legacy_dbf)
    ok, msg = m.add_field(DBFField("EXTRA", "C", 5))
    assert ok, msg
    assert e.update_field(0, "EXTRA", "hello")[0]       # engine still usable after swap
    e.close()
    after = read_disk(legacy_dbf)
    assert strip(after, "EXTRA") == before
    assert after[0]["EXTRA"] == "hello"
    assert m.last_backup.exists()
    assert not list(legacy_dbf.parent.glob("*__migrate_tmp*"))
    assert not list(legacy_dbf.parent.glob("*.migrating"))


def test_rename_field_keeps_values(db3_file, tmp_path):
    e, m = open_with_migration(db3_file, tmp_path)
    ok, msg = m.rename_field("AMT", "AMOUNT")
    e.close()
    assert ok, msg
    disk = read_disk(db3_file)
    assert disk[0]["AMOUNT"] == 12.5 and "AMT" not in disk[0]


def test_delete_field(db3_file, tmp_path):
    e, m = open_with_migration(db3_file, tmp_path)
    ok, msg = m.delete_field("QTY")
    e.close()
    assert ok, msg
    disk = read_disk(db3_file)
    assert "QTY" not in disk[0] and disk[1]["NOTE"] == "line1\nline2"


def test_narrowing_that_loses_data_is_refused(db3_file, tmp_path):
    before = read_disk(db3_file)
    raw = db3_file.read_bytes()
    e, m = open_with_migration(db3_file, tmp_path)
    ok, msg = m.modify_field("NAME", new_width=3)
    e.close()
    assert not ok and "lose data" in msg
    assert db3_file.read_bytes() == raw and read_disk(db3_file) == before
