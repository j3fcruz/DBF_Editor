"""
Migration Engine - safe schema changes (add / delete / rename / modify field).

Procedure:
 1. Back up the current .dbf + memo file set.
 2. Build a temporary DBF (same code page) with the new schema.
 3. Copy every record, mapping new fields to old fields by name, validating
    each value; deleted flags are preserved.
 4. Verify record count and values in the temporary file.
 5. Close the original, move the original file set aside, move the
    temporary file set into place, reopen and re-verify.
 6. On any failure the original file set is restored and left untouched.
"""
import logging
import os
from pathlib import Path
from typing import List, Dict, Any, Tuple, Optional

import dbf

from core.dbf_engine import DBFField, DBFEngine
from core.safe_files import file_set, make_work_dir, remove_work_dir, replace_file_set
from core.validation import FieldValidationError, coerce_value

logger = logging.getLogger(__name__)

class MigrationEngine:
    """Handles safe schema migrations with backup and rollback"""

    def __init__(self, dbf_engine: DBFEngine, backup_manager):
        self.dbf_engine = dbf_engine
        self.backup_manager = backup_manager
        self.last_backup: Optional[Path] = None

    def migrate_schema(self, new_fields: List[DBFField],
                       source_map: Optional[Dict[str, Optional[str]]] = None) -> Tuple[bool, str]:
        """source_map: new field name -> old field name (None = new, blank field).
        Defaults to matching by name."""
        eng = self.dbf_engine
        if eng.table is None or not eng.file_path:
            return False, "No database loaded"
        blocked = eng._writable()
        if blocked:
            return False, blocked
        original = eng.file_path
        old_fields = {f.name: f for f in eng.get_field_definitions()}
        if source_map is None:
            source_map = {f.name: (f.name if f.name in old_fields else None) for f in new_fields}

        # 1. Backup
        self.last_backup = self.backup_manager.create_backup(str(original))
        if not self.last_backup:
            return False, "Backup failed - schema not changed"

        # 2/3. Build + validate rows first (nothing written yet)
        rows, deleted_flags, errors = [], [], []
        codepage = eng.encoding
        for recno, rec in enumerate(eng.get_records(include_deleted=True)):
            new_rec = {}
            for f in new_fields:
                old_name = source_map.get(f.name)
                value = rec.get(old_name) if old_name else None
                if old_name and old_fields[old_name].field_type != f.field_type and value is not None:
                    value = eng.format_value(old_name, value)   # convert via text
                try:
                    new_rec[f.name] = coerce_value(f.to_spec(), value, codepage)
                except FieldValidationError as e:
                    errors.append(f"Record {recno + 1}: {e}")
            rows.append(new_rec)
            deleted_flags.append(eng.is_deleted(recno))
            if len(errors) >= 30:
                break
        if errors:
            return False, ("Schema change would lose data - nothing was changed:\n"
                           + "\n".join(errors[:30]))

        work = make_work_dir(original.parent)
        try:
            return self._build_and_swap(work, original, new_fields, rows, deleted_flags, codepage)
        finally:
            remove_work_dir(work)

    def _build_and_swap(self, work, original, new_fields, rows, deleted_flags, codepage):
        eng = self.dbf_engine
        tmp = work / original.name
        temp = DBFEngine()
        if not temp.create(str(tmp), new_fields, codepage=codepage, dbf_type=eng.dbf_type()):
            return False, f"Could not create temporary table: {temp.last_error}"
        try:
            for rec, deleted in zip(rows, deleted_flags):
                temp.table.append(rec)
                if deleted:
                    dbf.delete(temp.table[-1])
            temp._flush()
            # 4. Verify the new table before touching the original
            if temp.get_record_count() != len(rows):
                raise RuntimeError(f"record count {temp.get_record_count()} != {len(rows)}")
            for i, (rec, deleted) in enumerate(zip(rows, deleted_flags)):
                stored = temp.get_record(i)
                if temp.is_deleted(i) != deleted:
                    raise RuntimeError(f"record {i + 1}: deleted flag not preserved")
                for name, value in rec.items():
                    if not DBFEngine._same(stored[name], value):
                        raise RuntimeError(f"record {i + 1} field {name} did not copy correctly")
        except Exception as e:
            return False, f"Migration verification failed, original unchanged: {e}"
        finally:
            temp.close()

        # 5. Swap file sets (old set kept in the work folder until the new one verifies)
        eng.close()
        try:
            replace_file_set(tmp, original, work)
        except Exception as e:
            eng.open(str(original))
            return False, f"Could not replace the table (is it open in another program?). Original kept: {e}"
        if not eng.open(str(original)) or eng.get_record_count() != len(rows):
            # put the previous files back
            eng.close()
            previous = work / 'previous'
            for p in file_set(original):
                p.unlink()
            for p in previous.iterdir():
                os.replace(p, original.parent / p.name)
            eng.open(str(original))
            return False, "The rebuilt table failed verification after replacement; original restored."
        logger.info(f"Migration successful: {len(rows)} records, backup {self.last_backup.name}")
        return True, f"Schema updated ({len(rows)} records migrated). Backup: {self.last_backup.name}"

    def add_field(self, field: DBFField) -> Tuple[bool, str]:
        existing = self.dbf_engine.get_field_definitions()
        if any(f.name.upper() == field.name.upper() for f in existing):
            return False, f"Field '{field.name}' already exists"
        return self.migrate_schema(existing + [DBFField(field.name.upper(), field.field_type,
                                                        field.width, field.decimals)])

    def delete_field(self, field_name: str) -> Tuple[bool, str]:
        existing = self.dbf_engine.get_field_definitions()
        new_fields = [f for f in existing if f.name.upper() != field_name.upper()]
        if len(new_fields) == len(existing):
            return False, f"Field '{field_name}' not found"
        if not new_fields:
            return False, "Cannot delete the last field"
        return self.migrate_schema(new_fields)

    def rename_field(self, old_name: str, new_name: str) -> Tuple[bool, str]:
        existing = self.dbf_engine.get_field_definitions()
        new_name = new_name.upper()
        if any(f.name == new_name for f in existing):
            return False, f"Field '{new_name}' already exists"
        new_fields, source_map, found = [], {}, False
        for f in existing:
            if f.name.upper() == old_name.upper():
                new_fields.append(DBFField(new_name, f.field_type, f.width, f.decimals))
                source_map[new_name] = f.name
                found = True
            else:
                new_fields.append(f)
                source_map[f.name] = f.name
        if not found:
            return False, f"Field '{old_name}' not found"
        return self.migrate_schema(new_fields, source_map)

    def modify_field(self, field_name: str, new_width: int = None, new_decimals: int = None,
                     new_type: str = None) -> Tuple[bool, str]:
        existing = self.dbf_engine.get_field_definitions()
        new_fields, found = [], False
        for f in existing:
            if f.name.upper() == field_name.upper():
                new_fields.append(DBFField(f.name, new_type or f.field_type,
                                           f.width if new_width is None else new_width,
                                           f.decimals if new_decimals is None else new_decimals))
                found = True
            else:
                new_fields.append(f)
        if not found:
            return False, f"Field '{field_name}' not found"
        return self.migrate_schema(new_fields)
