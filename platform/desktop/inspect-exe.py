#!/usr/bin/env python3
"""Print the version a packaged Bidar exe actually carries in its UI.

The footer label and the updater comparison are inlined into the JavaScript inside the
PyInstaller archive when build.ps1 runs, so the file name is only a claim: an exe built
without NEXT_PUBLIC_APP_VERSION, or from another checkout, keeps the number it was baked
with and no server-side step could notice. This checks the claim before the exe is installed.

Stdlib only: `ingest-release.sh post` runs it on the VPS.

    python3 platform/desktop/inspect-exe.py bidar-app.D342.exe [D342]
"""

from __future__ import annotations

import re
import struct
import sys
import zlib
from pathlib import Path

MAGIC = b"MEI\x0c\x0b\n\x0b\x0e"
COOKIE = "!8sIIII64s"
ENTRY = "!IIIIBc"
WEB_ENTRY = re.compile(r"^web[\\/]")
VERSION_LITERAL = re.compile(rb'"([vD][0-9][0-9.]*)"')


def web_payload(path: Path) -> list[bytes]:
    blob = path.read_bytes()
    cookie_at = blob.rfind(MAGIC)
    if cookie_at < 0:
        raise ValueError("no PyInstaller archive in this file")
    _, archive_len, toc_offset, toc_len, _, _ = struct.unpack_from(COOKIE, blob, cookie_at)
    start = cookie_at + struct.calcsize(COOKIE) - archive_len
    if start < 0 or toc_len <= 0:
        raise ValueError("PyInstaller cookie is corrupt")
    toc = blob[start + toc_offset : start + toc_offset + toc_len]
    header = struct.calcsize(ENTRY)
    payloads: list[bytes] = []
    pos = 0
    while pos + header <= len(toc):
        _, entry_off, data_len, _, flag, code = struct.unpack_from(ENTRY, toc, pos)
        entry_len = struct.unpack_from("!I", toc, pos)[0]
        name = toc[pos + header : pos + entry_len].rstrip(b"\0").decode("utf-8", "replace")
        pos += entry_len
        if entry_len <= 0 or pos > len(toc):
            break
        if code == b"o" or not WEB_ENTRY.match(name):
            continue
        raw = blob[start + entry_off : start + entry_off + data_len]
        try:
            payloads.append(zlib.decompress(raw) if flag else raw)
        except zlib.error:
            raise ValueError(f"cannot unpack archive member {name}") from None
    return payloads


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: inspect-exe.py <bidar-app.D*.exe> [expected-version]", file=sys.stderr)
        return 2
    path = Path(argv[1])
    expected = (argv[2] if len(argv) > 2 else "").strip()
    if not expected:
        named = re.search(r"[vD]\d+(?:\.\d+)*", path.name)
        # build.ps1 strips a leading 'v' before handing the version to the export
        # (TrimStart('v')), so bidar-app.v1.exe carries "1" but bidar-app.D342.exe carries "D342".
        if named:
            expected = named.group(0) if named.group(0)[0] == "D" else named.group(0).lstrip("v")
    try:
        payloads = web_payload(path)
    except (ValueError, OSError) as exc:
        print(f"{path.name}: unreadable - {exc}", file=sys.stderr)
        return 1
    if not payloads:
        print(f"{path.name}: the archive carries no UI at all (web/ is missing)", file=sys.stderr)
        return 1
    baked = {m.decode() for chunk in payloads for m in VERSION_LITERAL.findall(chunk)}
    if not baked:
        print(
            f"{path.name}: the bundled UI has no version literal - it was exported without "
            "NEXT_PUBLIC_APP_VERSION and will show 'dev'",
            file=sys.stderr,
        )
        return 1
    if expected and expected not in baked:
        print(
            f"{path.name}: bundled UI says {'/'.join(sorted(baked))}, not {expected} - "
            "the export was built from another checkout",
            file=sys.stderr,
        )
        return 1
    print(f"{path.name}: bundled UI version {'/'.join(sorted(baked))} ({len(payloads)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
