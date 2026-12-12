#!/usr/bin/env bash
# Linux standalone build - validates the Nuitka configuration and runs the
# release self-test of the compiled program outside the project with a clean
# environment. The Windows release is built with packaging/build_nuitka.ps1.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PY="${PY:-$ROOT/.venv/bin/python}"
[ -x "$PY" ] || { echo "ERROR: venv python not found at $PY"; exit 1; }
export PATH="$(dirname "$PY"):$PATH"          # patchelf (pip package) lives in the venv
command -v patchelf >/dev/null || { echo "ERROR: patchelf not found (pip install patchelf)"; exit 1; }
command -v gcc >/dev/null || { echo "ERROR: no C compiler (gcc) found"; exit 1; }
trap 'echo "BUILD FAILED (line $LINENO)"' ERR

NAME=PatronHubDevs-DBF-Editor
VERSION=$("$PY" -c "import sys; sys.path.insert(0,'.'); from app.version import VERSION; print(VERSION)")
OUT="$ROOT/build/nuitka-linux"
DIST="$ROOT/dist/linux/$NAME"
case "$OUT" in "$ROOT"/build/*) ;; *) echo "refusing to clean $OUT"; exit 1;; esac
case "$DIST" in "$ROOT"/dist/*) ;; *) echo "refusing to clean $DIST"; exit 1;; esac
rm -rf "$OUT" "$DIST"; mkdir -p "$OUT" "$(dirname "$DIST")"

"$PY" -m nuitka main.py \
  --mode=standalone \
  --enable-plugin=pyside6 \
  --include-data-dir=assets=assets \
  --nofollow-import-to=tests,pytest,_pytest,pytestqt,tools,PIL \
  --output-dir="$OUT" \
  --output-filename="$NAME" \
  --output-folder-name="$NAME" \
  --deployment \
  --jobs="$(nproc)" \
  --report="$OUT/nuitka-report.xml" \
  2>&1 | tee "$OUT/build.log"
BUILT="$OUT/$NAME.dist"                        # Nuitka names the folder <output-folder-name>.dist
[ -x "$BUILT/$NAME" ] || { echo "BUILD FAILED: executable missing"; exit 1; }
mv "$BUILT" "$DIST"
mkdir -p "$DIST/release"
cp README.md "$DIST/README.txt"

# Self-test from a copy outside the project, clean environment (no venv, no source tree)
CHECK="$(mktemp -d /tmp/phd-dbf-release-check-XXXXXX)"
cp -a "$DIST" "$CHECK/app"
set +e
RUN=(env -i HOME="$CHECK" PATH=/usr/bin:/bin QT_QPA_PLATFORM="${QT_QPA_PLATFORM:-offscreen}" "$CHECK/app/$NAME")
"${RUN[@]}" --self-test "$DIST/release/SELFTEST.txt" --keep "$CHECK/data" > "$OUT/selftest-stdout.txt" 2>&1
CODE=$?
# second, separate launch: reopen the table written by the first run
"${RUN[@]}" --verify-persisted "$CHECK/data" "$DIST/release/SELFTEST-restart.txt" >> "$OUT/selftest-stdout.txt" 2>&1
CODE2=$?
set -e
rm -rf "$CHECK"
[ -f "$DIST/release/SELFTEST.txt" ] || { echo "BUILD FAILED: compiled program wrote no self-test report"; exit 1; }
head -6 "$DIST/release/SELFTEST.txt"; sed -n 5p "$DIST/release/SELFTEST-restart.txt"
[ "$CODE" -eq 0 ] || { echo "BUILD FAILED: compiled self-test exit $CODE"; exit 1; }
[ "$CODE2" -eq 0 ] || { echo "BUILD FAILED: persistence check after restart exit $CODE2"; exit 1; }

PYV=$("$PY" -c "import platform; print(platform.python_version())")
NV=$("$PY" -c "import nuitka.Version as v; print(v.getNuitkaVersion())")
PSV=$("$PY" -c "import PySide6; print(PySide6.__version__)")
DBV=$("$PY" -c "import dbf; print('.'.join(map(str, dbf.version)))")
cat > "$DIST/release/BUILD-INFO.txt" <<INFO
Product:          PatronHubDevs DBF Editor
Version:          $VERSION
Publisher:        PatronHubDevs IT Services
Build date:       $(date '+%Y-%m-%d %H:%M:%S %z')
Build host OS:    $(uname -srm)
Python:           $PYV
Nuitka:           $NV
C compiler:       $(gcc --version | head -1)
PySide6:          $PSV
dbf:              $DBV
Target:           Linux $(uname -m)  (configuration check; NOT the Windows release)
Build mode:       standalone (folder)
Compiled self-test (outside project, env -i): $(grep '^result:' "$DIST/release/SELFTEST.txt")
Restart persistence check (2nd launch):       $(grep '^result:' "$DIST/release/SELFTEST-restart.txt")
Code signature:   not applicable (Linux ELF, unsigned)
Distribution size: $(du -sh "$DIST" | cut -f1)
Build status:     SUCCESS
INFO
( cd "$DIST" && find . -type f ! -path ./release/SHA256SUMS.txt -print0 | sort -z \
    | xargs -0 sha256sum | sed 's#  \./#  #' > release/SHA256SUMS.txt )
( cd "$DIST" && sha256sum --quiet -c release/SHA256SUMS.txt ) || { echo "BUILD FAILED: hash verification"; exit 1; }
( cd "$ROOT/dist/linux" && tar czf "$NAME-$VERSION-linux-$(uname -m).tar.gz" "$NAME" \
    && sha256sum "$NAME-$VERSION-linux-$(uname -m).tar.gz" > "$NAME-$VERSION-linux-$(uname -m).tar.gz.sha256" \
    && sha256sum -c --quiet "$NAME-$VERSION-linux-$(uname -m).tar.gz.sha256" )
echo "BUILD SUCCEEDED: $DIST/$NAME (version $VERSION)"
