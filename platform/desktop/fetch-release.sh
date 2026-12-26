#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEST="$ROOT/releases"
[ -d "$DEST" ] || { printf 'Missing releases directory: %s\n' "$DEST" >&2; exit 1; }
shopt -s nullglob
count=0
for file in "$DEST"/bidar-app.[vD]*.exe "$DEST"/bidar-setup-*-win-x64-*.exe \
    "$DEST"/bidar-desktop-*-win-x64-*.exe "$DEST"/bidar-desktop-*-win-x64-*.zip; do
    [ -f "$file" ] || continue
    [ -f "$file.sha256" ] || { printf 'Missing checksum: %s\n' "$file" >&2; exit 1; }
    expected="$(cut -d ' ' -f 1 "$file.sha256" | tr 'A-F' 'a-f' | tr -d '\r\n')"
    actual="$(sha256sum "$file" | cut -d ' ' -f 1)"
    [ "$expected" = "$actual" ] || { printf 'Checksum mismatch: %s\n' "$file" >&2; exit 1; }
    printf 'Verified: %s\n' "$(basename "$file")"
    count=$((count + 1))
done
[ "$count" -gt 0 ] || { printf 'No desktop build published\n' >&2; exit 1; }
printf 'Verified %s builds. API reads this directory through a read-only mount.\n' "$count"
