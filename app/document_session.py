"""
DBFDocumentSession - one open DBF document.

Each session owns its own DBFEngine (opened READ-ONLY - the session never
writes through it), table model, proxy model, pending-change list, file
fingerprint, read-only state and error state. Nothing is shared between
sessions, so an operation on one document cannot touch another.

Editing model
-------------
Edits are validated immediately (same rules as before) and applied to the
model's in-memory working copy; they are recorded as an ordered list of
operations. The document is "modified" while that list is non-empty.

Base snapshot: when the first pending change is made, the file set as loaded
is copied into a private temporary folder (tempfile.mkdtemp, removed on save,
discard and close). Saves replay the operations on that snapshot, so "my
version" is always exactly what was loaded plus the user's edits - even if
another program changed the file meanwhile. A first edit is refused if the
file already changed on disk since it was loaded (reload first).

Saving (save / save_as) never edits the original in place:
  1. refuse if the file is read-only, or changed on disk since it was loaded
     (unless the caller explicitly chooses to overwrite);
  2. back up the current file set at the target (DBF + memo);
  3. copy the base snapshot into a private work folder next to the target;
  4. replay the operations on the copy through DBFEngine (each write verified);
  5. compare every record and deleted flag of the copy with what the user sees;
  6. close this session's read handle and swap the copy in (old set moved aside
     and restored if the swap fails);
  7. reopen, refresh the fingerprint, clear the operations.
If any step fails, the original file set is unchanged, the operations are
kept, and the document stays modified.
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tempfile
import uuid
import weakref
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, Signal

from core.dbf_engine import DBFEngine
from core.safe_files import (
    file_set, make_work_dir, memo_name_for, remove_work_dir, replace_file_set,
)
from core.validation import FieldValidationError

logger = logging.getLogger(__name__)

FULL_HASH_LIMIT = 64 * 1024 * 1024      # hash whole files up to 64 MB, else head+tail


# ---------------------------------------------------------------- identity

def normalized_path(path) -> str:
    """Absolute, symlink-resolved, case-normalised (on Windows) path string."""
    return os.path.normcase(os.path.realpath(os.path.abspath(str(path))))


def same_file(a, b) -> bool:
    """True if two paths refer to the same physical file (handles case, relative
    paths, symlinks, 8.3 names, mapped drives via file identity)."""
    if normalized_path(a) == normalized_path(b):
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def fingerprint(dbf_path) -> Tuple:
    """Content-aware identity of the DBF file set: per file name, size,
    mtime_ns, file id and a SHA-256 (whole file up to 64 MB, otherwise first
    and last 1 MB). Timestamps alone are not relied on."""
    out = []
    for f in sorted(file_set(dbf_path), key=lambda p: p.name.lower()):
        st = f.stat()
        h = hashlib.sha256()
        with open(f, 'rb') as fh:
            if st.st_size <= FULL_HASH_LIMIT:
                for chunk in iter(lambda: fh.read(1024 * 1024), b''):
                    h.update(chunk)
            else:
                h.update(fh.read(1024 * 1024))
                fh.seek(-1024 * 1024, os.SEEK_END)
                h.update(fh.read(1024 * 1024))
        out.append((f.name.lower(), st.st_size, st.st_mtime_ns, st.st_ino, h.hexdigest()))
    return tuple(out)


def probe_writable(path) -> Optional[str]:
    """None if the file set can be opened for writing, else the reason."""
    for f in file_set(path):
        try:
            with open(f, 'r+b'):
                pass
        except PermissionError:
            return ("The file is read-only, you do not have write permission, or another "
                    "program has it locked.")
        except OSError as e:
            return f"The file cannot be opened for writing ({e.strerror or e})."
    return None


@dataclass
class SaveResult:
    ok: bool
    status: str          # saved | nothing | external_change | read_only | error
    message: str


class _ExportView:
    """Duck-typed engine view of the session's *current* (unsaved) state, used
    by CSV/Excel export so exports match what the user sees."""

    def __init__(self, session: "DBFDocumentSession"):
        self._s = session
        self.table = session.engine.table

    def get_field_definitions(self):
        return self._s.engine.get_field_definitions()

    def get_records(self, include_deleted=True):
        return list(self._s.table_model.records)

    def is_deleted(self, recno):
        return self._s.table_model.deleted[recno]

    def format_value(self, field_name, value):
        return self._s.engine.format_value(field_name, value)


class DBFDocumentSession(QObject):
    modified_changed = Signal(bool)
    state_changed = Signal()          # path, read-only, record count, errors...

    def __init__(self, backup_manager, parent=None):
        super().__init__(parent)
        from app.table_model import DBFTableModel, DBFFilterProxyModel
        self.document_id = uuid.uuid4().hex
        self.backup_manager = backup_manager
        self.file_path: Optional[Path] = None
        self.engine: Optional[DBFEngine] = None
        self.table_model = DBFTableModel(self)
        self.table_model.session = self
        self.proxy_model = DBFFilterProxyModel(self)
        self.proxy_model.setSourceModel(self.table_model)
        self.ops: List[tuple] = []
        # Undo history of the pending changes: each entry is one user action
        # (label, number of ops it added). Redo entries keep the ops themselves.
        self.undo_stack: List[Tuple[str, int]] = []
        self.redo_stack: List[Tuple[str, List[tuple]]] = []
        self.read_only = False
        self.read_only_reason = ''
        self.is_loading = False
        self.is_saving = False
        self.last_error = ''
        self.open_warnings: List[str] = []
        self._fingerprint = None
        self._base_dir: Optional[Path] = None
        self._base_finalizer = None
        self.closed = False

    # ------------------------------------------------------------ open/close

    def open(self, path) -> bool:
        self.is_loading = True
        try:
            path = Path(os.path.abspath(str(path)))
            engine = DBFEngine()
            if not engine.open(str(path), read_only=True):
                self.last_error = engine.last_error
                return False
            self.file_path = path
            self.engine = engine
            reason = probe_writable(path)
            self.read_only = reason is not None
            self.read_only_reason = reason or ''
            self.open_warnings = list(engine.open_warnings)
            self.table_model.set_database(engine)
            self._fingerprint = fingerprint(path)
            self.ops.clear()
            self._clear_history()
            self.last_error = ''
            logger.info(f"Session {self.document_id[:8]} opened {path.name}"
                        f"{' (read-only)' if self.read_only else ''}")
            return True
        except Exception as e:
            self.last_error = f"{type(e).__name__}: {e}"
            if self.engine is not None:
                self.engine.close()
            self.engine = None
            return False
        finally:
            self.is_loading = False

    def close(self):
        """Release the file handle and drop all data held for this document."""
        if self.engine is not None:
            self.engine.close()
        self.engine = None
        self.table_model.set_database(None)
        self.ops.clear()
        self._clear_history()
        self._drop_base_snapshot()
        # break model <-> session references so nothing keeps this document alive
        self.table_model.session = None
        self.proxy_model.setSourceModel(None)
        self.closed = True
        logger.info(f"Session {self.document_id[:8]} closed")

    # --------------------------------------------------------------- state

    @property
    def is_modified(self) -> bool:
        return bool(self.ops)

    @property
    def record_count(self) -> int:
        return len(self.table_model.records)

    @property
    def encoding(self) -> str:
        return self.engine.encoding if self.engine else ''

    @property
    def schema(self):
        return self.engine.get_field_definitions() if self.engine else []

    @property
    def display_name(self) -> str:
        return self.file_path.name if self.file_path else 'Untitled'

    def is_same_file(self, path) -> bool:
        return self.file_path is not None and same_file(self.file_path, path)

    def export_view(self):
        return _ExportView(self)

    def _changed(self, was_modified: bool):
        if was_modified != self.is_modified:
            self.modified_changed.emit(self.is_modified)
        self.state_changed.emit()

    def _blocked(self) -> Optional[str]:
        if self.engine is None:
            return "The document is closed."
        if self.read_only:
            return "This file is open read-only; changes cannot be made. " + self.read_only_reason
        if self.is_saving:
            return "The document is being saved."
        if not self.ops:
            return self._take_base_snapshot()
        return None

    def _take_base_snapshot(self) -> Optional[str]:
        """Called before the first pending change. Refuses if the file changed on
        disk since it was loaded (the view would be stale)."""
        if self.changed_on_disk():
            return (f"{self.display_name} was changed on disk since it was opened. "
                    f"Reload it (File › Reload from Disk) before editing.")
        self._drop_base_snapshot()
        try:
            base = Path(tempfile.mkdtemp(prefix="phd-dbf-base-"))
            for f in file_set(self.file_path):
                shutil.copy2(f, base / f.name)
        except OSError as e:
            return f"Could not prepare the document for editing: {e.strerror or e}"
        if self.changed_on_disk():                     # changed while copying
            shutil.rmtree(base, ignore_errors=True)
            return f"{self.display_name} changed while it was being prepared for editing; reload it."
        self._base_dir = base
        # removed when this session is dropped or the interpreter exits, even if
        # the window was destroyed without the normal close path
        self._base_finalizer = weakref.finalize(self, shutil.rmtree, str(base), True)
        return None

    def _drop_base_snapshot(self):
        if self._base_finalizer is not None:
            self._base_finalizer()                # runs rmtree once, then detaches
            self._base_finalizer = None
        elif self._base_dir is not None:
            shutil.rmtree(self._base_dir, ignore_errors=True)
        self._base_dir = None

    # ------------------------------------------------------------- editing

    def set_value(self, recno: int, field_name: str, value: Any) -> Tuple[bool, str]:
        return self.update_fields(recno, {field_name: value})

    def update_fields(self, recno: int, data: Dict[str, Any]) -> Tuple[bool, str]:
        blocked = self._blocked()
        if blocked:
            return False, blocked
        model = self.table_model
        if not 0 <= recno < len(model.records):
            self._drop_unused_snapshot()
            return False, f"Record number {recno + 1} does not exist."
        if model.deleted[recno]:
            self._drop_unused_snapshot()
            return False, f"Record {recno + 1} is marked deleted; restore it before editing."
        try:
            values = self.engine.coerce_record(data)
        except Exception as e:
            self._drop_unused_snapshot()
            return False, str(e)
        current = model.records[recno]
        changes = {k: v for k, v in values.items() if not DBFEngine._same(current.get(k), v)}
        if not changes:
            self._drop_unused_snapshot()
            return True, "No change"
        was = self.is_modified
        old = {k: current.get(k) for k in changes}
        label = (f"edit of {next(iter(changes))} in record #{recno + 1}" if len(changes) == 1
                 else f"edit of record #{recno + 1}")
        self._push(label, [('set', recno, changes, old)])
        model.apply_values(recno, changes)
        self._changed(was)
        return True, "Changed (not saved yet)"

    def append_record(self, data: Optional[Dict[str, Any]] = None) -> Tuple[bool, str, int]:
        blocked = self._blocked()
        if blocked:
            return False, blocked, -1
        try:
            values = self.engine.coerce_record(data or {})
        except FieldValidationError as e:
            self._drop_unused_snapshot()
            return False, str(e), -1
        full = self.engine.blank_record()
        full.update(values)
        was = self.is_modified
        self._push(f"add record #{len(self.table_model.records) + 1}", [('append', values, dict(full))])
        recno = self.table_model.append_row(full)
        self._changed(was)
        return True, f"Record {recno + 1} added (not saved yet)", recno

    def duplicate_record(self, recno: int) -> Tuple[bool, str, int]:
        blocked = self._blocked()
        if blocked:
            return False, blocked, -1
        if not 0 <= recno < self.record_count:
            self._drop_unused_snapshot()
            return False, f"Record number {recno + 1} does not exist.", -1
        was = self.is_modified
        copy = dict(self.table_model.records[recno])
        self._push(f"duplicate of record #{recno + 1}", [('duplicate', recno, copy)])
        new = self.table_model.append_row(copy)
        self._changed(was)
        return True, f"Record {recno + 1} duplicated as record {new + 1} (not saved yet)", new

    def delete_records(self, recnos: List[int]) -> Tuple[bool, str]:
        return self._set_deleted(recnos, True)

    def undelete_records(self, recnos: List[int]) -> Tuple[bool, str]:
        return self._set_deleted(recnos, False)

    def _set_deleted(self, recnos, flag) -> Tuple[bool, str]:
        blocked = self._blocked()
        if blocked:
            return False, blocked
        targets = [r for r in recnos if 0 <= r < self.record_count and self.table_model.deleted[r] != flag]
        if not targets:
            self._drop_unused_snapshot()
            return False, "Nothing to change."
        was = self.is_modified
        what = "delete" if flag else "restore"
        self._push(f"{what} of {len(targets)} record(s)" if len(targets) > 1 else f"{what} of record #{targets[0] + 1}",
                   [('delete' if flag else 'undelete', r) for r in targets])
        for r in targets:
            self.table_model.set_deleted(r, flag)
        self._changed(was)
        verb = "marked deleted" if flag else "restored"
        return True, f"{len(targets)} record(s) {verb} (not saved yet)"

    # ------------------------------------------------------------ undo / redo

    def _push(self, label: str, ops: List[tuple]):
        self.ops.extend(ops)
        self.undo_stack.append((label, len(ops)))
        self.redo_stack.clear()

    def _clear_history(self):
        self.undo_stack.clear()
        self.redo_stack.clear()

    @property
    def can_undo(self) -> bool:
        return bool(self.undo_stack) and not self.is_saving

    @property
    def can_redo(self) -> bool:
        return bool(self.redo_stack) and not self.is_saving and not self.read_only

    @property
    def undo_label(self) -> str:
        return self.undo_stack[-1][0] if self.undo_stack else ''

    @property
    def redo_label(self) -> str:
        return self.redo_stack[-1][0] if self.redo_stack else ''

    @staticmethod
    def _op_recno(op) -> Optional[int]:
        return op[1] if op[0] in ('set', 'delete', 'undelete') else None

    def undo(self) -> Tuple[bool, str, Optional[int]]:
        """Revert the most recent unsaved action (in memory only - nothing is
        written). Returns (ok, message, record number to select)."""
        if not self.can_undo:
            return False, "Nothing to undo.", None
        label, n = self.undo_stack.pop()
        group = self.ops[-n:]
        del self.ops[-n:]
        was = True
        model = self.table_model
        recno = None
        for op in reversed(group):
            kind = op[0]
            if kind == 'set':
                model.apply_values(op[1], op[3])
            elif kind in ('append', 'duplicate'):
                recno = model.remove_last_row()
            elif kind == 'delete':
                model.set_deleted(op[1], False)
            elif kind == 'undelete':
                model.set_deleted(op[1], True)
            recno = self._op_recno(op) if self._op_recno(op) is not None else recno
        self.redo_stack.append((label, group))
        self._drop_unused_snapshot()
        self._changed(was)
        if recno is not None and recno >= len(model.records):
            recno = len(model.records) - 1 if model.records else None
        return True, f"Undid {label}", recno

    def redo(self) -> Tuple[bool, str, Optional[int]]:
        """Re-apply the most recently undone action."""
        if not self.redo_stack:
            return False, "Nothing to redo.", None
        blocked = self._blocked()          # read-only / changed on disk / snapshot
        if blocked:
            return False, blocked, None
        label, group = self.redo_stack.pop()
        was = self.is_modified
        model = self.table_model
        recno = None
        for op in group:
            kind = op[0]
            if kind == 'set':
                model.apply_values(op[1], op[2])
                recno = op[1]
            elif kind in ('append', 'duplicate'):
                recno = model.append_row(dict(op[2]))
            elif kind == 'delete':
                model.set_deleted(op[1], True)
                recno = op[1]
            elif kind == 'undelete':
                model.set_deleted(op[1], False)
                recno = op[1]
        self.ops.extend(group)
        self.undo_stack.append((label, len(group)))
        self._changed(was)
        return True, f"Redid {label}", recno

    def _drop_unused_snapshot(self):
        if not self.ops:
            self._drop_base_snapshot()

    def discard_changes(self) -> bool:
        """Drop pending changes and reload from disk."""
        was = self.is_modified
        self.ops.clear()
        self._clear_history()
        self._drop_base_snapshot()
        ok = self.reload()
        self._changed(was)
        return ok

    def reload(self) -> bool:
        """Re-read the file from disk. Refused while there are pending changes
        (use discard_changes to drop them deliberately)."""
        if self.ops:
            self.last_error = "There are unsaved changes; save or discard them first."
            return False
        path = self.file_path
        if self.engine is not None:
            self.engine.close()
        self.engine = None
        ok = self.open(path)
        self.state_changed.emit()
        return ok

    # ------------------------------------------------------ external change

    def changed_on_disk(self) -> bool:
        if self.file_path is None or self._fingerprint is None:
            return False
        try:
            return fingerprint(self.file_path) != self._fingerprint
        except OSError:
            return True          # missing/unreadable counts as changed

    def file_missing(self) -> bool:
        return self.file_path is not None and not self.file_path.exists()

    # ---------------------------------------------------------------- save

    def save(self, overwrite_external_changes: bool = False) -> SaveResult:
        if not self.ops:
            return SaveResult(True, 'nothing', "No changes to save.")
        if self.read_only:
            return SaveResult(False, 'read_only', "This file is open read-only. Use Save As to save a copy. "
                                                  + self.read_only_reason)
        reason = probe_writable(self.file_path)
        if reason:
            return SaveResult(False, 'read_only', reason + " Your changes are kept; use Save As to save a copy.")
        if self.file_missing():
            return SaveResult(False, 'external_change',
                              f"{self.display_name} no longer exists on disk. Use Save As to save your changes.")
        if self.changed_on_disk() and not overwrite_external_changes:
            return SaveResult(False, 'external_change',
                              f"{self.display_name} was changed by another program since it was opened. "
                              f"Saving now could overwrite those changes.")
        return self._write_to(self.file_path, backup_reason="before save")

    def save_as(self, target) -> SaveResult:
        target = Path(os.path.abspath(str(target)))
        if target.suffix.lower() != '.dbf':
            target = target.with_suffix('.dbf')
        if self.file_path is not None and same_file(target, self.file_path):
            return self.save()
        result = self._write_to(target, backup_reason="overwritten by Save As")
        return result

    def _write_to(self, target: Path, backup_reason: str) -> SaveResult:
        self.is_saving = True
        work = None
        try:
            source = self.file_path
            base = (self._base_dir / source.name) if self._base_dir is not None else source
            if not base.exists():
                return SaveResult(False, 'error', "The document's working snapshot is missing; "
                                                  "use Save As or reload the file.")
            if target.exists():
                if self.backup_manager.create_backup(target, backup_reason) is None:
                    return SaveResult(False, 'error', f"Backup failed, nothing was saved: "
                                                      f"{self.backup_manager.last_error}")
            work = make_work_dir(target.parent)
            staged = work / target.name
            for f in file_set(base):
                dest = staged if f.suffix.lower() == '.dbf' else memo_name_for(staged, f.suffix)
                shutil.copy2(f, dest)

            # replay operations on the copy (each engine write is verified)
            eng = DBFEngine()
            if not eng.open(str(staged)):
                return SaveResult(False, 'error', f"Could not open the working copy: {eng.last_error}")
            try:
                for op in self.ops:
                    ok, msg = self._apply(eng, op)
                    if not ok:
                        return SaveResult(False, 'error', f"Save failed, nothing was changed on disk: {msg}")
                eng.save()
            finally:
                eng.close()

            # verify the copy is exactly what the user sees
            problem = self._verify(staged)
            if problem:
                return SaveResult(False, 'error', f"Save verification failed, nothing was changed on disk: {problem}")

            # swap in
            same_target = target == source or same_file(target, source)
            if same_target and self.engine is not None:
                self.engine.close()
            try:
                replace_file_set(staged, target, work)
            except OSError as e:
                if same_target:
                    self.engine.open(str(source), read_only=True)
                return SaveResult(False, 'error',
                                  f"Could not replace {target.name} (is it open in another program?). "
                                  f"The file on disk is unchanged and your changes are kept: {e.strerror or e}")

            # the document now refers to the saved file
            was = self.is_modified
            self.ops.clear()
            self._clear_history()
            self._drop_base_snapshot()
            if self.engine is not None:
                self.engine.close()
            self.engine = None
            if not self.open(target):
                self._changed(was)
                return SaveResult(False, 'error', f"Saved, but the file could not be reopened: {self.last_error}")
            self._changed(was)
            logger.info(f"Session {self.document_id[:8]} saved {target.name}")
            return SaveResult(True, 'saved', f"Saved {target.name}")
        except OSError as e:
            return SaveResult(False, 'error', f"Save failed, the file on disk is unchanged: {e.strerror or e}")
        finally:
            self.is_saving = False
            if work is not None:
                remove_work_dir(work)

    @staticmethod
    def _apply(eng: DBFEngine, op) -> Tuple[bool, str]:
        kind = op[0]
        if kind == 'set':
            return eng.update_record_fields(op[1], op[2])
        if kind == 'append':
            return eng.append_record(op[1])
        if kind == 'duplicate':
            return eng.duplicate_record(op[1]), eng.last_error
        if kind == 'delete':
            return eng.delete_record(op[1]), eng.last_error
        if kind == 'undelete':
            return eng.undelete_record(op[1]), eng.last_error
        return False, f"unknown operation {kind}"

    def _verify(self, staged: Path) -> Optional[str]:
        check = DBFEngine()
        if not check.open(str(staged), read_only=True):
            return check.last_error
        try:
            model = self.table_model
            if check.get_record_count() != len(model.records):
                return f"{check.get_record_count()} records written, {len(model.records)} expected"
            for recno, rec in enumerate(check.get_records()):
                if check.is_deleted(recno) != model.deleted[recno]:
                    return f"record {recno + 1}: deleted flag differs"
                expected = model.records[recno]
                for name, value in rec.items():
                    if not DBFEngine._same(value, expected.get(name)):
                        return f"record {recno + 1} field {name} differs"
            return None
        finally:
            check.close()
