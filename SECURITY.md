# Security and data-integrity notes

Audit date: 2026-12-08 · Scope: all code in `app/`, `core/`, `services/`, `main.py`,
`packaging/`, dependencies in `requirements*.txt`.

## Design properties

* **Offline.** The application makes no network connections (no imports of
  `socket`, `urllib`, `http`, `requests`; verified by source search).
* **No code execution from data.** No `eval`, `exec`, `pickle`, `marshal`,
  `shelve`, `subprocess`, `os.system` or dynamic imports. DBF/CSV/XLSX content is
  only ever treated as data. The only settings file (`recent_files.json`) is
  read with `json` and shape-checked.
* **XML safety.** `.xlsx` import uses openpyxl with **defusedxml** installed
  (runtime dependency) — openpyxl then parses with defusedxml, which blocks XML
  entity-expansion ("billion laughs") and external-entity attacks.
* **No record data in logs.** Logs (`%USERPROFILE%\.patronhubdevs\logs`) contain
  file names, record numbers, field names and exception *types* — never cell
  values (enforced by a test).

* **Working snapshots.** When a file gets its first unsaved change, the file as
  loaded is copied into a private temporary folder (`%TEMP%\phd-dbf-base-*`,
  created with `tempfile.mkdtemp`: unique name, owner-only on POSIX) so saves can be
  replayed exactly. It is deleted on save, discard, close and normal exit. After a
  crash it may remain in `%TEMP%`; it contains a copy of the table and can be deleted.
* **No cross-document effects.** Each open file has its own engine, models, pending
  changes, snapshot, fingerprint and error state; temporary/work folders are unique
  per operation (verified by tests that save/fail one document while others are open).

## Findings and remediation

| # | Severity | Finding | Fix |
|---|---|---|---|
| 1 | High | Cell edits were never written correctly (direct field assignment outside `with record:`; GUI row/column used as record/field); writes were buffered and not on disk until close | Fixed earlier in this release: validated write inside `with record:`, flush + fsync, re-read through a separate handle |
| 2 | High | A malformed numeric/date value (e.g. `.`) crashed loading and left the Qt model half-reset | Per-field tolerant reading; blank-like values = empty; other bad values shown raw and preserved byte-for-byte |
| 3 | High | Truncated files, missing memo files, corrupt headers were handed straight to the dbf library (crash mid-read or vague error) | `core/integrity_validator.inspect_dbf` validates header, field descriptors, record length, file size and memo presence **before** opening; unsafe files are refused with an actionable message |
| 4 | Medium | Backups were keyed by file *name* only: same-named tables in different folders shared one backup list, and rotation could delete another table's backups | One folder per source path (hash of full path); whole backup sets |
| 5 | Medium | Backup rotation counted `.dbf` and memo files separately and could delete a memo while keeping its `.dbf` | Rotation by set; every set has a SHA-256 manifest |
| 6 | Medium | Restore copied directly over the live file; its safety copy (`.pre_restore.bak`) was overwritten each time | Restore verifies hashes, backs up the current version as a normal backup set, stages the files, then swaps them in; failure leaves the current file in place |
| 7 | Medium | Import / structure changes used fixed temp names next to the table (`X__import_tmp.dbf`, `.migrating`) and **deleted** any existing file with that name | `tempfile.mkdtemp()` work folder inside the target folder; old files moved aside and restored on failure |
| 8 | Medium | Excel export turned text starting with `=` into a live formula (data change + formula injection when opened) | Text cells are forced to string type |
| 9 | Medium | A read-only or locked file could not be opened at all | Falls back to read-only mode; every write path refuses with a clear reason; editing actions disabled |
| 10 | Low | Rejected input and raw malformed values were written to the log | Removed; only categories / types are logged |
| 11 | Low | `chardet` was imported eagerly but never used, making it a hidden hard dependency | Import made lazy/optional; removed from runtime requirements |
| 12 | Low | Save As copied files without verifying and could leave a stale memo file beside the target | Copy staged and verified (opens, record count), existing target backed up, then swapped in |
| 13 | Low | Unhandled exceptions in Qt slots were only printed to a console that the GUI build does not have | Global exception hook logs the stack (without the message) and shows a dialog |
| 14 | Low | `recent_files.json` of an unexpected shape could crash start-up | Shape validation; written atomically |

## Remaining risks (not fixed)

| Severity | Risk | Mitigation / action |
|---|---|---|
| Medium | **No record locking.** Editing a table that another program (FoxPro, a POS system, etc.) is writing at the same time can interleave writes | Close the other program first. If Windows reports the file in use, the editor opens it read-only |
| Medium | **Index files are not updated** (`.CDX/.IDX/.NDX/.MDX`) | Rebuild indexes in the owning application after editing |
| Low | **CSV export**: values beginning with `= + - @` may be interpreted as formulas when the CSV is opened in Excel. Values are exported unchanged by design (changing them would alter data) | Open CSV exports via Excel's import wizard, or use Excel export |
| Low | Very large CSV/XLSX files are read fully into memory | Split very large imports |
| Low | Numeric values with more than ~15 significant digits lose precision (dbf 0.99.11 reads N fields as float) | Avoid editing such values |
| Low | Flushing uses dbf 0.99.11 internals (`_meta.dfd/_meta.mfd`); malformed-value preservation uses `_meta[...]`, `record._data` | `dbf` is pinned to 0.99.11; re-run the full test suite before upgrading |
| Info | The Windows executable is **not code-signed** | Sign with your own certificate (`signtool`) if required; the build reports the signature status |

## Dependencies (runtime)

| Package | Version | License | Why |
|---|---|---|---|
| PySide6 (+ shiboken6, Qt 6) | 6.12.1 | LGPLv3 / GPL / commercial (Qt for Python) | GUI. The standalone build ships PySide6/Qt as separate shared libraries, which is the usual way to meet LGPL relinking requirements — review against your distribution terms |
| dbf | 0.99.11 | BSD (per package metadata) | DBF read/write |
| openpyxl | 3.1.5 | MIT | Excel import/export |
| et-xmlfile | (openpyxl dep) | MIT | |
| defusedxml | 0.7.1 | PSF License | safe XML parsing for openpyxl |

Development only: pytest, pytest-qt, pillow. Build only: nuitka 4.4.1, ordered-set,
zstandard. PyInstaller and chardet are no longer required.

**Nuitka is licensed AGPL-3.0-or-later** (package metadata). The package metadata
does not state how that applies to programs compiled with it — confirm Nuitka's
licensing terms for compiled output before commercial distribution.

**Known vulnerabilities:** `pip-audit` (PyPI advisory database) on 2026-12-08 reported
*no known vulnerabilities* for `requirements.txt`, `requirements-dev.txt` and
`requirements-build.txt` (all transitive pins resolved). Re-run before each release:
`pip install pip-audit && pip-audit -r requirements.txt`.

## Reporting

Report security issues to PatronHubDevs IT Services.
