# PatronHubDevs DBF Editor

**Simple. Reliable. Direct DBF Editing.** — an offline Windows desktop editor for
dBASE / FoxPro / Visual FoxPro `.dbf` tables. Version **1.0.0** (`app/version.py`).

No network access, no accounts, no telemetry.

## Multi-document workspace

Open several DBF files at once — **File › Open** (multi-select), drag files onto the
window, Open Recent, or pass several paths on the command line. Each file opens in
its own tab with its own engine, data, filter, sorting, selection, code page and
unsaved changes; nothing is shared between tabs.

* Opening a file that is already open (by any path spelling, symlink or hard link)
  activates its existing tab. Files with the same name in different folders get
  tabs labelled `name.dbf — folder`; the tooltip shows the full path.
* If one file of a multi-file selection cannot be opened, the others still open and
  you get a per-file report.
* Tab menu (right-click): Save, Close, Close Others, Close Tabs to the Right, Close
  All, Copy Full Path, Reopen Closed Document (Ctrl+Shift+T).
* **View › Open Documents** (left panel) lists open files with modified / read-only state.
* **Edit › Search Workspace** (Ctrl+Shift+F) searches the active file or all open
  files (unsaved edits included). Clicking a result switches to the file and selects
  the record; if the file's filter hides it, the filter is cleared and you are told.

## Features

| Area | What it does |
|---|---|
| Open | Validates the file header first; refuses truncated/corrupt files with a clear reason; opens **read-only** if the file is read-only or locked by another program |
| Edit | Type in a cell (or **Edit Record**, Ctrl+E, for memo fields). Every value is validated against its field (width, decimals, date, logical, code page) when you enter it; invalid values are refused and nothing changes |
| Undo / Redo | **Ctrl+Z** / **Ctrl+Y** (or Ctrl+Shift+Z), per file, for changes not yet saved; each action (a cell edit, an Edit Record form, a multi-row delete) is one step. Saving starts a new history |
| Records | Add, Duplicate, Delete (standard DBF soft delete — **View › Show Deleted Records** and **Records › Restore** to undo) |
| Fields | Add / Rename / Delete field — saves pending changes first, rebuilds the table in a temporary folder, verifies it, then swaps it in; a backup is taken first |
| Filter / sort | Per-file filter (all fields or one, exact match) as you type; click a column header to sort; click **No.** to sort by record number ▲/▼; record navigation bar |
| Malformed values | Values the DBF library cannot parse are shown in red as raw text and left untouched unless you type a new value |
| Import | CSV (encoding + delimiter detection, editable field mapping) and Excel → new DBF, opened in a new tab |
| Export | CSV, Excel — exports what you see, including unsaved changes |
| Backup | **File › Back Up Now** (Ctrl+B), **File › Restore from Backup…**; automatic backup before every save, structure change, restore and Save As overwrite |
| Check | **Database › Validate DBF** — structure + every value |

## How saving works

Edits are **pending** until you save — the tab shows `*`, the status bar shows
the number of unsaved changes, and nothing is written to the file yet.

* **Save** (Ctrl+S) saves the active file; **Save All** (Ctrl+Shift+S) saves every
  modified file and reports each one separately — it is never reported as successful
  if any file failed.
* A save first backs up the file, then applies your changes to a **copy** in a
  private folder, checks every record of the copy against what you see, and only
  then swaps the copy in. If anything fails, the file on disk is unchanged and your
  changes stay pending.
* Closing a tab, Close All, or exiting with unsaved changes asks **Save / Discard /
  Cancel** (with a list of the affected files). If a save fails, that file stays open
  with its changes.
* **Changed by another program:** the editor detects this by file size, timestamp,
  file id and content hash. A clean tab offers to reload. Saving over an external
  change is refused unless you choose **Save As…** (keeps both) or **Overwrite with My
  Version** (the other version is backed up first).
* Unsaved changes are lost if the program or the computer crashes — save regularly.
  There are no multi-file transactions: Save All saves files one by one.

## Backups and recovery

Backups are stored per table in `%USERPROFILE%\.patronhubdevs\backups\<NAME>-<id>\<timestamp>\`
(the `.dbf`, its memo file and a `manifest.json` with SHA-256 hashes). The 20
newest sets per table are kept. Restore verifies the hashes, backs up the
current version first, then swaps the files in.

If the editor is interrupted during a structure change or restore (crash, power
loss), a hidden folder named `.phd-dbf-work-…` may remain next to the table. The
table itself is always a complete set; the previous version, if needed, is in
that folder's `previous` subfolder. The editor tells you when it finds one.

## Supported formats and limits

* Tested: dBASE III / III+ (with `.DBT` memo) and Visual FoxPro (with `.FPT` memo),
  field types C, N, D, L, M (both) and I, T, Y (VFP).
* Other formats the `dbf` library reads (FoxPro 2.x, Clipper) may open but are **not tested**.
  dBASE 7 is not supported.
* Code page: taken from the file header and never changed; new files are cp1252.
* Numbers are read as floating point; values with more than ~15 significant
  digits may lose precision.
* Index files (`.CDX`, `.IDX`, `.NDX`, `.MDX`) are **not** updated — rebuild
  indexes in the original application after editing an indexed table.
* No record locking: do not edit a table while another program is writing to it.
  (If Windows reports the file as in use, the editor opens it read-only.)
* All records of every open file are loaded into memory; very large tables
  (hundreds of thousands of records) are slow to open, and opening is not cancellable.
* Opening a file from Windows Explorer while the editor is running starts a second
  window (no single-instance hand-off).

## Running from source

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python main.py            # or: main.py path\to\file.dbf
```

Tests: `.venv\Scripts\python -m pip install -r requirements-dev.txt` then
`.venv\Scripts\python -m pytest -v`.

Release build: see [BUILD.md](BUILD.md). Security notes: [SECURITY.md](SECURITY.md).

## Command line

| | |
|---|---|
| `PatronHubDevs-DBF-Editor.exe a.dbf b.dbf …` | open one or more files |
| `PatronHubDevs-DBF-Editor.exe --version` | print the version |
| `PatronHubDevs-DBF-Editor.exe --self-test [report.txt]` | run the built-in release check on temporary files (never touches your files); exit code 0 = pass |

## Icons

Toolbar, menu and application icons are original SVG artwork in `assets/icons/`.
`app.ico` (16–256 px) is the Windows icon. Regenerate with `python tools/make_icons.py`.

## License

No license file has been provided for this project. Until one is added, all
rights are reserved by PatronHubDevs IT Services.
