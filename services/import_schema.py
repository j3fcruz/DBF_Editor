"""
Shared import pipeline for CSV / Excel -> new DBF.

1. Source headers are turned into valid, unique DBF field names.
2. Field types/widths are inferred from *all* rows (not a sample).
3. The DBF is written to a temporary file next to the target; every value
   goes through the same validation as GUI edits.
4. If any value cannot be stored without loss, nothing is written to the
   target and every problem is reported (no silent truncation or skipping).
5. On success the temporary file set (.dbf + memo) replaces the target, and
   the result is reopened and its record count verified.
"""
from __future__ import annotations

import datetime as _dt
import logging
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, List, Optional, Sequence, Tuple

from core.dbf_engine import DBFEngine, DBFField, DEFAULT_CODEPAGE
from core.safe_files import make_work_dir, remove_work_dir, replace_file_set
from core.validation import FieldValidationError, TRUE_WORDS, FALSE_WORDS, coerce_value

logger = logging.getLogger(__name__)

MAX_NUMERIC_WIDTH = 20
MAX_CHAR_WIDTH = 254
MEMO_EXTS = ('.dbt', '.fpt')
ISO_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
LOGICAL_WORDS = {'T', 'F', 'TRUE', 'FALSE', 'Y', 'N', 'YES', 'NO'}


@dataclass
class ImportPlan:
    source_headers: List[str]
    fields: List[DBFField]
    rows: List[List[Any]]
    warnings: List[str] = field(default_factory=list)


@dataclass
class ImportResult:
    ok: bool
    message: str
    errors: List[str] = field(default_factory=list)
    records_written: int = 0


# ---------------------------------------------------------------- field names

def sanitize_field_names(headers: Sequence[Any]) -> Tuple[List[str], List[str]]:
    """Return (dbf_names, notes). Names: A-Z0-9_, start with a letter, <=10 chars, unique."""
    names, notes, used = [], [], set()
    for i, raw in enumerate(headers, 1):
        original = '' if raw is None else str(raw).strip()
        name = re.sub(r'[^A-Z0-9_]', '_', original.upper())
        name = re.sub(r'_+', '_', name).strip('_')
        if not name:
            name = f"FIELD{i}"
        if not name[0].isalpha():
            name = 'F' + name
        name = name[:10]
        base, n = name, 2
        while name in used:
            suffix = f"_{n}"
            name = base[:10 - len(suffix)] + suffix
            n += 1
        used.add(name)
        names.append(name)
        if name != original:
            notes.append(f"Column '{original}' -> field {name}")
    return names, notes


# ------------------------------------------------------------- type inference

def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == '')


def _as_decimal(v: Any) -> Optional[Decimal]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, Decimal)):
        return Decimal(v)
    if isinstance(v, float):
        return Decimal(repr(v))
    if isinstance(v, str):
        s = v.strip()
        # Leading zeros (e.g. '007', ZIP codes) are codes, not numbers
        digits = s.lstrip('+-')
        if len(digits) > 1 and digits[0] == '0' and digits[1] != '.':
            return None
        try:
            d = Decimal(s)
        except InvalidOperation:
            return None
        return d if d.is_finite() else None
    return None


def _decimal_places(d: Decimal) -> int:
    exp = d.normalize().as_tuple().exponent
    return -exp if isinstance(exp, int) and exp < 0 else 0


def infer_field(name: str, values: Sequence[Any], encoding: str = DEFAULT_CODEPAGE) -> DBFField:
    present = [v for v in values if not _blank(v)]
    if not present:
        return DBFField(name, 'C', 10)

    if all(isinstance(v, bool) or (isinstance(v, str) and v.strip().upper() in LOGICAL_WORDS)
           for v in present):
        return DBFField(name, 'L', 1)

    if all(isinstance(v, (_dt.date, _dt.datetime)) and
           (not isinstance(v, _dt.datetime) or v.time() == _dt.time(0, 0)) or
           (isinstance(v, str) and ISO_DATE.match(v.strip()) and _valid_date(v.strip()))
           for v in present):
        return DBFField(name, 'D', 8)

    decimals_list = [_as_decimal(v) for v in present]
    if all(d is not None for d in decimals_list):
        decimals = min(max(_decimal_places(d) for d in decimals_list), 15)
        width = max(len(f"{d:.{decimals}f}") for d in decimals_list)
        if width <= MAX_NUMERIC_WIDTH:
            # a little headroom so values can grow when edited later
            return DBFField(name, 'N', min(MAX_NUMERIC_WIDTH, max(width + 2, 5)), decimals)

    width = max(len(_text(v).encode(encoding, errors='replace')) for v in present)
    if width > MAX_CHAR_WIDTH:
        return DBFField(name, 'M', 10)
    return DBFField(name, 'C', min(MAX_CHAR_WIDTH, max(width, 10)))


def _valid_date(s: str) -> bool:
    try:
        _dt.date.fromisoformat(s)
        return True
    except ValueError:
        return False


def _text(v: Any) -> str:
    if isinstance(v, _dt.datetime):
        return v.strftime('%Y-%m-%d %H:%M:%S') if v.time() != _dt.time(0, 0) else v.date().isoformat()
    if isinstance(v, _dt.date):
        return v.isoformat()
    if isinstance(v, float):
        return repr(v)
    return '' if v is None else str(v)


def build_plan(headers: Sequence[Any], rows: List[List[Any]],
               encoding: str = DEFAULT_CODEPAGE) -> ImportPlan:
    names, notes = sanitize_field_names(headers)
    columns = list(zip(*rows)) if rows else [[] for _ in names]
    fields = [infer_field(n, col, encoding) for n, col in zip(names, columns)]
    return ImportPlan([('' if h is None else str(h)) for h in headers], fields, rows, notes)


# ------------------------------------------------------------------ writing

def _prepare(spec_field: DBFField, value: Any) -> Any:
    """Turn a source value into something coerce_value accepts for this type."""
    t = spec_field.field_type
    if _blank(value):
        return None if t != 'C' else ''
    if t in ('C', 'M'):
        return _text(value)
    if t in ('N', 'F') and isinstance(value, float):
        return Decimal(repr(value))
    return value


def write_plan(plan: ImportPlan, output_path: str,
               codepage: str = DEFAULT_CODEPAGE, max_errors: int = 50) -> ImportResult:
    target = Path(output_path)
    if target.suffix.lower() != '.dbf':
        target = target.with_suffix('.dbf')
    if not plan.fields:
        return ImportResult(False, "The source has no columns")

    # Validate every value first - nothing is written if anything fails
    errors, prepared_rows = [], []
    for r, row in enumerate(plan.rows, start=2):   # row 1 is the header
        if len(row) > len(plan.fields):
            extra = [c for c in row[len(plan.fields):] if not _blank(c)]
            if extra:
                errors.append(f"Row {r}: {len(row)} values but only {len(plan.fields)} columns "
                              f"(extra data: {extra[:3]})")
                continue
        rec = {}
        for i, f in enumerate(plan.fields):
            raw = row[i] if i < len(row) else None
            try:
                rec[f.name] = coerce_value(f.to_spec(), _prepare(f, raw), codepage)
            except FieldValidationError as e:
                errors.append(f"Row {r}: {e}")
        prepared_rows.append(rec)
        if len(errors) >= max_errors:
            errors.append("... stopped after too many errors")
            break
    if errors:
        return ImportResult(False, f"Import stopped: {len(errors)} value(s) cannot be stored "
                                   f"without data loss. No file was written.", errors)

    work = make_work_dir(target.parent)
    engine = DBFEngine()
    try:
        tmp = work / target.name
        if not engine.create(str(tmp), plan.fields, codepage=codepage):
            return ImportResult(False, f"Could not create DBF: {engine.last_error}")
        for i, rec in enumerate(prepared_rows, start=2):
            ok, msg = engine.append_record(rec)
            if not ok:
                return ImportResult(False, f"Row {i}: {msg}. No file was written.", [msg])
        engine.close()

        # Verify the new table before touching the target
        check = DBFEngine()
        opened = check.open(str(tmp), read_only=True)
        count = check.get_record_count()
        check.close()
        if not opened or count != len(prepared_rows):
            return ImportResult(False, f"Verification failed: expected {len(prepared_rows)} "
                                       f"records, found {count}. No file was written.")
        replace_file_set(tmp, target, work)
        final = DBFEngine()
        if not final.open(str(target)) or final.get_record_count() != len(prepared_rows):
            final.close()
            return ImportResult(False, "Imported file could not be verified after writing")
        final.close()
        logger.info(f"Imported {len(prepared_rows)} records into {target}")
        return ImportResult(True, f"Imported {len(prepared_rows)} records into {target.name}",
                            records_written=len(prepared_rows))
    except Exception as e:
        logger.error(f"Import failed: {type(e).__name__}")
        return ImportResult(False, f"Import failed: {e}. The target file was not changed.")
    finally:
        engine.close()
        remove_work_dir(work)
