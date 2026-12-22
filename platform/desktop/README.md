# Desktop packaging (Windows)

Turn this checkout into something a customer runs without installing Python, Node, or a database.

| file | runs on | does |
| --- | --- | --- |
| `build-payload.sh` | this Linux server | embeddable CPython + win_amd64 wheels + API source + UI export → zip |
| `requirements-win.txt` | (read by the script) | the desktop dependency set — only packages with Windows wheels |
| `payload/python312._pth` | inside the zip | sys.path of the shipped runtime; ignores the customer's own Python |
| `payload/bidar.cmd` | inside the zip | the launcher the customer double-clicks |
| `build.ps1` | Windows | the same product as a frozen, windowed `bidar-app.v1.exe` (or `-Version v2`, ...) via PyInstaller |
| `bidar.spec` | Windows (via PyInstaller) | freeze recipe; bundles `platform/web/out` as `web/`, uses `bidar.ico` |
| `bidar_desktop.py` | either | the entry point: sets `EDITION=desktop`, serves, opens a browser |
| `publish.ps1` | Windows | manual fallback: pull → build exe → `scp` exe directly to the server → rebuild containers |
| `fetch-release.sh` | this Linux server | verifies every release binary and its checksum in `platform/desktop/releases` |

## Recommended route: build on the server

```bash
platform/desktop/build-payload.sh            # ~2.5 min, no Windows machine involved
```

Flags: `--skip-web` (reuse `platform/web/out`), `--refresh-deps`, `--version`, `--out`, `--cache`,
`--python`. Output:

```
dist/desktop/bidar-desktop-<version>-win-x64-<stamp>.zip   + .zip.sha256
```

That name is exactly what `app/routers/desktop.py` lists and serves, so copying the zip and its
sidecar into `BIDAR_RELEASES_DIR` (default `/var/lib/bidar/releases`) publishes it.

Why this works from Linux: PyInstaller cannot cross-compile, but nothing here needs compiling.
python.org publishes an *embeddable* Windows CPython (11 MB, includes `_ssl` + OpenSSL, `_sqlite3`
+ sqlite3.dll, `_ctypes` + libffi, the VC runtimes) and every desktop dependency has a prebuilt
`cp312-win_amd64` wheel (`pip install --platform win_amd64 --only-binary=:all:` resolves 32 wheels,
0 source builds). The script refuses to finish if a Linux `.so` appears or a Windows `.pyd` is
missing, so a broken payload fails on the server rather than on a customer's machine.

Result: ~30 MB zip (vs 119 MB for the frozen exe), no `objdump`/toolchain needed, and the same
`bidar_desktop.py` entry point.

## The Windows / PyInstaller route

```powershell
git clone <repo> ; cd bidar
.\platform\desktop\build.ps1
```

Needs Python 3.11+ (64-bit) and Node 20+ on that machine. Choose it when a single icon-bearing
`bidar-app.vN.exe` matters more than building without a Windows box.

## Publishing with GitHub Actions (automatic)

Every push to `master` (or a manual **Run workflow** from the Actions tab) runs
`.github/workflows/build-desktop-exe.yml`:

1. `verify` runs the server-edition smoke test on Linux.
2. `build` checks out full Git history, computes `D<commit count>`, builds
   `bidar-app.D<count>.exe` and `.sha256` on `windows-latest` (PyInstaller cannot cross-compile),
   and re-verifies the checksum.
3. `publish` downloads the artifact, creates/updates the GitHub Release `desktop-D<count>`, then
   uploads the exe and sidecar over SSH to the VPS, pulls the same commit, verifies the SHA-256,
   runs `fetch-release.sh`, and runs `deploy-server.sh` to rebuild/restart `api` and `web`.

No PC is needed after the one-time repository setup. Add these **Settings → Secrets and variables →
Actions** repository secrets (never commit them):

| secret | example | purpose |
| --- | --- | --- |
| `VPS_HOST` | `203.0.113.10` | SSH host of the production server |
| `VPS_USER` | `root` | SSH user allowed to deploy |
| `VPS_SSH_KEY` | dedicated OpenSSH private key | Dedicated deploy private key |
| `VPS_KNOWN_HOSTS` | `203.0.113.10 ssh-ed25519 AAAA...` | Pinned server host key (`StrictHostKeyChecking=yes`) |
| `VPS_APP_DIR` | `/var/www/bidar` | Optional; defaults to `/var/www/bidar` |
| `VPS_PORT` | `22` | Optional; defaults to `22` |

Use a dedicated deploy key (not a personal SSH key) and add its public key to the server's
`authorized_keys`. The workflow only deploys from `master`; it never runs on fork pull requests and
never prints secrets. The GitHub `GITHUB_TOKEN` only needs `contents: write` for releases.

## Manual fallback: publish from Windows

If Actions is unavailable, the manual script still works:

```powershell
.\platform\desktop\publish.ps1
```

1. `git pull --ff-only` the current branch (refuses a dirty tree, so the exe matches a commit).
2. `build.ps1` → `dist\desktop\bidar-app.D<commit-count>.exe` + `.sha256`, hash re-checked.
3. The exe is **not** added to git; the current branch is pushed as-is so the server builds the
   same commit.
4. `scp` uploads the exe and sidecar directly to `platform/desktop/releases` on the server (the
   directory mounted as `BIDAR_RELEASES_DIR`), verifies the sha256, runs `fetch-release.sh`, and
   `deploy-server.sh` rebuilds/restarts `api` and `web` with the latest commit-count version.

Switches: `-SkipBuild` (reuse the newest `dist\desktop` exe), `-SkipWeb`, `-SkipServer`,
`-Branch <name>`, `-Server root@host`, `-RemoteDir /path/on/server` (default
`<ServerRepo>/platform/desktop/releases`).

For the download to appear in the panel (`/super/desktop`, sidebar "نسخه دسکتاپ") the API container
must be running this branch with the releases directory bind-mounted as `BIDAR_RELEASES_DIR`; until
that is deployed, step 4 places the file on disk but nothing serves it yet.

## What the customer does

One line in `cmd` (no admin, no downloads page, no other software):

```
powershell -NoProfile -ExecutionPolicy Bypass -Command "iwr https://bidar-app.ir/api/desktop/install.ps1 -UseBasicParsing | iex"
```

Served by `GET /api/desktop/install.ps1`. It reads `/api/desktop/releases`, skips the download when
`%LOCALAPPDATA%\Bidar\installed.txt` already matches the latest version, verifies SHA-256, extracts
to `%LOCALAPPDATA%\Bidar\bidar`, adds a Start Menu shortcut, and starts the app. Re-running the same
line is the update path. The program folder sits *inside* the data folder, so updating replaces code
but never the database.

Same artifact without the script: unzip, double-click `bidar\bidar.cmd`.

## What lands on the customer machine

- `bidar\python.exe`, `bidar\Lib\site-packages\`, `bidar\platform\api\app\`, `bidar\platform\web\out\`.
- Data goes to `%LOCALAPPDATA%\Bidar\` — SQLite DB, per-install JWT secret, connector keys
  (encrypted). Never next to the program: it must survive an update.
- Logs go to `%LOCALAPPDATA%\Bidar\logs\session-<mode>-<stamp>-<pid>.log`, one new file per launch.
  The exe is windowed, so nothing is printed to a terminal; stdout/stderr and API/uvicorn logs go
  only to that session file. The exe and Start Menu shortcut use the Bidar icon (`bidar.ico`).
- First run shows the phone login screen. The OTP is requested and verified through the hosted
  router at `https://bidar-app.ir/api/router/*` (never directly with sms.ir); the business owner is
  bound to the verified mobile number. After login the local JWT keeps the panel usable offline,
  while AI calls need the hosted router session.
- Port 8765 on 127.0.0.1. Override with `BIDAR_PORT`. Starting a second copy opens the browser on
  the running one instead of failing.

## Status of this build

The payload assembles and is verified structurally (import surface, CRLF launchers, 0 Linux
objects, UI export, served endpoints). **It has not been booted on Windows yet** — nothing on this
server can execute a win_amd64 binary, and there is no PowerShell to even parse `install.ps1`. The
first real run is a one-command test on any Windows 10/11 machine.

## Not in this build

| missing | why | where it is tracked |
| --- | --- | --- |
| WhatsApp / Bale / Divar connectors | WA is a Node + Baileys process, so it needs a bundled `node.exe`; Bale/Divar libraries are not in `requirements-win.txt` (their imports stay guarded and raise a Persian "not installed" error) | server-brain `architecture/desktop-distribution.md` §5, §6 |
| licence keys / activation | not implemented | §7 |
| AI / SMS provider keys | never ship in the exe: OTP and LLM calls go through `https://bidar-app.ir/api/router/*` (override with `ROUTER_BASE_URL`) and need internet | §8 |
| worker process | `bidar.cmd` starts the API only; `bidar_desktop.py worker` exists but nothing launches it | §6 |
| code signing | needs a certificate | §D2 |
| installer, updater UI, tray/Tauri shell | the one-line install is enough to test with a real customer | §6 |
| Vazirmatn self-hosted | the export drops the jsdelivr `<link>`; Windows falls back to Tahoma | — |

The `/super` admin panel is hosted-only: `desktop-build.mjs` stashes it (along with the legacy
`/admin` redirect) before the static export, so the desktop exe has no super-admin route and the
desktop API does not mount `/api/admin`. The marketing pages are still exported and add weight;
pruning them belongs with the hosted-route exclusion in `platform/web/scripts/desktop-build.mjs`.
