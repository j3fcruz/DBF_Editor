# Multi-document workspace update — 2026-12-08

**Status: CONDITIONALLY READY** — all gates executable off Windows pass, including the
acceptance scenario in the *compiled* program; the Windows build/runtime test remains
BLOCKED here (Linux audit environment) and is performed by `packaging\build_nuitka.ps1`.

## A. Implementation summary

| | Modules |
|---|---|
| New | `app/document_session.py` (DBFDocumentSession: engine, models, pending operations, base snapshot, fingerprint, save pipeline), `app/document_view.py` (per-tab view: info bar, filter, table, navigation), `app/workspace_search.py`, `tests/test_workspace.py` (40 tests) |
| Rewritten | `app/main_window.py` (tabbed workspace, docks, close/save management, external-change handling) |
| Modified | `app/table_model.py` (edits routed to the owning session; working-copy mutations), `app/table_view.py` (sort state read from the proxy), `app/dialogs/record_editor.py` (works on a session), `app/application.py` (multi-file command line, session-end prompt), `app/selftest.py` (three-document acceptance scenario + restart check), `core/dbf_engine.py` (`blank_record`, VFP blank numerics), `tools/make_icons.py` (save_all, tab_close, more icons), tests updated for buffered saving |

**Architectural change:** editing is buffered per document. Edits are validated on entry and kept as an ordered operation list; Save replays them on a private snapshot of the file as loaded, verifies every record of the result against the on-screen state, then swaps the file set in (backup first). All-or-nothing per file; the original is byte-identical on any failure.

## B. Feature status

| Feature | Status |
|---|---|
| Multi-file opening (multi-select, drag & drop, command line, partial failures) | VERIFIED |
| Duplicate detection (relative path, `..`, symlink, hard link; case-insensitive on Windows via `normcase`) | VERIFIED (Linux) · Windows case-insensitivity IMPLEMENTED — NOT VERIFIED |
| Tabbed workspace (titles, `*`, tooltips, context menu, close others/right/all, reopen closed, empty state, documents panel) | VERIFIED |
| Independent sessions (engine, models, proxy, code page, schema, selection, filter, sort, dirty, read-only, error state) | VERIFIED |
| Independent editing / add / delete / duplicate / search / sort / save / Save As / export per document | VERIFIED |
| Save, Save All (only modified files; per-file report; never "all saved" on failure) | VERIFIED |
| Close management (tab ✕, context menu, Close All, exit: Save / Discard / Cancel, failed save keeps document open) | VERIFIED |
| Windows session end (prompt when interaction allowed, can cancel; nothing silent otherwise) | VERIFIED with a stand-in session manager · real Windows log-off NOT VERIFIED |
| Workspace search (active / all, unsaved edits included, navigation through sort + filter + deleted) | VERIFIED |
| External-change detection (size, mtime_ns, file id, SHA-256 — detected even with restored timestamp), reload / Save As / explicit overwrite with backup | VERIFIED |
| Resource management (handles released, sessions/views garbage-collected, snapshots removed incl. window destroyed without close) | VERIFIED (Linux `/proc` handle check) |
| Background loading threads | NOT IMPLEMENTED — opening is synchronous with a wait cursor (evaluated: all records are needed for display/search; threading would add risk without a cancellable data source) |
| Single-instance hand-off from Explorer | NOT IMPLEMENTED (a second Explorer open starts a second window) |

## C. Test results

`.venv/bin/python -m pytest -v -p no:cacheprovider -W error::DeprecationWarning`
→ **169 passed, 0 failed, 1 skipped, 0 errors** (7.0 s). Skipped: real read-only
attribute test (audit runs as root). Output: `release-evidence/pytest-final.txt`.
Bugs found and fixed by the new tests: migration bound to a stale engine after an
implicit save; sort state not following code-driven sorting; Save As after an external
change could not save "my version" (→ base snapshot); closed documents kept alive by a
pending timer and a model↔session cycle; snapshots leaked when a window was destroyed
without closing; View › Show Deleted not synced after search navigation.

## D. Data integrity evidence

* `test_cross_document_edit_save_reopen`: edit A and B, save A → B byte-identical; save B → A byte-identical; reopen in a new window → both changes present, unrelated records unchanged.
* `test_save_all_with_one_failure_reports_and_keeps_changes`: B's replace fails → A and C saved, B byte-identical, B keeps its changes and `*`, retry succeeds.
* `test_failure_mid_replay_leaves_file_untouched`, `test_external_change_*`, `test_exit_save_all_failure_keeps_window_and_document`.
* Acceptance scenario (§16) — `test_acceptance_three_documents_save_all_relaunch` **and** the compiled program: three files (dBASE III + memo / Visual FoxPro / dBASE III cp850), edit each, add, delete, cross-document search + navigation, repeated tab switching, Save All, close all, relaunch (separate process), verify every change and every unrelated record.

## E. Nuitka build (Linux, executed)

Nuitka 4.4.1, Python 3.12.3, gcc 13.3.0, standalone, 138 MB, 118 files; build script
unchanged except new icons are picked up automatically. Compiled program run outside the
project with `env -i`: **self-test 62/62** (incl. three-document scenario, drag & drop,
Qt file dialog construction, SVG icons) and **second-launch check 14/14** (three documents
reopened, all saved changes verified). Normal GUI launch with three files on the command
line: three sessions opened, no errors. Per-file and archive SHA-256 verified.
Windows build: BLOCKED here (script parse-checked only).

## F. Remaining issues

| Severity | Issue |
|---|---|
| High (gate) | Windows compile, runtime and clean-machine tests not run (BLOCKED here) |
| Medium | Unsaved changes are lost on a crash or power loss (no autosave/recovery journal) |
| Medium | No record locking; another program writing the same table at the same time is detected only as an external change |
| Low | Opening is synchronous and not cancellable; all records of every open file are held in memory |
| Low | Native Windows file dialogs cannot be automated: dialog flows are tested with patched dialogs and a Qt widget dialog |
| Low | A crash can leave `%TEMP%\phd-dbf-base-*` snapshot folders (copies of tables) |
| Low | Version still 1.0.0 although behaviour changed (buffered saving) — choose a new version number before release |

---

# PatronHubDevs DBF Editor 1.0.0 — Security, Integrity & Build Audit

Date: 2026-12-08. Evidence files are in `release-evidence/`.

## A. Executive summary — **CONDITIONALLY READY**

The application code passes every gate that can be executed off Windows:
security fixes, real-file integrity tests, GUI tests, and a **Nuitka-compiled
standalone build that was run outside the project with a clean environment**
(self-test 37/37, restart persistence 12/12).

**Not release-ready yet** because the gates that need Windows could not run in
the audit environment (Linux): the Windows Nuitka compile, the Windows runtime
test and a clean-machine test are **BLOCKED** here. Running
`packaging\build_nuitka.ps1` on a Windows machine with a C compiler performs
exactly those gates and fails loudly if any does not pass.

## Environment and baseline

| | Value |
|---|---|
| Audit OS | Linux x86_64 (Ubuntu 24.04 userland), **not Windows** |
| Python | 3.12.3 in project `.venv` (`/…/upload_src/.venv/bin/python`, verified via `sys.prefix`) — your machine: 3.12.10 |
| Packages | PySide6 6.12.1, dbf 0.99.11, openpyxl 3.1.5, defusedxml 0.7.1, pytest 9.2.0, pytest-qt 4.5.0, Nuitka 4.4.1 |
| Baseline (before this audit) | 96 passed on system Python 3.13; **collection failed** in a clean 3.12 venv with only declared deps (hidden `chardet` dependency) |

## B. Security audit

Full table with remediation: **SECURITY.md**. Summary:

| Severity | Findings | Fixed |
|---|---|---|
| Critical | 0 | — |
| High | 3 — broken/buffered record writes (fixed earlier in this release cycle, re-verified); crash + half-reset model on malformed values; no structural validation (truncated file / missing memo / corrupt header) | 3 |
| Medium | 6 — backups shared between same-named tables; rotation split backup sets; restore overwrote in place; fixed temp names deleting user files; Excel formula injection; read-only/locked files unopenable | 6 |
| Low | 5 — record data in logs; hidden `chardet` dependency; unverified Save As + stale memo; unhandled exceptions invisible in GUI build; unvalidated settings JSON | 5 |

No `eval`/`exec`/`pickle`/`subprocess`/shell use; no network imports (source
search). `pip-audit`: **no known vulnerabilities** in runtime, dev and build pins.

**Remaining risks:** no record locking (Medium); index files not updated
(Medium); CSV export values starting with `= + - @` exported unchanged (Low);
float precision >15 digits (Low); reliance on dbf 0.99.11 internals, pinned
(Low); exe not code-signed (Info); Nuitka is AGPL-3.0+ — confirm terms for
compiled output (Info).

## C. DBF data integrity

| Operation | Status | Evidence |
|---|---|---|
| Read (incl. malformed values preserved byte-for-byte) | VERIFIED | test_dbf_engine, test_malformed_and_view |
| Edit (C/N/D/L/M, VFP I/T) — validate → `with record:` → flush+fsync → re-read via 2nd handle | VERIFIED | test_record_editing (incl. on-disk-before-close), regression test for the original `DbfError` |
| Add / Duplicate / Delete / Undelete | VERIFIED | test_dbf_engine, test_gui, self-test |
| Save (header flush) | VERIFIED | test_gui |
| Save As (staged copy, verified, existing target backed up, memo copied) | VERIFIED | test_hardening |
| Memo (.DBT dBASE III, .FPT VFP) | VERIFIED | edit/duplicate/migrate/restore keep memo; case of file names preserved |
| Backup (per-table sets, SHA-256 manifest, rotation by set) | VERIFIED | test_hardening |
| Restore (verify → back up current → stage → swap; failure leaves current file) | VERIFIED | incl. injected `os.replace` failure |
| Interrupted-operation detection | VERIFIED (detection + message) | test_gui_reports_leftover_work_folder |
| Encoding (header code page, never changed; unencodable text rejected) | VERIFIED | cp1252 `Ñ`/`é`, CJK rejected |
| Read-only / locked file | VERIFIED (simulated PermissionError) · real read-only attribute test SKIPPED (audit ran as root) | test_hardening |
| Close with unsaved changes | NOT APPLICABLE — edits are written when committed; an open cell editor is committed on close (VERIFIED) | test_closing_window_with_open_editor_commits_edit |
| Atomic replacement | Not claimed: file-set swap is 2–3 renames; old set kept until new set is in place | — |

## D. Testing results

Command: `.venv/bin/python -m pytest -v -p no:cacheprovider -W error::DeprecationWarning`

**128 passed, 0 failed, 1 skipped, 0 errors** (3.6 s). Skipped:
`test_real_read_only_attribute` — root ignores file permissions; it runs on Windows.
Full output: `release-evidence/pytest-final.txt`.

## E. Nuitka build

| | Linux (executed) | Windows (`packaging\build_nuitka.ps1`) |
|---|---|---|
| Nuitka | 4.4.1 | 4.4.1 (pinned) |
| Python | 3.12.3 | your `.venv` (3.12.10) |
| Compiler | gcc 13.3.0 | MSVC via vswhere, or MinGW64 with `-AllowDownloads` |
| Mode | standalone | standalone (+ optional onefile, kept only if its self-test passes) |
| Command | `packaging/build_nuitka.sh` (options in BUILD.md) | `powershell -ExecutionPolicy Bypass -File packaging\build_nuitka.ps1` |
| Status | **SUCCESS** (≈3.5 min, 2 cores) | **BLOCKED** here — script parse-checked with PowerShell 7.4.6 (0 errors); not executed; PSScriptAnalyzer unavailable |
| Output | `dist/linux/PatronHubDevs-DBF-Editor/PatronHubDevs-DBF-Editor`, 137 MB, 115 files | `dist\PatronHubDevs-DBF-Editor\PatronHubDevs-DBF-Editor.exe` + zip |
| SHA-256 | exe `c0550728…de54b2`; tarball `575b1b18…e0e4ba`; 115 per-file hashes re-verified | generated and re-verified by the script |
| Runtime verification | copy outside project, `env -i` (no venv/source): self-test **37/37**, second launch persistence **12/12**, normal GUI launch opened a DBF copy without error; no references to the venv inside the bundle; Pillow excluded; SVG plugins present | script does the same with minimal PATH; **not executed** |

Build defects found **by the verification steps themselves** and fixed: venv
`patchelf` not on PATH; Nuitka names the folder `<name>.dist` (both scripts
expected `<name>`); `mkdir -p "$DIST/.."` created the destination so the build
was nested; Pillow was being bundled.

## F. Release package (actual files)

Source (this ZIP): `main.py`, `app/`, `core/`, `services/`, `assets/icons/`,
`tests/` (11 files), `tools/make_icons.py`, `packaging/build_nuitka.ps1`,
`packaging/build_nuitka.sh`, `requirements.txt`, `requirements-dev.txt`,
`requirements-build.txt`, `README.md`, `BUILD.md`, `SECURITY.md`, `CHANGELOG.md`,
`AUDIT-REPORT.md`, `.gitignore`, `release-evidence/`.

Linux evidence build (not shipped): `dist/linux/PatronHubDevs-DBF-Editor/`
(+ `release/BUILD-INFO.txt`, `SELFTEST.txt`, `SELFTEST-restart.txt`,
`SHA256SUMS.txt`), `…-1.0.0-linux-x86_64.tar.gz` + `.sha256`.

## G. Remaining issues

| Severity | Issue | Impact | Action |
|---|---|---|---|
| High (gate) | Windows compile + runtime test not run | No verified Windows exe yet | Run `packaging\build_nuitka.ps1` on Windows (needs VS Build Tools C++ or `-Compiler mingw64 -AllowDownloads`) |
| High (gate) | No clean-machine test | Missing-DLL issues on machines without VC++ runtime would not be seen | Extract the zip in Windows Sandbox / clean VM, run `--self-test`, then edit a copy of a real DBF |
| Medium | No record locking | Concurrent writes by another program can interleave | Close other programs that use the table |
| Medium | Index files not maintained | Stale indexes in the owning application | Reindex after editing |
| Low | Windows exe unsigned | SmartScreen warnings | Sign with your certificate |
| Low | No LICENSE file | Redistribution terms undefined | Decide terms (README states all rights reserved) |
| Low | Real read-only attribute test not executed here | Simulated path verified only | Runs automatically on Windows |
| Info | Nuitka AGPL-3.0+ | Licensing question for compiled output | Confirm with Nuitka's terms |

## H. Evidence classification

| Result | Classification |
|---|---|
| Security fixes 1–14 | VERIFIED (tests) |
| Dependency vulnerability scan | VERIFIED (pip-audit, 0 known) |
| DBF integrity (read/edit/add/delete/duplicate/save/save-as/memo/backup/restore/encoding) | VERIFIED |
| Original `DbfError` regression | VERIFIED |
| GUI stability (editing, validation messages, sort/filter mapping, open dialog, close-commit, backup/restore UI) | VERIFIED (offscreen Qt) |
| Read-only via real file attribute | IMPLEMENTED — NOT VERIFIED (skipped as root; simulated path VERIFIED) |
| Nuitka compilation | VERIFIED on Linux · BLOCKED on Windows |
| Standalone runtime outside source environment | VERIFIED on Linux · BLOCKED on Windows |
| Edit/save/restart/reopen on compiled program | VERIFIED on Linux · BLOCKED on Windows |
| Release metadata (Windows version resource, icon) | IMPLEMENTED — NOT VERIFIED |
| SHA-256 generation + verification | VERIFIED (Linux) · IMPLEMENTED — NOT VERIFIED (Windows script) |
| Code signing | NOT IMPLEMENTED (reported truthfully by the build) |
| Clean-machine test | BLOCKED |
| Background workers for long operations | NOT IMPLEMENTED (operations are synchronous; 20 000-record open+edit test passes; very large tables will be slow) |
| Documentation matches implementation | VERIFIED (reviewed against code; claims checked: network imports, licenses, pip-audit) |
