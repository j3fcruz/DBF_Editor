# Building the Windows release (Nuitka)

The official release is a **Nuitka standalone folder** build. A onefile exe can
be produced as well, but it is only kept if its own self-test passes.

## Requirements

| What | Notes |
|---|---|
| Windows 10/11 x64 | the build must run on Windows to produce a Windows exe (Nuitka does not cross-compile) |
| Python 3.12 in `.venv` | `py -3.12 -m venv .venv` in the project folder |
| C compiler | **Visual Studio Build Tools** with *Desktop development with C++* (detected via `vswhere`), **or** let Nuitka download MinGW64 with `-Compiler mingw64 -AllowDownloads`. The script never downloads anything unless `-AllowDownloads` is given |
| Packages | installed by the script from `requirements-build.txt` + `requirements-dev.txt` (exact pins) |

## Build

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_nuitka.ps1
# options: -Onefile  -AllowDownloads  -Compiler msvc|mingw64|clang  -SkipTests
```

The script:

1. checks that `.venv\Scripts\python.exe` is a virtual environment and Python ≥ 3.10;
2. installs the pinned requirements and prints the PySide6 / dbf / openpyxl / Nuitka versions;
3. finds the compiler (or stops and explains what to install);
4. runs `pytest` and stops on any failure;
5. deletes only `build\nuitka`, `build\nuitka-onefile` and `dist\PatronHubDevs-DBF-Editor`
   (paths are checked to be inside the project and not a source folder);
6. compiles with explicit options (below), logging to `build\nuitka\build.log`;
7. copies the result to a temporary folder **outside the project**, clears
   `PYTHONPATH`/`PYTHONHOME`, sets a minimal `PATH`, and runs
   `PatronHubDevs-DBF-Editor.exe --self-test` there — the build fails if the
   self-test fails or the exe does not start;
8. writes `release\BUILD-INFO.txt`, `release\SHA256SUMS.txt`, `release\SELFTEST.txt`,
   a zip and its `.sha256`, then re-verifies every hash;
9. reports the Authenticode status truthfully (the exe is **not signed** unless
   you sign it with your own certificate).

### Nuitka options used

```
--mode=standalone --enable-plugin=pyside6 --include-data-dir=assets=assets
--nofollow-import-to=tests,pytest,_pytest,pytestqt,tools,PIL
--windows-console-mode=disable --windows-icon-from-ico=assets\icons\app.ico
--company-name="PatronHubDevs IT Services" --product-name="PatronHubDevs DBF Editor"
--file-version=1.0.0.0 --product-version=1.0.0.0 --file-description="DBF Database Editor"
--copyright="Copyright (c) PatronHubDevs" --output-filename=PatronHubDevs-DBF-Editor.exe
--deployment --msvc=latest (or --mingw64)
```

* Qt plugins: the PySide6 plugin's default ("sensible") set — platforms,
  styles, imageformats, iconengines (SVG icons) etc. The self-test checks that the
  platform plugin loads and that SVG icons render.
* `PIL` (Pillow) is excluded: it is only used by `tools/make_icons.py`; openpyxl
  imports it optionally for embedded images, which this app does not use. The
  self-test exercises Excel import/export without it.
* The version comes from `app/version.py`; Windows file versions need four parts, so `1.0.0` → `1.0.0.0`.

## Output

```
dist\
├── PatronHubDevs-DBF-Editor\
│   ├── PatronHubDevs-DBF-Editor.exe
│   ├── (Python, Qt and PySide6 runtime files managed by Nuitka)
│   ├── assets\icons\...
│   ├── README.txt
│   └── release\
│       ├── BUILD-INFO.txt
│       ├── SELFTEST.txt
│       └── SHA256SUMS.txt
├── PatronHubDevs-DBF-Editor-1.0.0-win-amd64.zip
└── PatronHubDevs-DBF-Editor-1.0.0-win-amd64.zip.sha256
```

## Clean-machine check (recommended before distributing)

The script's self-test runs outside the project, but on the build machine. To
check on a machine without Python/Visual C++ installed, copy the zip to a clean
Windows VM or Windows Sandbox, extract it, and run:

```powershell
.\PatronHubDevs-DBF-Editor.exe --self-test "$env:TEMP\selftest.txt"; $LASTEXITCODE
Get-Content "$env:TEMP\selftest.txt"
```

Then open a **copy** of a real DBF, edit a value, close, reopen and confirm.

## Linux build (configuration check only)

`packaging/build_nuitka.sh` builds the same configuration on Linux (needs gcc and
`patchelf`, installed into the venv with pip). It is used to validate the Nuitka
setup and the self-test on non-Windows machines; it does not produce the Windows release.
