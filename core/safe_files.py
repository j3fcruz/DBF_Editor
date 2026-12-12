"""
Safe file-set operations for DBF tables (.dbf + memo sidecar).

* Work files live in a uniquely named hidden folder created with
  tempfile.mkdtemp() *inside the target folder* - never a fixed name that
  could clobber a user file, and on the same volume so os.replace() is a
  rename, not a copy.
* Replacing a table moves the old file set aside first and moves it back
  if any step fails. The old set is only deleted after the new set is in
  place. This is not an atomic transaction (two or three renames happen),
  but at every point either the old or the new complete set exists on disk.
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tempfile
from pathlib import Path
from typing import Dict, List

logger = logging.getLogger(__name__)

MEMO_EXTS = ('.dbt', '.fpt')
WORK_PREFIX = '.phd-dbf-work-'


def file_set(dbf_path) -> List[Path]:
    """The .dbf plus any memo sidecar that exists (case-insensitive extension)."""
    p = Path(dbf_path)
    out = [p] if p.exists() else []
    if p.parent.exists():
        wanted = {p.stem.lower() + e for e in MEMO_EXTS}
        for sib in p.parent.iterdir():
            if sib.name.lower() in wanted and sib.is_file():
                out.append(sib)
    return out


def memo_name_for(target_dbf, memo_suffix: str) -> Path:
    """Memo sidecar name for `target_dbf`, matching the .dbf extension's case
    (ANNA6.DBF -> ANNA6.DBT, data.dbf -> data.dbt)."""
    target_dbf = Path(target_dbf)
    suffix = memo_suffix.upper() if target_dbf.suffix.isupper() else memo_suffix.lower()
    return target_dbf.with_suffix(suffix)


def make_work_dir(target_dir) -> Path:
    return Path(tempfile.mkdtemp(prefix=WORK_PREFIX, dir=str(target_dir)))


def remove_work_dir(work: Path):
    try:
        shutil.rmtree(work)
    except OSError as e:
        logger.warning(f"Could not remove work folder {work.name}: {e}")


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def fsync_file(path):
    with open(path, 'rb+') as fh:
        os.fsync(fh.fileno())


def replace_file_set(new_dbf: Path, target_dbf: Path, work: Path) -> None:
    """Move the table whose .dbf is `new_dbf` (inside `work`) into place as
    `target_dbf`. Existing target files (dbf + memo) are moved into `work`
    first and restored if anything fails. Raises on failure."""
    target_dbf = Path(target_dbf)
    aside_dir = work / 'previous'
    aside_dir.mkdir(exist_ok=True)
    aside: Dict[Path, Path] = {}
    placed: List[Path] = []
    try:
        for f in file_set(target_dbf):
            dest = aside_dir / f.name
            os.replace(f, dest)
            aside[dest] = f
        for f in file_set(new_dbf):
            dest = target_dbf if f.suffix.lower() == '.dbf' else memo_name_for(target_dbf, f.suffix)
            os.replace(f, dest)
            placed.append(dest)
    except Exception:
        logger.error("Replacing file set failed; restoring the previous files")
        for p in placed:
            try:
                p.unlink()
            except OSError:
                pass
        for moved, original in aside.items():
            os.replace(moved, original)
        raise


def find_leftovers(folder) -> List[Path]:
    """Work folders left behind by an interrupted operation (crash/power loss)."""
    try:
        return sorted(p for p in Path(folder).iterdir() if p.is_dir() and p.name.startswith(WORK_PREFIX))
    except OSError:
        return []
