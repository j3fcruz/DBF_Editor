"""
Structural validation of DBF files - done on the raw bytes *before* the dbf
library opens the file, so malformed input is reported clearly instead of
failing part-way through reading.

`inspect_dbf(path)` returns a DbfInspection with:
  fatal    - problems that make the file unsafe to open/edit (open is refused)
  warnings - suspicious but readable conditions (file opens, user is told)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)

# First header byte -> description (those the dbf library can open)
KNOWN_VERSIONS = {
    0x02: 'FoxBASE', 0x03: 'dBASE III / FoxPro (no memo)', 0x30: 'Visual FoxPro',
    0x31: 'Visual FoxPro (autoincrement)', 0x83: 'dBASE III with memo',
    0x8B: 'dBASE IV with memo', 0xF5: 'FoxPro 2.x with memo', 0xFB: 'FoxBASE',
}
VFP_VERSIONS = {0x30, 0x31, 0x32}
KNOWN_TYPES = set('CNFDLMIBYTGP0@+OVQW')
MEMO_TYPES = set('MGP')
MAX_RECORD_LENGTH = 65535
MAX_FIELDS = 2046


@dataclass
class FieldDescriptor:
    name: str
    type: str
    length: int
    decimals: int


@dataclass
class DbfInspection:
    path: Path
    version_byte: int = 0
    version: str = ''
    record_count: int = 0
    header_length: int = 0
    record_length: int = 0
    file_size: int = 0
    fields: List[FieldDescriptor] = field(default_factory=list)
    memo_file: Optional[Path] = None
    fatal: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.fatal


def _memo_candidates(path: Path, vfp: bool) -> List[Path]:
    exts = ['.fpt', '.FPT', '.dbt', '.DBT'] if vfp else ['.dbt', '.DBT', '.fpt', '.FPT']
    return [path.with_suffix(e) for e in exts]


def inspect_dbf(file_path, check_markers: bool = True, max_marker_scan: int = 200_000) -> DbfInspection:
    path = Path(file_path)
    info = DbfInspection(path=path)
    try:
        info.file_size = path.stat().st_size
        with open(path, 'rb') as fh:
            head = fh.read(32)
            if len(head) < 32:
                info.fatal.append(f"The file is only {info.file_size} bytes - too small to be a DBF file.")
                return info
            info.version_byte = head[0]
            info.version = KNOWN_VERSIONS.get(head[0], f'unknown (0x{head[0]:02X})')
            info.record_count = int.from_bytes(head[4:8], 'little')
            info.header_length = int.from_bytes(head[8:10], 'little')
            info.record_length = int.from_bytes(head[10:12], 'little')

            if head[0] not in KNOWN_VERSIONS:
                info.fatal.append(f"Not a supported DBF file (version byte 0x{head[0]:02X}).")
                return info
            if not (1 <= head[2] <= 12 and 1 <= head[3] <= 31):
                info.warnings.append("The 'last updated' date in the header is invalid.")
            if info.header_length < 33 or info.header_length > info.file_size:
                info.fatal.append(f"Header length {info.header_length} is invalid for a "
                                  f"{info.file_size}-byte file.")
                return info
            if not (2 <= info.record_length <= MAX_RECORD_LENGTH):
                info.fatal.append(f"Record length {info.record_length} is invalid.")
                return info

            # Field descriptors: 32 bytes each until 0x0D
            header = head + fh.read(info.header_length - 32)
            pos, total = 32, 1        # deletion flag byte
            names = set()
            while pos < info.header_length:
                if header[pos] == 0x0D:
                    break
                desc = header[pos:pos + 32]
                if len(desc) < 32:
                    info.fatal.append("Field definitions are truncated (no end-of-header marker).")
                    return info
                raw_name = desc[:11].split(b'\x00', 1)[0]
                try:
                    name = raw_name.decode('ascii')
                except UnicodeDecodeError:
                    name = raw_name.decode('latin-1')
                    info.warnings.append(f"Field name {name!r} contains non-ASCII bytes.")
                ftype = chr(desc[11])
                length, decimals = desc[16], desc[17]
                if ftype in ('C',):          # FoxPro/Clipper: char length may use the decimals byte
                    length = length + 256 * decimals if decimals and info.version_byte in VFP_VERSIONS else length
                if not name:
                    info.fatal.append(f"Field #{len(info.fields) + 1} has an empty name.")
                    return info
                if name.upper() in names:
                    info.fatal.append(f"Duplicate field name {name!r}.")
                    return info
                names.add(name.upper())
                if ftype not in KNOWN_TYPES:
                    info.fatal.append(f"Field {name!r} has an unsupported type {ftype!r}.")
                    return info
                if length == 0:
                    info.fatal.append(f"Field {name!r} has length 0.")
                    return info
                info.fields.append(FieldDescriptor(name, ftype, length, decimals))
                total += length
                pos += 32
                if len(info.fields) > MAX_FIELDS:
                    info.fatal.append("Too many fields - the header is corrupt.")
                    return info
            else:
                info.fatal.append("No end-of-header marker (0x0D) found - the header is corrupt.")
                return info
            if not info.fields:
                info.fatal.append("The file defines no fields.")
                return info
            if total != info.record_length:
                info.fatal.append(f"Field lengths add up to {total} bytes but the header says each "
                                  f"record is {info.record_length} bytes.")
                return info

            expected = info.header_length + info.record_count * info.record_length
            if info.file_size < expected:
                complete = max(0, (info.file_size - info.header_length) // info.record_length)
                info.fatal.append(
                    f"The file is truncated: the header lists {info.record_count} records but only "
                    f"{complete} complete records are present. Restore it from a backup; the editor "
                    f"will not open it to avoid making the damage worse.")
                return info
            extra = info.file_size - expected
            if extra > 1:
                info.warnings.append(f"{extra} unexpected bytes after the last record (ignored).")

            if check_markers and info.record_count:
                bad = 0
                scan = min(info.record_count, max_marker_scan)
                fh.seek(info.header_length)
                for _ in range(scan):
                    rec = fh.read(info.record_length)
                    if rec[:1] not in (b' ', b'*'):
                        bad += 1
                if bad:
                    info.warnings.append(f"{bad} record(s) have an invalid deletion marker; they are "
                                         f"treated as not deleted.")

        if any(f.type in MEMO_TYPES for f in info.fields):
            vfp = info.version_byte in VFP_VERSIONS
            info.memo_file = next((p for p in _memo_candidates(path, vfp) if p.exists()), None)
            if info.memo_file is None:
                expected_ext = '.FPT' if vfp or info.version_byte == 0xF5 else '.DBT'
                info.fatal.append(f"This table has memo fields but its memo file "
                                  f"({path.stem}{expected_ext}) is missing. Put the memo file "
                                  f"next to the DBF and open it again.")
    except PermissionError:
        info.fatal.append("Access denied - you do not have permission to read this file.")
    except FileNotFoundError:
        info.fatal.append("The file does not exist.")
    except OSError as e:
        info.fatal.append(f"The file could not be read ({e.strerror or type(e).__name__}).")
    return info


class IntegrityValidator:
    """Full check of an open table: structure + every value readable."""

    def __init__(self, dbf_engine):
        self.dbf_engine = dbf_engine

    def validate_database(self) -> Tuple[bool, List[str]]:
        eng = self.dbf_engine
        if eng.table is None or not eng.file_path:
            return False, ["No database is open."]
        report = inspect_dbf(eng.file_path)
        problems = list(report.fatal) + list(report.warnings)
        records = eng.get_records()
        if eng.unreadable_count:
            problems.append(f"{eng.unreadable_count} value(s) are not valid for their field type "
                            f"(shown in red).")
        if len(records) != report.record_count and report.ok:
            problems.append(f"Header lists {report.record_count} records, {len(records)} were read.")
        return not problems, problems
