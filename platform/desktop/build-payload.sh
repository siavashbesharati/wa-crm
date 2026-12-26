#!/usr/bin/env bash
# Assemble the Windows desktop build on Linux — no Windows machine, no CI runner.
#
# PyInstaller cannot cross-compile, which is why platform/desktop/build.ps1 exists. But an exe
# is not the only shippable form: python.org publishes an *embeddable* CPython, nodejs.org a bare
# node.exe, and PyPI win_amd64 wheels for everything in requirements-win.txt. So the payload here
# is those two runtimes + the unpacked wheels + the API source + the UI export + the three channel
# connectors, with esbuild as the only tool that runs. No compiler, ever.
#
# Output: <out>/bidar-desktop-<version>-win-x64-<stamp>.zip (+ .sha256) — the exact name
# platform/api/app/routers/desktop.py lists and serves, so dropping it in the releases dir is
# enough to make it downloadable.
#
# Usage:  platform/desktop/build-payload.sh [--version 1.0.1] [--skip-web] [--refresh-deps]
#                                           [--out DIR] [--cache DIR] [--python BIN]

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
OUT="$ROOT/dist/desktop"
CACHE="$ROOT/.build/payload"
PYTHON_BIN="python3"
SKIP_WEB=0
REFRESH_DEPS=0
VERSION=""

# 3.12 because the wheels below are cp312 and the server image is 3.12.16. The embeddable zip is
# ~11 MB and ships _ssl, _sqlite3, _ctypes and the VC runtimes — i.e. TLS, the database and the
# cryptography backend python-jose needs, which is the whole reason this route works at all.
CPYTHON="3.12.10"
PYTAG="312"
RUNTIME_ZIP="python-$CPYTHON-embed-amd64.zip"
RUNTIME_URL="https://www.python.org/ftp/python/$CPYTHON/$RUNTIME_ZIP"

# Node 20 because that is the image the WhatsApp connector runs in on the server, and an LTS.
# Only node.exe is wanted: no npm, no installer, nothing added to the customer's PATH.
NODE="20.19.0"
NODE_EXE="node-v$NODE-win-x64.exe"
NODE_URL="https://nodejs.org/dist/v$NODE/win-x64/node.exe"

while [ $# -gt 0 ]; do
    case "$1" in
        --version) VERSION="${2:?}"; shift 2 ;;
        --out) OUT="${2:?}"; shift 2 ;;
        --cache) CACHE="${2:?}"; shift 2 ;;
        --python) PYTHON_BIN="${2:?}"; shift 2 ;;
        --skip-web) SKIP_WEB=1; shift ;;
        --refresh-deps) REFRESH_DEPS=1; shift ;;
        -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
        *) echo "unknown flag: $1" >&2; exit 2 ;;
    esac
done

say() { printf '%s\n' "$*"; }
die() { printf 'FAILED: %s\n' "$*" >&2; exit 1; }

command -v curl >/dev/null || die "curl is required"
"$PYTHON_BIN" -m pip --version >/dev/null 2>&1 || die "$PYTHON_BIN -m pip is required (or pass --python /path/to/python)"

WEB_OUT="$ROOT/platform/web/out"
STAMP="$(date +%Y%m%d-%H%M)"
# The commit count, so a payload and an exe built from the same commit carry the same number
# (deploy-server.sh does the same for the web images). install.ps1 keys its "already installed"
# check on the file name, so the build stamp inside it is what makes a rebuild install.
[ -n "$VERSION" ] || VERSION="$(git -C "$ROOT" rev-list --count HEAD 2>/dev/null || echo 0)"
ZIP_NAME="bidar-desktop-$VERSION-win-x64-$STAMP.zip"

say "== bidar windows payload =="
say "   version  : $VERSION ($STAMP)"
say "   runtime  : CPython $CPYTHON embeddable + node $NODE, win-amd64"
say "   out      : $OUT/$ZIP_NAME"

# ---------------------------------------------------------------- UI export
if [ "$SKIP_WEB" -eq 0 ]; then
    say "-- exporting the UI (desktop target)"
    command -v npm >/dev/null || die "npm is required for the UI export (or pass --skip-web)"
    (cd "$ROOT/platform/web" && npm run build:desktop)
fi
[ -f "$WEB_OUT/index.html" ] || die "no UI export at platform/web/out — run without --skip-web"

# ---------------------------------------------------------------- runtime
say "-- windows runtime"
mkdir -p "$CACHE"
RUNTIME_CACHED="$CACHE/$RUNTIME_ZIP"
if [ ! -s "$RUNTIME_CACHED" ]; then
    # Partial downloads must not be cached as if they were good: fetch, test, then move.
    curl -fL --retry 3 -o "$RUNTIME_CACHED.part" "$RUNTIME_URL"
    "$PYTHON_BIN" -c "import sys,zipfile; z=zipfile.ZipFile(sys.argv[1]); bad=z.testzip(); sys.exit('corrupt: '+bad) if bad else None" "$RUNTIME_CACHED.part"
    mv "$RUNTIME_CACHED.part" "$RUNTIME_CACHED"
fi
[ -s "$RUNTIME_CACHED" ] || die "runtime download failed"

NODE_CACHED="$CACHE/$NODE_EXE"
if [ ! -s "$NODE_CACHED" ]; then
    curl -fL --retry 3 -o "$NODE_CACHED.part" "$NODE_URL"
    # A short node.exe is the worst kind of truncation: Windows refuses to run it, and the wa
    # connector would then look like a packaging bug rather than a broken download.
    [ "$(wc -c <"$NODE_CACHED.part")" -gt 60000000 ] || die "node.exe came down short"
    mv "$NODE_CACHED.part" "$NODE_CACHED"
fi

# ---------------------------------------------------------------- wheels
# --only-binary=:all: is the whole point: if PyPI ever lacks a Windows wheel, this fails here
# instead of shipping a payload that crashes on the customer's machine.
SITE="$CACHE/site-packages-$PYTAG"
if [ "$REFRESH_DEPS" -eq 1 ] || [ ! -d "$SITE" ]; then
    say "-- windows wheels"
    rm -rf "$SITE"
    "$PYTHON_BIN" -m pip install --quiet --no-cache-dir --disable-pip-version-check \
        --only-binary=:all: --platform win_amd64 --implementation cp --python-version "$PYTAG" \
        --abi "cp$PYTAG" --abi abi3 --abi none \
        --target "$SITE" -r "$HERE/requirements-win.txt"
fi
[ -d "$SITE/fastapi" ] || die "dependency cache is incomplete: $SITE"
[ -d "$SITE/bale" ] || die "no bale package in $SITE — the Bale connector cannot run"

# ---------------------------------------------------------------- whatsapp bundle
# Baileys is a graph of ESM modules plus a wasm codec that cannot be flattened into a module.
# esbuild — which the connector's own dependency tree already carries through tsx — produces one
# .mjs file, and the wasm pair is copied beside it; the connector resolves the codec relative to
# the bundle, never to the working directory, so the supervisor can start it from anywhere.
WA_SRC="$ROOT/platform/wa-connector"
WA_BUILD="$CACHE/wa-build"
if [ "$REFRESH_DEPS" -eq 1 ] || [ ! -x "$WA_BUILD/node_modules/.bin/esbuild" ]; then
    say "-- connector node_modules (esbuild + baileys-core)"
    command -v npm >/dev/null || die "npm is required to bundle the WhatsApp connector"
    rm -rf "$WA_BUILD"
    mkdir -p "$WA_BUILD"
    cp "$WA_SRC/package.json" "$WA_BUILD/"
    # The lock file when there is one: the same tree the server image installs.
    [ -f "$WA_SRC/package-lock.json" ] && cp "$WA_SRC/package-lock.json" "$WA_BUILD/"
    (cd "$WA_BUILD" && npm install --no-audit --no-fund --silent)
fi
[ -x "$WA_BUILD/node_modules/.bin/esbuild" ] || die "esbuild is not reachable from wa-connector/package.json"
WASM_SRC="$WA_BUILD/node_modules/baileys-core/dist/wasm"
[ -d "$WASM_SRC" ] || die "baileys-core/dist/wasm missing under $WA_BUILD"
# The bundle is ESM, so require() does not exist — and pino still calls it.
ESB_BANNER="import { createRequire as __bidarRequire } from 'node:module'; const require = __bidarRequire(import.meta.url);"

# ---------------------------------------------------------------- stage
STAGE="$OUT/.stage-$STAMP"
PAYLOAD="$STAGE/bidar"
say "-- assembling $PAYLOAD"
rm -rf "$STAGE"
mkdir -p "$PAYLOAD/platform/api" "$PAYLOAD/platform/desktop" "$PAYLOAD/platform/web" \
    "$PAYLOAD/platform/wa-connector/dist/wasm" "$PAYLOAD/Lib"
"$PYTHON_BIN" -c "import sys,zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "$RUNTIME_CACHED" "$PAYLOAD"
mv "$SITE" "$PAYLOAD/Lib/site-packages"
# pip --target drops console-script shims in bin/; they are Unix shells and dead weight here.
rm -rf "$PAYLOAD/Lib/site-packages/bin" "$PAYLOAD/Lib/site-packages/include"

cp "$HERE/requirements-win.txt" "$PAYLOAD/platform/desktop/requirements-win.txt"
sed -e 's/$/\r/' "$HERE/payload/python312._pth" > "$PAYLOAD/python312._pth"
sed -e 's/$/\r/' "$HERE/payload/bidar.cmd" > "$PAYLOAD/bidar.cmd"
printf '%s\r\n' "$VERSION" > "$PAYLOAD/version.txt"
cp -r "$ROOT/platform/api/app" "$PAYLOAD/platform/api/app"
cp "$ROOT/platform/desktop/bidar_desktop.py" "$PAYLOAD/platform/desktop/bidar_desktop.py"
# bidar.cmd hands the work to the supervisor, which launches edge_sync.py as one of its children:
# leave either file out and the customer's first double-click dies before it opens a window.
cp "$ROOT/platform/desktop/supervisor.py" "$PAYLOAD/platform/desktop/supervisor.py"
cp "$ROOT/platform/desktop/edge_sync.py" "$PAYLOAD/platform/desktop/edge_sync.py"
cp -r "$ROOT/platform/bale-connector" "$PAYLOAD/platform/bale-connector"
cp -r "$ROOT/platform/divar-connector" "$PAYLOAD/platform/divar-connector"
say "-- bundling the WhatsApp connector"
"$WA_BUILD/node_modules/.bin/esbuild" "$WA_SRC/src/index.ts" \
    --bundle --platform=node --format=esm --target=node20 \
    --banner:js="$ESB_BANNER" \
    --outfile="$PAYLOAD/platform/wa-connector/dist/edge-connector.mjs"
cp "$WASM_SRC"/*.wasm "$PAYLOAD/platform/wa-connector/dist/wasm/"
cp "$NODE_CACHED" "$PAYLOAD/node.exe"
cp -r "$WEB_OUT" "$PAYLOAD/platform/web/out"
find "$PAYLOAD" -name '__pycache__' -type d -prune -exec rm -rf {} +

# ---------------------------------------------------------------- prove it is a windows tree
# A .so in here means a Linux wheel leaked in (wrong --platform, or a cached tree from another
# run); a missing .pyd means the compiled packages never landed. Either way the customer's first
# click would be an ImportError, so the build stops instead.
SO=$(find "$PAYLOAD/Lib/site-packages" -name '*.so' | wc -l | tr -d ' ')
PYD=$(find "$PAYLOAD/Lib/site-packages" -name '*.pyd' | wc -l | tr -d ' ')
[ "$SO" = "0" ] || die "$SO linux .so files in the payload"
[ "$PYD" -gt 0 ] || die "no windows .pyd files — the wheels never unpacked"
[ -f "$PAYLOAD/python.exe" ] || die "python.exe missing from the runtime"
[ -f "$PAYLOAD/sqlite3.dll" ] || die "sqlite3.dll missing — the desktop database cannot open"
[ -f "$PAYLOAD/platform/api/app/main.py" ] || die "API source missing"
[ -f "$PAYLOAD/platform/web/out/index.html" ] || die "UI export missing from the payload"
for need in \
    "platform/desktop/supervisor.py|the supervisor is what starts everything else" \
    "platform/desktop/edge_sync.py|the laptop cannot reach the server without it" \
    "platform/bale-connector/main.py|the Bale connector is not in the payload" \
    "platform/divar-connector/main.py|the Divar connector is not in the payload" \
    "platform/wa-connector/dist/edge-connector.mjs|the WhatsApp bundle never built" \
    "node.exe|no node runtime, so WhatsApp cannot pair on the laptop"; do
    [ -f "$PAYLOAD/${need%%|*}" ] || die "${need#*|} (${need%%|*} missing)"
done
WASM=$(find "$PAYLOAD/platform/wa-connector/dist/wasm" -name '*.wasm' | wc -l | tr -d ' ')
[ "$WASM" -ge 2 ] || die "the Baileys wasm codec did not come along ($WASM of 2 files)"

say "-- payload: $PYD windows extensions, 0 linux objects, $(du -sh "$PAYLOAD" | cut -f1) unpacked"

# ---------------------------------------------------------------- zip
mkdir -p "$OUT"
[ -s "$OUT/$ZIP_NAME" ] && die "$OUT/$ZIP_NAME already exists — refusing to overwrite"
say "-- zipping"
# Top-level folder must be "bidar" so extracting into %LOCALAPPDATA% cannot spray files.
(cd "$STAGE" && "$PYTHON_BIN" -m zipfile -c "$OUT/$ZIP_NAME" bidar)
rm -rf "$STAGE"

(cd "$OUT" && "$PYTHON_BIN" -c "
import hashlib,sys
h=hashlib.sha256()
with open(sys.argv[1],'rb') as f:
    for c in iter(lambda: f.read(1<<20), b''): h.update(c)
open(sys.argv[1]+'.sha256','w').write(h.hexdigest()+'  '+sys.argv[1]+'\n')
print(h.hexdigest())
" "$ZIP_NAME")

say ""
say "done: $OUT/$ZIP_NAME  ($(du -h "$OUT/$ZIP_NAME" | cut -f1))"
say "      sha256: $(cat "$OUT/$ZIP_NAME.sha256" | cut -d' ' -f1)"
say ""
say "publish (api container must see the file):"
say "  cp '$OUT/$ZIP_NAME' '$OUT/$ZIP_NAME.sha256' /var/lib/bidar/releases/"
