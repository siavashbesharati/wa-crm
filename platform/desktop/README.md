# Desktop packaging (Windows)

Three files, one purpose: turn this checkout into a folder a customer can run without
installing Python, Node, or a database.

| file | runs on | does |
| --- | --- | --- |
| `build.ps1` | Windows | venv → deps → UI export → PyInstaller → zip |
| `bidar.spec` | Windows (via PyInstaller) | freezes the API, bundles `platform/web/out` as `web/` |
| `bidar_desktop.py` | any | the entry point that gets frozen: sets `EDITION=desktop`, serves, opens a browser |

## Build

```powershell
git clone <repo> ; cd bidar
.\platform\desktop\build.ps1
```

Needs Python 3.11+ (64-bit), Node 20+, and the repo checked out. Output:

```
dist\desktop\bidar-desktop-<version>-win-x64-<stamp>.zip   + SHA-256 printed
```

Useful switches: `-SkipWeb` (reuse `platform\web\out`), `-RecreateVenv` (after a
`requirements.txt` change), `-Clean`.

PyInstaller builds for the platform it runs on, so this cannot produce a Windows exe from
Linux or macOS. On the VPS, the same code path is verified un-frozen:

```bash
python platform/desktop/bidar_desktop.py api     # http://127.0.0.1:8765
```

## What lands on the customer machine

- `bidar\bidar.exe` + `bidar\_internal\` (Python runtime, the API, the UI export).
- Data goes to `%LOCALAPPDATA%\Bidar\` — SQLite DB, per-install JWT secret, connector keys,
  WA credentials (encrypted). Never next to the exe: Program Files is read-only.
- First run creates one business and one owner through `POST /api/auth/local/session`;
  there is no login screen and no password.
- Port 8765 on 127.0.0.1. Override with `BIDAR_PORT`. Starting a second copy opens the
  browser on the running one instead of failing.

## Not in this build

| missing | why | where it is tracked |
| --- | --- | --- |
| WhatsApp / Bale / Divar connectors | WA is a Node + Baileys process, so it needs a bundled `node.exe`; Bale/Divar need their own frozen entry points | server-brain `architecture/desktop-distribution.md` §5, §6 |
| licence keys / activation | not implemented | §7 |
| `/llm` router call for AI | AI stays server-side; the exe has no inference without it | §8 |
| code signing | needs a certificate | §D2 |
| installer, updater, tray/Tauri shell | the zip is enough to test with a real customer | §6 |
| Vazirmatn self-hosted | the export drops the jsdelivr `<link>`; Windows falls back to Tahoma | — |

The `/super` admin panel and the marketing pages are still exported. They are unreachable
without an SMS code (the desktop build has no `SMS_IR_API_KEY`, and `/api/auth/otp/request`
returns 404), but they add weight and confuse the product; pruning them by route list belongs
with the blog exclusion already in `platform/web/scripts/desktop-build.mjs`.
