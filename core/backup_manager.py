"""
Backup Manager - verified backup sets for DBF tables.

Layout (default root: ~/.patronhubdevs/backups):

    <root>/<STEM>-<10-char hash of the full source path>/
        20261208-131500-123456/          one backup set
            ANNA6.DBF                    exact copies of the table's files
            ANNA6.DBT
            manifest.json                source path, reason, sizes, SHA-256

* Files with the same name in different folders never share backups.
* A set is only kept if every copy's SHA-256 matches the source read.
* Rotation deletes whole sets, oldest first, and never the newest set.
* Restore verifies the set, backs up the current file first, then swaps the
  files in with core.safe_files.replace_file_set (old files kept until the
  restored set is in place).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

from core.safe_files import (
    file_set, make_work_dir, memo_name_for, remove_work_dir, replace_file_set, sha256_file,
)

logger = logging.getLogger(__name__)

MANIFEST = 'manifest.json'


@dataclass
class BackupInfo:
    path: Path              # the set folder
    created: datetime
    reason: str
    source: str
    files: List[str]
    record_count: Optional[int]

    @property
    def label(self) -> str:
        rc = f", {self.record_count} records" if self.record_count is not None else ""
        why = f" - {self.reason}" if self.reason else ""
        return f"{self.created:%Y-%m-%d %H:%M:%S}{why}{rc}"


class BackupManager:
    """Manages backups and recovery"""

    def __init__(self, backup_dir: Optional[str] = None, max_backups: int = 20):
        self.backup_dir = Path(backup_dir) if backup_dir else Path.home() / '.patronhubdevs' / 'backups'
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.max_backups = max_backups
        self.last_error = ''

    # ----------------------------------------------------------- locations

    def source_dir(self, file_path) -> Path:
        src = Path(file_path).resolve()
        key = hashlib.sha256(str(src).lower().encode('utf-8')).hexdigest()[:10]
        safe_stem = ''.join(c if c.isalnum() or c in '-_' else '_' for c in src.stem)[:40] or 'table'
        return self.backup_dir / f"{safe_stem}-{key}"

    # ------------------------------------------------------------- create

    def create_backup(self, file_path, reason: str = '') -> Optional[Path]:
        """Copy the table's file set into a new verified backup set.
        Returns the set folder, or None (self.last_error says why)."""
        try:
            source = Path(file_path)
            files = file_set(source)
            if not files or files[0] != source:
                self.last_error = "The file to back up does not exist."
                return None
            parent = self.source_dir(source)
            parent.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
            set_dir = parent / stamp
            n = 1
            while set_dir.exists():                       # never reuse a folder
                set_dir = parent / f"{stamp}-{n}"
                n += 1
            set_dir.mkdir()

            entries = {}
            for f in files:
                before = sha256_file(f)
                dest = set_dir / f.name
                shutil.copy2(f, dest)
                after = sha256_file(dest)
                if before != after or sha256_file(f) != before:
                    shutil.rmtree(set_dir, ignore_errors=True)
                    self.last_error = (f"{f.name} changed while it was being backed up; "
                                       f"backup discarded.")
                    return None
                entries[f.name] = {'size': dest.stat().st_size, 'sha256': after}

            manifest = {
                'source': str(source.resolve()),
                'created': datetime.now().isoformat(timespec='seconds'),
                'reason': reason,
                'files': entries,
                'record_count': self._record_count(set_dir / source.name),
                'format': 1,
            }
            tmp = set_dir / (MANIFEST + '.tmp')
            tmp.write_text(json.dumps(manifest, indent=2), encoding='utf-8')
            os.replace(tmp, set_dir / MANIFEST)
            logger.info(f"Backup created for {source.name}: {set_dir.name} ({reason or 'no reason'})")
            self._rotate(parent, keep=set_dir)
            return set_dir
        except OSError as e:
            self.last_error = f"Backup failed: {e.strerror or e}"
            logger.error(f"Backup failed: {type(e).__name__}")
            return None

    @staticmethod
    def _record_count(dbf_copy: Path) -> Optional[int]:
        try:
            with open(dbf_copy, 'rb') as fh:
                head = fh.read(8)
            return int.from_bytes(head[4:8], 'little') if len(head) == 8 else None
        except OSError:
            return None

    # --------------------------------------------------------------- list

    def list_backups(self, file_path) -> List[BackupInfo]:
        parent = self.source_dir(file_path)
        out = []
        if not parent.exists():
            return out
        for set_dir in parent.iterdir():
            info = self.read_manifest(set_dir)
            if info:
                out.append(info)
        out.sort(key=lambda b: (b.created, b.path.name), reverse=True)
        return out

    def read_manifest(self, set_dir) -> Optional[BackupInfo]:
        try:
            m = json.loads((Path(set_dir) / MANIFEST).read_text(encoding='utf-8'))
            if not isinstance(m, dict) or not isinstance(m.get('files'), dict):
                return None
            return BackupInfo(Path(set_dir), datetime.fromisoformat(m['created']),
                              str(m.get('reason', '')), str(m.get('source', '')),
                              list(m['files']), m.get('record_count'))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def verify_backup(self, set_dir) -> Tuple[bool, str]:
        set_dir = Path(set_dir)
        try:
            m = json.loads((set_dir / MANIFEST).read_text(encoding='utf-8'))
            files = m['files']
            if not any(n.lower().endswith('.dbf') for n in files):
                return False, "The backup contains no .dbf file."
            for name, meta in files.items():
                if Path(name).name != name:                  # no paths inside the manifest
                    return False, f"Invalid file name in manifest: {name!r}"
                f = set_dir / name
                if not f.is_file():
                    return False, f"{name} is missing from the backup."
                if f.stat().st_size != meta['size'] or sha256_file(f) != meta['sha256']:
                    return False, f"{name} in the backup is damaged (checksum mismatch)."
            return True, "Backup verified"
        except (OSError, ValueError, KeyError, TypeError) as e:
            return False, f"The backup manifest is missing or unreadable ({type(e).__name__})."

    # ------------------------------------------------------------ restore

    def restore_backup(self, set_dir, target_path) -> Tuple[bool, str]:
        """Restore a verified set over `target_path`. The table must be closed
        by the caller. The current files are backed up first."""
        set_dir, target = Path(set_dir), Path(target_path)
        ok, msg = self.verify_backup(set_dir)
        if not ok:
            return False, f"Restore cancelled: {msg}"
        info = self.read_manifest(set_dir)
        dbf_name = next(n for n in info.files if n.lower().endswith('.dbf'))

        from core.integrity_validator import inspect_dbf
        check = inspect_dbf(set_dir / dbf_name)
        if check.fatal:
            return False, f"Restore cancelled: the backup copy is not a valid DBF ({check.fatal[0]})"

        pre = None
        if target.exists():
            pre = self.create_backup(target, reason='before restore')
            if pre is None:
                return False, f"Restore cancelled: could not back up the current file ({self.last_error})"

        work = make_work_dir(target.parent)
        try:
            staged = work / 'restore'
            staged.mkdir()
            for name in info.files:
                ext = Path(name).suffix
                dest = staged / (target.name if ext.lower() == '.dbf' else memo_name_for(target, ext).name)
                shutil.copy2(set_dir / name, dest)
            new_dbf = staged / target.name
            if sha256_file(new_dbf) != json.loads((set_dir / MANIFEST).read_text())['files'][dbf_name]['sha256']:
                return False, "Restore cancelled: staged copy does not match the backup."
            replace_file_set(new_dbf, target, work)
        except OSError as e:
            return False, (f"Restore failed - the current file was left in place "
                           f"(is it open in another program?): {e.strerror or e}")
        finally:
            remove_work_dir(work)
        logger.info(f"Restored {target.name} from backup {set_dir.name}")
        extra = f" The previous version was saved as backup {pre.name}." if pre else ""
        return True, f"Restored from backup {info.label}.{extra}"

    # ------------------------------------------------------------- rotate

    def _rotate(self, parent: Path, keep: Path):
        sets = sorted((p for p in parent.iterdir() if p.is_dir() and (p / MANIFEST).exists()),
                      key=lambda p: p.name, reverse=True)
        for old in sets[self.max_backups:]:
            if old == keep:
                continue
            shutil.rmtree(old, ignore_errors=True)
            logger.info(f"Removed old backup set {old.name}")

    def delete_backup(self, set_dir) -> bool:
        set_dir = Path(set_dir)
        if set_dir.is_dir() and (set_dir / MANIFEST).exists() and self.backup_dir in set_dir.parents:
            shutil.rmtree(set_dir)
            return True
        return False
