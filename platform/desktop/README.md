# Desktop packaging (Windows)

Turn this checkout into something a customer runs without installing Python, Node, or a database.

| file | runs on | does |
| --- | --- | --- |
| `build-payload.sh` | this Linux server | embeddable CPython + win_amd64 wheels + API source + UI export → zip |
| `requirements-win.txt` | (read by the script) | the desktop dependency set — only packages with Windows wheels |
| `payload/python312._pth` | inside the zip | sys.path of the shipped runtime; ignores the customer's own Python |
| `payload/bidar.cmd` | inside the zip | the launcher the customer double-clicks |
| `build.ps1` | Windows (CircleCI Windows executor) | freezes the windowed `bidar-app.D<commit-count>.exe` via PyInstaller |
| `bidar.spec` | Windows (via PyInstaller) | freeze recipe; bundles `platform/web/out` as `web/`, uses `bidar.ico` |
| `bidar_desktop.py` | either | the entry point: sets `EDITION=desktop`, serves, opens a browser |
| `publish.ps1` | legacy | old manual publish script; not used by the release pipeline |
| `fetch-release.sh` | this Linux server | verifies every release binary and its checksum in `platform/desktop/releases` |
| `ci/bidar_release.py` (+ `bidar`) | Linux VPS | `bidar release` / `bidar status`: signed CircleCI trigger, artifact download, local VPS deploy, production verification |
| `ci/*.py`, `ci/*.ps1`, `ci/deploy_remote.sh` | CircleCI Cloud + Linux VPS | authorization gates and Windows build/tests on CircleCI; GitHub Release on CircleCI; local deploy/rollback and production verification on the VPS |

## Legacy packaging notes (not used for releases)

`build-payload.sh` and `build.ps1` describe older manual packaging routes. Production releases are
built and tested **only** on CircleCI Cloud's Windows executor; the Linux VPS never builds the
Windows EXE, and a personal Windows PC is not part of Build, Test, Release, or Deployment.

## Publishing with CircleCI (VPS-only operator)

GitHub is only the private source repository and GitHub Release destination; **GitHub Actions is
not used** (`.github/workflows` has been removed). The release operator runs on the Linux VPS, not
on a Windows PC:

```bash
bidar release --dry-run   # read-only preflight: tree/secrets/CI/version-guard checks and trigger plan
bidar release             # confirm commit/push if needed, push branch, trigger CircleCI, track jobs, deploy locally, verify production
bidar status <pipeline-id> --watch
```

`bidar release` runs on the Linux VPS, checks the local Git tree, refuses sensitive paths, Windows
operator launchers, and GitHub Actions workflows, confirms before committing dirty changes and
before a plain (never force) push, verifies the PR head, enforces the fail-closed monotonic version
guard against production, signs a fresh CircleCI API v2 trigger with `BIDAR_TRIGGER_HMAC_KEY` (kept
only in a mode-600 file on the VPS and in the restricted `bidar-ci-trigger` context), triggers
`release_requested=true` on `master`, and tracks all five jobs: `authorize_pr`, `build_windows`,
`test_windows`, `release_gate`, and `release`. The Windows build/tests run exclusively on CircleCI
Cloud's native Windows executor with no secret contexts; release gates re-check PR
approval/mergeability, artifact integrity, the monotonic version guard, and serial-group
concurrency. After CircleCI succeeds, the VPS downloads and verifies the CircleCI artifacts,
deploys locally with `deploy_remote.sh` (atomic placement, health check, rollback on failure), and
verifies production health, release listing, downloads, and deployed frontend version. The command
is idempotent (reattaches to an active pipeline, resumes local deploy/verify after a successful
pipeline, detects duplicate versions and tag collisions; `--rerun` never bypasses security gates or
the monotonic guard).

One-time VPS setup — CircleCI personal API token and HMAC key files, contexts,
least-privilege GitHub tokens, branch protection, failure recovery, and remaining live
prerequisites — is documented in [`ci/README.md`](ci/README.md). The legacy comment trigger,
GitHub Actions workflows/secrets, Windows operator launcher (`bidar.cmd`), and CircleCI SSH deploy
secrets/context (`bidar-ci-vps`) are obsolete and must not be restored.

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
