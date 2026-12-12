"""
DBF Database Engine - reading, writing and editing DBF files with dbf==0.99.11.

Addressing rule: every record operation takes the *physical record number*
(0-based position in the .dbf file), never a row number from the GUI. The GUI
maps its (possibly sorted/filtered) rows back to record numbers.

Write rule: dbf 0.99.11 only allows field assignment inside ``with record:``.
On normal exit the record is written to disk; if anything raises inside the
block the library restores the record, so a failed write never leaves a
partially-updated record. Every write is read back and compared before it is
reported as successful.
"""
import logging
import os
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
from datetime import datetime

import dbf
from dbf import Table, READ_ONLY, READ_WRITE, DbfError

from core.validation import (
    FieldSpec, FieldValidationError, UnreadableValue, coerce_value, format_value, type_letter,
)

logger = logging.getLogger(__name__)

DEFAULT_CODEPAGE = 'cp1252'


class DBFField:
    """Represents a DBF field definition"""

    FIELD_TYPES = {
        'C': 'Character',
        'N': 'Numeric',
        'F': 'Float',
        'D': 'Date',
        'L': 'Logical',
        'M': 'Memo',
        'I': 'Integer',
        'B': 'Binary/Double',
        'Y': 'Currency',
        'T': 'DateTime',
    }

    def __init__(self, name: str, field_type: str, width: int = 0, decimals: int = 0):
        self.name = name
        self.field_type = type_letter(field_type)
        self.width = width
        self.decimals = decimals

    def to_spec(self) -> FieldSpec:
        return FieldSpec(self.name, self.field_type, self.width, self.decimals)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'name': self.name,
            'type': self.field_type,
            'width': self.width,
            'decimals': self.decimals
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]):
        return cls(
            name=data['name'],
            field_type=data['type'],
            width=data.get('width', 0),
            decimals=data.get('decimals', 0)
        )

    def __repr__(self):
        return f"DBFField({self.name!r}, {self.field_type!r}, {self.width}, {self.decimals})"


def build_field_spec_string(fields: List[DBFField]) -> str:
    """Build the ';'-separated spec string dbf.Table() expects."""
    specs = []
    for field in fields:
        name = field.name
        t = field.field_type
        if t == 'C':
            specs.append(f"{name} C({field.width})")
        elif t in ('N', 'F'):
            specs.append(f"{name} {t}({field.width},{field.decimals})")
        elif t in ('D', 'L', 'M', 'I', 'B', 'Y', 'T'):
            specs.append(f"{name} {t}")
        else:
            raise DbfError(f"Unsupported field type '{t}' for field {name}")
    return "; ".join(specs)


class DBFEngine:
    """Core DBF database engine"""

    def __init__(self, file_path: Optional[str] = None):
        self.file_path = Path(file_path) if file_path else None
        self.table = None
        self.memo_file = None
        self.encoding = DEFAULT_CODEPAGE
        self.backup_path = None
        self.is_open = False
        self.last_error = ''
        self.unreadable_count = 0
        self._warned = set()
        self.read_only = False
        self.read_only_reason = ''
        self.open_warnings: List[str] = []
        self.inspection = None

    # ------------------------------------------------------------------ files

    def create(self, file_path: str, fields: List[DBFField],
               codepage: str = DEFAULT_CODEPAGE, dbf_type: Optional[str] = None) -> bool:
        """Create a new DBF file with the given fields. Field specs are not
        silently altered: an invalid spec is reported, not clamped."""
        try:
            self.file_path = Path(file_path)
            spec = build_field_spec_string(fields)
            if dbf_type is None:
                vfp_only = {'I', 'B', 'Y', 'T'}
                dbf_type = 'vfp' if any(f.field_type in vfp_only for f in fields) else 'db3'
            self.table = Table(str(self.file_path), field_specs=spec, codepage=codepage,
                               dbf_type=dbf_type)
            self.table.open(READ_WRITE)
            self.is_open = True
            self._detect_encoding()
            self._check_memo_file()
            logger.info(f"Created new DBF file: {self.file_path}")
            return True
        except Exception as e:
            self.last_error = str(e)
            logger.error(f"Failed to create DBF file: {type(e).__name__}")
            self.table = None
            self.is_open = False
            return False

    def open(self, file_path: str, read_only: bool = False) -> bool:
        """Open an existing DBF file.

        The raw header is validated first (core.integrity_validator.inspect_dbf);
        structurally unsafe files are refused with an actionable message in
        self.last_error. If the file cannot be opened for writing (read-only
        attribute, no permission, or locked by another program) it is opened
        read-only and self.read_only_reason says why."""
        from core.integrity_validator import inspect_dbf
        self.file_path = Path(file_path)
        self.table = None
        self.is_open = False
        self.read_only = False
        self.read_only_reason = ''
        self.open_warnings = []
        self._warned = set()

        report = inspect_dbf(self.file_path)
        self.inspection = report
        if report.fatal:
            self.last_error = "\n".join(report.fatal)
            logger.error(f"Refused to open {self.file_path.name}: {report.fatal[0]}")
            return False
        self.open_warnings = list(report.warnings)

        try:
            table = Table(str(self.file_path))
        except Exception as e:
            self.last_error = f"The DBF library could not read this file's structure: {e}"
            logger.error(f"Failed to open {self.file_path.name}: {type(e).__name__}")
            return False

        mode = READ_ONLY if read_only else READ_WRITE
        try:
            table.open(mode)
        except (PermissionError, OSError, DbfError) as e:
            if read_only:
                self.last_error = f"The file could not be opened: {e}"
                return False
            try:
                table.open(READ_ONLY)
            except Exception as e2:
                self.last_error = f"The file could not be opened: {e2}"
                logger.error(f"Failed to open {self.file_path.name}: {type(e2).__name__}")
                return False
            self.read_only = True
            self.read_only_reason = (
                "The file is read-only, you do not have write permission, or another program "
                "has it open. It was opened read-only; changes cannot be saved.")
            logger.warning(f"Opened {self.file_path.name} read-only ({type(e).__name__})")
        if read_only:
            self.read_only = True
            self.read_only_reason = self.read_only_reason or "Opened read-only."

        self.table = table
        self.is_open = True
        self._detect_encoding()
        self._check_memo_file()
        logger.info(f"Opened DBF file: {self.file_path.name} ({len(table)} records"
                    f"{', read-only' if self.read_only else ''})")
        return True

    def _writable(self) -> Optional[str]:
        """None if writes are allowed, else the reason they are not."""
        if self.table is None or not self.is_open:
            return "No database open"
        if self.read_only:
            return "This file is open read-only; changes cannot be saved. " + self.read_only_reason
        return None

    def close(self) -> bool:
        try:
            if self.table is not None:
                self.table.close()
            self.table = None
            self.is_open = False
            logger.info("Closed DBF file")
            return True
        except Exception as e:
            self.last_error = str(e)
            logger.error(f"Failed to close DBF file: {e}")
            return False

    def save(self) -> bool:
        """Flush to disk. Record edits are already written when each edit
        commits; closing and reopening forces the header (record count,
        last-update date) to be rewritten as well."""
        try:
            if self.table is not None and self.is_open and not self.read_only:
                self._flush()
                self.table.close()
                self.table.open(READ_WRITE)
            logger.info(f"Saved DBF file: {self.file_path}")
            return True
        except Exception as e:
            self.last_error = str(e)
            logger.error(f"Failed to save DBF file: {e}")
            return False

    def reload(self) -> bool:
        """Re-read the file from disk (Refresh)."""
        if not self.file_path:
            return False
        was_read_only = self.read_only and self.read_only_reason == "Opened read-only."
        self.close()
        return self.open(str(self.file_path), read_only=was_read_only)

    # ----------------------------------------------------------------- schema

    def get_field_definitions(self) -> List[DBFField]:
        if self.table is None:
            return []
        fields = []
        for name in self.table.field_names:
            info = self.table.field_info(name)
            fields.append(DBFField(name, type_letter(info[0]), info[1], info[2]))
        return fields

    def get_field_spec(self, field_name: str) -> FieldSpec:
        actual = self.resolve_field_name(field_name)
        info = self.table.field_info(actual)
        return FieldSpec(actual, type_letter(info[0]), info[1], info[2])

    def resolve_field_name(self, field_name: str) -> str:
        """Map a user/GUI field name to the actual DBF field name (dbf stores
        names upper-case)."""
        if self.table is None:
            raise DbfError("No database open")
        wanted = str(field_name).upper()
        for name in self.table.field_names:
            if name.upper() == wanted:
                return name
        raise DbfError(f"Field '{field_name}' not found")

    # ---------------------------------------------------------------- reading

    def get_records(self, include_deleted: bool = True) -> List[Dict[str, Any]]:
        """All records as {field: native value}. Character values are
        right-stripped (DBF pads them with spaces)."""
        if self.table is None:
            return []
        rows = []
        unreadable = 0
        for rec in self.table:
            if not include_deleted and dbf.is_deleted(rec):
                continue
            row = self._record_to_dict(rec)
            unreadable += sum(isinstance(v, UnreadableValue) for v in row.values())
            rows.append(row)
        self.unreadable_count = unreadable
        return rows

    def get_records_with_deleted(self) -> Tuple[List[Dict[str, Any]], List[bool]]:
        """All records (deleted ones included) plus their deleted flags, read in
        ONE pass over the table. Same values as get_records(include_deleted=True)
        followed by is_deleted(i) for every i, without the second random-access
        pass and without rebuilding the field-name list for every record."""
        if self.table is None:
            return [], []
        names = list(self.table.field_names)
        rows: List[Dict[str, Any]] = []
        flags: List[bool] = []
        unreadable = 0
        for rec in self.table:
            row = self._record_to_dict(rec, names=names)
            unreadable += sum(isinstance(v, UnreadableValue) for v in row.values())
            rows.append(row)
            flags.append(bool(dbf.is_deleted(rec)))
        self.unreadable_count = unreadable
        return rows, flags

    def get_record(self, recno: int) -> Dict[str, Any]:
        self._check_recno(recno)
        return self._record_to_dict(self.table[recno])

    def is_deleted(self, recno: int) -> bool:
        self._check_recno(recno)
        return dbf.is_deleted(self.table[recno])

    def _record_to_dict(self, rec, table=None, names=None) -> Dict[str, Any]:
        table = self.table if table is None else table
        if names is None:
            names = table.field_names
        return {name: self._field_value(table, rec, name) for name in names}

    def _field_value(self, table, rec, name):
        """Read one field without letting a malformed value break the record.

        dbf 0.99.11 raises ValueError for numeric/date bytes it cannot parse
        (e.g. b'.' that some legacy programs write for a blank number). Blank-
        looking content is returned as None; anything else is returned as an
        UnreadableValue holding the raw text, and its bytes are left untouched."""
        try:
            value = rec[name]
        except Exception as e:
            fielddef = table._meta[name]
            start, end = fielddef[1], fielddef[3]
            raw = bytes(rec._data[start:end]).decode(self.encoding or 'latin-1', errors='replace')
            text = raw.strip()
            ftype = type_letter(fielddef[0])
            if ftype in ('N', 'F', 'I', 'B', 'Y') and text.strip('.+-') == '':
                return None
            if ftype in ('D', 'T') and text.strip('0') == '':
                return None
            key = (name, text)
            if key not in self._warned:
                self._warned.add(key)
                logger.warning(f"Unreadable {ftype} value in field {name} ({type(e).__name__}); "
                               f"value not logged")
            return UnreadableValue(text)
        if isinstance(value, str):
            value = value.rstrip()
        return value

    def format_value(self, field_name: str, value: Any) -> str:
        return format_value(self.get_field_spec(field_name), value)

    # ---------------------------------------------------------------- writing

    # Visual FoxPro stores these types as binary numbers: a blank value is 0
    BLANK_STORED_AS = {'I': 0, 'B': 0.0, 'Y': None}

    def coerce_record(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Validate/convert a dict of values. Raises FieldValidationError."""
        from decimal import Decimal
        out = {}
        for key, value in data.items():
            spec = self.get_field_spec(key)
            v = coerce_value(spec, value, self.encoding)
            if v is None and spec.type in ('I', 'B', 'Y'):
                v = Decimal('0') if spec.type == 'Y' else self.BLANK_STORED_AS[spec.type]
            out[spec.name] = v
        return out

    def blank_record(self) -> Dict[str, Any]:
        """The values dbf writes for a newly appended, empty record."""
        from decimal import Decimal
        out = {}
        for f in self.get_field_definitions():
            out[f.name] = ('' if f.field_type in ('C', 'M') else
                           0 if f.field_type == 'I' else 0.0 if f.field_type == 'B' else
                           Decimal('0') if f.field_type == 'Y' else None)
        return out

    def update_field(self, recno: int, field_name: str, value: Any) -> Tuple[bool, str]:
        """Validate and write one field of one record, then verify on disk."""
        return self.update_record_fields(recno, {field_name: value})

    def update_record_fields(self, recno: int, data: Dict[str, Any]) -> Tuple[bool, str]:
        """Validate and write several fields of one record as one unit.
        Either every field is written or none is."""
        try:
            blocked = self._writable()
            if blocked:
                return False, blocked
            self._check_recno(recno)
            rec = self.table[recno]
            if dbf.is_deleted(rec):
                return False, f"Record {recno + 1} is marked deleted; undelete it before editing"

            new_values = self.coerce_record(data)

            changes = {}
            for name, new in new_values.items():
                old = self._field_value(self.table, rec, name)
                if self._same(old, new):
                    continue
                changes[name] = new
            if not changes:
                return True, "No change"

            with rec:
                for name, new in changes.items():
                    rec[name] = new
            self._flush()

            # Verify with an independent read-only handle on the file itself
            on_disk = self._read_from_disk(recno)
            for name, new in changes.items():
                if not self._same(on_disk[name], new):
                    return False, (f"Verification failed for {name}: wrote {new!r} "
                                   f"but the file contains {on_disk[name]!r}")
            logger.info(f"Updated record {recno} fields {sorted(changes)}")
            return True, "Saved"
        except FieldValidationError as e:
            return False, str(e)
        except (DbfError, IndexError) as e:
            logger.error(f"Failed to update record {recno}: {type(e).__name__}")
            return False, f"DBF write failed: {e}"
        except Exception as e:   # anything the library raises - never crash the GUI
            logger.exception(f"Unexpected error updating record {recno}")
            return False, f"DBF write failed ({type(e).__name__}): {e}"

    def update_record(self, record_index: int, data: Dict[str, Any]) -> bool:
        """Backwards-compatible boolean wrapper"""
        ok, msg = self.update_record_fields(record_index, data)
        self.last_error = '' if ok else msg
        return ok

    def add_record(self, data: Optional[Dict[str, Any]] = None) -> bool:
        ok, _ = self.append_record(data or {})
        return ok

    def append_record(self, data: Dict[str, Any]) -> Tuple[bool, str]:
        """Append a record. Fields not given are left blank."""
        try:
            blocked = self._writable()
            if blocked:
                return False, blocked
            values = self.coerce_record(data)
            self.table.append(values)
            self._flush()
            logger.info(f"Appended record {len(self.table) - 1}")
            return True, "Record added"
        except FieldValidationError as e:
            self.last_error = str(e)
            return False, str(e)
        except DbfError as e:
            self.last_error = str(e)
            logger.error(f"Failed to add record: {type(e).__name__}")
            return False, f"DBF write failed: {e}"

    def delete_record(self, recno: int) -> bool:
        """Mark a record deleted (standard DBF soft delete; recoverable until pack)"""
        try:
            blocked = self._writable()
            if blocked:
                self.last_error = blocked
                return False
            self._check_recno(recno)
            rec = self.table[recno]
            dbf.delete(rec)
            self._flush()
            if not self._read_from_disk(recno)['_deleted']:
                self.last_error = "Delete flag was not set"
                return False
            logger.info(f"Marked record {recno} deleted")
            return True
        except (DbfError, IndexError) as e:
            self.last_error = str(e)
            logger.error(f"Failed to delete record {recno}: {e}")
            return False

    def undelete_record(self, recno: int) -> bool:
        try:
            blocked = self._writable()
            if blocked:
                self.last_error = blocked
                return False
            self._check_recno(recno)
            dbf.undelete(self.table[recno])
            self._flush()
            return not self._read_from_disk(recno)['_deleted']
        except (DbfError, IndexError) as e:
            self.last_error = str(e)
            logger.error(f"Failed to undelete record {recno}: {e}")
            return False

    def duplicate_record(self, recno: int) -> bool:
        try:
            blocked = self._writable()
            if blocked:
                self.last_error = blocked
                return False
            self._check_recno(recno)
            source = self.table[recno]
            values = self._record_to_dict(source)
            if any(isinstance(v, UnreadableValue) for v in values.values()):
                # Copy the record bytes exactly so malformed values are kept as-is;
                # re-write memo fields so the copy gets its own memo blocks.
                self.table.append()
                new = self.table[-1]
                memo = [n for n in self.table.field_names
                        if type_letter(self.table.field_info(n)[0]) in ('M', 'G')
                        and not isinstance(values[n], UnreadableValue)]
                with new:
                    new._data[1:] = source._data[1:]
                    for n in memo:
                        new[n] = values[n]
            else:
                self.table.append(values)
            self._flush()
            logger.info(f"Duplicated record {recno}")
            return True
        except (DbfError, IndexError) as e:
            self.last_error = str(e)
            logger.error(f"Failed to duplicate record {recno}: {e}")
            return False

    def pack(self) -> bool:
        """Permanently remove deleted records. Caller must back up first."""
        try:
            blocked = self._writable()
            if blocked:
                self.last_error = blocked
                return False
            self.table.pack()
            self._flush()
            return True
        except DbfError as e:
            self.last_error = str(e)
            logger.error(f"Pack failed: {e}")
            return False

    # ------------------------------------------------------------------- info

    def get_record_count(self) -> int:
        return len(self.table) if self.table is not None else 0

    def get_deleted_count(self) -> int:
        if self.table is None:
            return 0
        return sum(1 for rec in self.table if dbf.is_deleted(rec))

    def get_field_count(self) -> int:
        return len(self.table.field_names) if self.table is not None else 0

    def get_file_info(self) -> Dict[str, Any]:
        if not self.file_path:
            return {}
        exists = self.file_path.exists()
        return {
            'filename': self.file_path.name,
            'path': str(self.file_path),
            'size': self.file_path.stat().st_size if exists else 0,
            'records': self.get_record_count(),
            'deleted': self.get_deleted_count(),
            'fields': self.get_field_count(),
            'encoding': self.encoding,
            'version': str(self.table.version) if self.table is not None else '',
            'memo_file': str(self.memo_file) if self.memo_file else '',
            'modified': datetime.fromtimestamp(self.file_path.stat().st_mtime) if exists else None
        }

    def validate_data(self, record_index: int, field_name: str, value: Any) -> Tuple[bool, str]:
        """Check whether a value could be stored in a field (no write)."""
        try:
            coerce_value(self.get_field_spec(field_name), value, self.encoding)
            return True, ""
        except (FieldValidationError, DbfError) as e:
            return False, str(e)

    # -------------------------------------------------------------- internals

    def _check_recno(self, recno: int):
        if self.table is None:
            raise DbfError("No database open")
        if not isinstance(recno, int) or recno < 0 or recno >= len(self.table):
            raise IndexError(f"Record number {recno} is out of range (0..{len(self.table) - 1})")

    def _flush(self):
        """Push buffered writes to the OS and to disk. dbf 0.99.11 buffers the
        .dbf and memo file handles (_meta.dfd / _meta.mfd) and only flushes
        them on some operations or on close."""
        meta = getattr(self.table, '_meta', None)
        for attr in ('dfd', 'mfd'):
            fh = getattr(meta, attr, None)
            if fh is not None and not fh.closed:
                fh.flush()
                os.fsync(fh.fileno())

    def _read_from_disk(self, recno: int) -> Dict[str, Any]:
        """Read one record through a separate read-only handle."""
        t = Table(str(self.file_path))
        t.open(READ_ONLY)
        try:
            rec = t[recno]
            out = self._record_to_dict(rec, t)
            out['_deleted'] = dbf.is_deleted(rec)
            return out
        finally:
            t.close()

    def dbf_type(self) -> str:
        return {'Db3Table': 'db3', 'VfpTable': 'vfp', 'FpTable': 'fp',
                'ClpTable': 'clp'}.get(type(self.table).__name__, 'db3')

    @staticmethod
    def _same(a: Any, b: Any) -> bool:
        if isinstance(a, UnreadableValue) or isinstance(b, UnreadableValue):
            return isinstance(a, UnreadableValue) and isinstance(b, UnreadableValue) and str(a) == str(b)
        if isinstance(a, str) or isinstance(b, str):
            return ('' if a is None else str(a)).rstrip() == ('' if b is None else str(b)).rstrip()
        if a is None or b is None:
            return a is None and b is None
        if isinstance(a, bool) or isinstance(b, bool):
            return bool(a) == bool(b) and type(a) is type(b)
        try:
            from decimal import Decimal
            return Decimal(str(a)) == Decimal(str(b))
        except Exception:
            return a == b

    def _detect_encoding(self):
        """Use the code page recorded in the DBF header; never change it."""
        try:
            self.encoding = self.table.codepage.name
        except Exception as e:
            logger.warning(f"Could not read code page, assuming {DEFAULT_CODEPAGE}: {e}")
            self.encoding = DEFAULT_CODEPAGE

    def _check_memo_file(self):
        self.memo_file = None
        if not self.file_path:
            return
        for ext in ('.dbt', '.DBT', '.fpt', '.FPT'):
            candidate = self.file_path.with_suffix(ext)
            if candidate.exists():
                self.memo_file = candidate
                logger.info(f"Found memo file: {candidate}")
                return
