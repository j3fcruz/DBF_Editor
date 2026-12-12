# Changelog

## Unreleased — multi-document workspace

### Added
- Tabbed workspace: open many DBF files at once (multi-select, drag & drop, several
  command-line paths); one independent document session per file.
- Duplicate-open detection by physical file identity (path normalisation, symlinks,
  hard links); disambiguated tab titles for same-named files.
- Save All, per-document modified indicator, Save / Discard / Cancel on tab close,
  Close Others / to the Right / All, application exit and Windows session end.
- Reopen Closed Document, Open Documents panel, empty-state start page.
- Workspace search (active file or all open files) with navigation to the exact record.
- External change detection (size, mtime, file id, content hash) with reload /
  Save As / explicit overwrite (other version backed up first).
- Per-document record navigation bar; Records and Database menus; Save All icon.

- Undo / Redo per document (Edit menu, toolbar, **Ctrl+Z**, **Ctrl+Y** / Ctrl+Shift+Z) for
  unsaved changes: cell edits, Edit Record (one step), add, duplicate, delete/restore
  (multi-row = one step). Menu text names the step ("Undo edit of NAME in record #2").
  History starts at the last save; Save, Discard and Reload clear it. Ctrl+Z inside an
  open cell editor or the filter box undoes typing there.

### Changed
- **Editing is now buffered**: edits are validated immediately but written only on
  Save. Saves replay the changes on a snapshot copy, verify every record, then swap the
  file in — all-or-nothing per file. (Previously each edit was written immediately.)
- Exports include unsaved changes (they export what is on screen).
- Structure changes save pending changes first.

### Fixed
- Sort state shown in the status bar now follows code-driven sorting too.
- Row numbers in the No. column are now the visible position (1..N) instead of the
  physical DBF record number, so deleted/filtered rows no longer leave gaps and a new
  record continues the sequence. The physical record number is in the row-number tooltip
  and the status bar ("Row 21 (record #34)"); search results label it "Record #".

## 1.0.0 — 2026-12-08

### Fixed
- Cell edits failed with `DbfError: unable to modify fields individually except in 'with' or 'Process()'`;
  edits now validate, write inside `with record:`, flush + fsync, and are re-read from disk.
- Clicking a cell attempted a write; editing used GUI row/column positions as record/field numbers.
- Edits and deletes stayed in a memory buffer until the file was closed.
- An empty table was treated as "not open".
- Loading crashed on legacy numeric values such as `.` (left the table model half-reset).
- Files opened sorted by the first column, descending, instead of record order.
- CSV import: invalid field names, no type inference, silent row loss, BOM in the first header.
- Add/Rename/Delete Column always failed (backup called without a path); rename would have blanked values;
  memo files were not moved with the table.
- Backups of same-named tables in different folders were mixed and could be deleted by each other's rotation.
- Excel export turned text starting with `=` into formulas.

### Added
- Structural header validation before opening (truncated files, missing memo file, corrupt descriptors).
- Read-only mode for read-only or locked files.
- Verified backup sets with SHA-256 manifests; File › Back Up Now; File › Restore from Backup.
- Tools › Validate DBF.
- Malformed values shown in red and preserved byte-for-byte.
- Live search, **No.** header to sort by record number, fitted column widths.
- Professional toolbar and application icons (original artwork) and Windows `.ico`.
- `--self-test`, `--version`, open file from the command line.
- Nuitka build scripts (`packaging/build_nuitka.ps1`, `packaging/build_nuitka.sh`), BUILD.md, SECURITY.md.

### Changed
- Requirements split into `requirements.txt` (runtime, exact pins), `requirements-dev.txt`, `requirements-build.txt`;
  `defusedxml` added (safe .xlsx parsing); `chardet` and PyInstaller removed.
- Logs no longer contain cell values.
- Temporary files use unique work folders (`tempfile.mkdtemp`) instead of fixed names.
