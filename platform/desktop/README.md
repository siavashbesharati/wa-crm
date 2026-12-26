# Desktop packaging (Windows)

Turn this checkout into something a customer runs without installing Python, Node, or a database.

| file | runs on | does |
| --- | --- | --- |
| `build-payload.sh` | this Linux server | embeddable CPython + `node.exe` + win_amd64 wheels + API source + UI export + the three connectors → zip |
| `requirements-win.txt` | (read by the script) | the desktop dependency set — only packages with Windows wheels |
| `payload/python312._pth` | inside the zip | sys.path of the shipped runtime; ignores the customer's own Python |
| `payload/bidar.cmd` | inside the zip | the launcher the customer double-clicks |
| `build.ps1` | Windows (your own machine) | freezes the windowed `bidar-app.D<commit-count>.exe` via PyInstaller |
| `bidar.spec` | Windows (via PyInstaller) | freeze recipe; bundles `platform/web/out` as `web/`, uses `bidar.ico` |
| `bidar_desktop.py` | either | the entry point: sets `EDITION=desktop`, serves, opens a browser |
| `publish.ps1` | Windows | one-shot release: build, push the branch, ship the exe to this server, deploy |
| `ingest-release.sh` | this Linux server (via ssh) | the server half of `publish.ps1`: `pre` pulls and opens the staging dir, `post` verifies every staged artifact, installs them, deploys |
| `fetch-release.sh` | this Linux server | verifies every release binary and its checksum in `platform/desktop/releases` |
| `inspect-exe.py` | either (stdlib only) | reads the version literal back out of an exe's bundled UI, so a wrong label cannot be published |

## Publishing (manual — no CI of any kind)

GitHub is the source repository only — `platform/desktop/ci/` is gone and **every** GitHub Actions
workflow has been deleted, so `.github/workflows/` must stay absent. No service may build this app.
PyInstaller cannot cross-compile, and the operator's own Windows machine is the only build host.

```powershell
.\platform\desktop\publish.ps1 -Server <ssh-host>   # build + push + ship + deploy, one shot
.\platform\desktop\build.ps1                        # build only -> dist\desktop\bidar-app.D<commit-count>.exe
```

`publish.ps1` resolves the branch and version itself: it builds, verifies every artifact against its
`.sha256` — the frozen exe, plus the newest `bidar-setup-*-win-x64-*.exe` whenever `build-setup.ps1`
has produced one — pushes the branch, then asks the server for two things through `ingest-release.sh` —
`pre` (clean tree, else it prints the offending files and stops) `pull --ff-only` and open a `/tmp`
staging dir, then `post` (re-check each checksum on the server, and only once all of them pass move
the files into `platform/desktop/releases`, run `fetch-release.sh`, then `deploy-server.sh` **detached** behind
`/tmp/bidar-deploy.lock` so a reset connection cannot abort a build halfway). `-SkipBuild`,
`-SkipWeb` and `-SkipServer` do one half at a time. The remote work sits in a shell file on purpose:
Windows PowerShell 5.1 strips double quotes from native arguments, which used to turn
`test -z "$(git status --porcelain)"` into `test -z M <path>` on the server.

Uploading an exe by hand needs no rebuild: `platform/desktop/releases` is bind-mounted read-only
into the API as `/var/lib/bidar/releases`, and `/api/desktop/releases` selects the newest
`bidar-app.*` on its own.

```bash
scp bidar-app.D<ver>.exe bidar-app.D<ver>.exe.sha256 \
    root@87.107.110.202:/var/www/bidar/platform/desktop/releases/
```

Server code (web/API) is the separate step — `bash platform/desktop/deploy-server.sh` takes
`D<commit-count>` from `git rev-list --count HEAD`, exports it as `NEXT_PUBLIC_APP_VERSION`, writes
the same value to `platform/web/VERSION` (generated and gitignored; the web image builds without
`.git`, so that file is its fallback), then builds api+web and recreates **api, web and worker** with
`--no-deps`. Check `curl -sS https://bidar-app.ir/api/health` afterwards.

A deploy cannot change an exe: `deploy-server.sh` rebuilds the containers and re-publishes what
`/api/desktop/releases` advertises, while the number the desktop footer shows was inlined into the
JavaScript by `next build` and frozen into the archive on Windows. `ingest-release.sh post` therefore
reads that literal back out of the uploaded binary (`inspect-exe.py`) before installing it — a file
named `bidar-app.D342.exe` whose UI says anything else is rejected instead of served. If a running
exe displays a number older than its own file name, the process answering on `127.0.0.1:8765` is not
that exe: the second launch opens whatever instance already holds the port, so close the older
process (or the Start Menu copy under `%LOCALAPPDATA%\Bidar`) and start the new file again.

`build.ps1` reads `platform/web/VERSION` only as a fallback when the commit count is unavailable and
never writes it; a missing file (fresh clone) shows as `dev` rather than failing the build. The
version is monotonic because `D<commit-count>` counts commits — never reissue a version production
already serves.

`build-payload.sh` is the no-Windows route, and the one a customer is installed from: it assembles
an embeddable CPython, a bare `node.exe`, the win_amd64 wheels and all three channel connectors into
a **zip**. `install.ps1` takes the newest zip in the releases directory; the exe stays a
double-clickable, API-only bundle.

## What the customer does

One line in `cmd` (no admin, no downloads page, no other software):

```
powershell -NoProfile -ExecutionPolicy Bypass -Command "iwr https://bidar-app.ir/api/desktop/install.ps1 -UseBasicParsing | iex"
```

Served by `GET /api/desktop/install.ps1`. It reads `/api/desktop/releases` and takes the newest
**installer**, falling back to the newest **zip** when only a payload has been published (an
`exe` is a frozen single file and cannot be unpacked into a folder, so it is never installed this
way). It skips the download when `%LOCALAPPDATA%\Bidar\installed.txt` already holds that file name
(the build stamp inside the name is what makes a rebuild install, not just a version bump), verifies
SHA-256, installs, and starts the app. Re-running the same line is the update path.

With an installer the program folder goes to `%ProgramFiles%\Bidar` (or the user's own Programs
folder when UAC is refused), the Start Menu entry and the Add/Remove Programs entry are the
installer's, and upgrading stops the running processes by path before replacing files. With the zip
fallback the program folder sits *inside* the data folder instead. Either way the customer database,
channel sessions and connector keys stay in `%LOCALAPPDATA%\Bidar`, which no update or uninstall
step touches.

### `build-setup.ps1` — the installer

Run on Windows after the payload zip exists:

```powershell
.\platform\desktop\build.ps1          # (optional) the frozen single-file exe, API only
# copy the payload zip from the server, then:
.\platform\desktop\build-setup.ps1 -PayloadZip .\dist\desktop\bidar-desktop-418-win-x64-20261226-1116.zip
```

It needs Inno Setup 6.4+ (`winget install JRSoftware.InnoSetup`), extracts the payload to a staging
folder, checks that `bidar.cmd`, `python.exe`, `node.exe` and the connector bundle are in it, and
compiles `bidar-setup.iss` into `bidar-setup-<version>-win-x64-<stamp>.exe` plus its `.sha256`
sidecar, reusing the payload's own version and stamp so the two artifacts carry one number.

Signing is opt-in and takes the whole signtool command line, in **single quotes** - in double quotes
PowerShell expands `$f` to nothing before the script ever sees it:

```powershell
.\platform\desktop\build-setup.ps1 -SignCommand 'signtool sign /fd SHA256 /a /tr <tsa> /td SHA256 $f'
```

That line is handed to ISCC as the sign tool the installer script names, and it signs the uninstaller
too, which Windows checks separately when setup replaces an install.

Nothing in the installer adds a firewall rule, an exclusion, a scheduled task or an autostart entry. An
upgrade clears the payload's own `Lib` and `platform` trees before writing the new ones, Inno's install
log goes to the user's TEMP folder and never to the data folder, and a declined UAC prompt makes
`install.ps1` run the same installer again with `/CURRENTUSER` so the update still lands per-user.

Copy `bidar-setup-*.exe` and its `.sha256` next to the payload files in `BIDAR_RELEASES_DIR`
(`/var/lib/bidar/releases/`); from that moment `install.ps1` and the panel hand customers the
installer instead of the zip, and the payload stays published for anyone who wants the folder.

Same artifact without the script: unzip, double-click `bidar\bidar.cmd`.

## What lands on the customer machine

- `bidar\python.exe` (embeddable CPython), `bidar\node.exe`, `bidar\Lib\site-packages\`,
  `bidar\platform\api\app\`, `bidar\platform\web\out\`, and the connectors under
  `bidar\platform\{wa,bale,divar}-connector\` — WhatsApp as a single bundled
  `dist\edge-connector.mjs` with its `.wasm` codec beside it.
- `bidar.cmd` runs `bidar_desktop.py supervisor`, which keeps six children up: the API, the worker,
  the edge sync client and the three connectors. Each connector gets the loopback API address and its
  own machine-local key file, and writes its own pairing state (Baileys creds, Bale/Divar sessions)
  into the local database. Nothing of theirs leaves the machine except what `edge_sync` carries: the
  messages it pushes up and the AI replies it asks for.
- Data goes to `%LOCALAPPDATA%\Bidar\` — SQLite DB, per-install JWT secret, connector keys
  (encrypted). Never next to the program: it must survive an update.
- Logs go to `%LOCALAPPDATA%\Bidar\logs\session-<mode>-<stamp>-<pid>.log`, one new file per launch.
  The exe is windowed, so nothing is printed to a terminal; stdout/stderr and API/uvicorn logs go
  only to that session file. The exe and Start Menu shortcut use the Bidar icon (`bidar.ico`).
- First run shows the phone login screen. The OTP is requested and verified through the hosted
  router at `https://bidar-app.ir/api/router/*` (never directly with sms.ir); the business owner is
  bound to the verified mobile number. After login the local JWT keeps the panel usable offline,
  while AI calls need the hosted router session.
- Authorization is the phone number, and it is re-checked rather than remembered: the
  `entitlement_keeper` thread posts the bearer token to `POST /api/router/session/check` shortly
  after launch, again after every login, and then every `ENTITLEMENT_CHECK_SECONDS` (1800 = 30
  min). The answer is cached in the local DB, and the UI reads it from the local
  `GET /api/desktop/entitlement` (plus `POST …/entitlement/check` for the banner's retry button).
  Three outcomes, on purpose: **allowed** → nothing changes; **refused** (`unknown_number`,
  `revoked`, `expired`) → `app.services.ai_reply` stops AI on this machine without another round
  trip and the red banner in the shell shows the server's own sentence; **router unreachable** →
  the previous answer is kept and the outage is recorded as `last_error`, because a laptop on a
  train is not a revoked customer.
- The subscription tier arrives with that same answer. A fresh install starts on `starter` and moves
  to whatever the operator granted in `/super`; the build-time `DESKTOP_PLAN = "scale"` is gone, so
  the exe can no longer hand out the top tier by itself.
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
| connectors inside the **exe** | `build-payload.sh` carries all three now; `bidar-app.*.exe` does not — PyInstaller was never asked to swallow a 71 MB `node.exe`. A customer who needs WhatsApp/Bale/Divar gets the zip | server-brain `architecture/desktop-distribution.md` §5, §6 |
| attachments other than voice | only a recording travels (transcribed server-side, then dropped); a photo or a document stays on the laptop and reaches the hosted panel as its kind alone | §5 |
| entitlement without a key | the operator's ruling removed licence keys and the activation screen: what entitles a machine is its phone number on the server allowlist (`app/services/entitlements.py`), re-asked every 30 minutes by `app/services/entitlement_keeper.py`. None of that runs on a customer laptop yet — the published payload is from before it, so the key-era path is what a current install still carries | §7 |
| AI / SMS provider keys | never ship in the exe: OTP and LLM calls go through `https://bidar-app.ir/api/router/*` (override with `ROUTER_BASE_URL`) and need internet | §8 |
| code signing | needs a certificate | §D2 |
| installer, updater UI, tray/Tauri shell | the one-line install is enough to test with a real customer | §6 |
| Vazirmatn self-hosted | the export drops the jsdelivr `<link>`; Windows falls back to Tahoma | — |

The `/super` admin panel is hosted-only: `desktop-build.mjs` stashes it (along with the legacy
`/admin` redirect) before the static export, so the desktop exe has no super-admin route and the
desktop API does not mount `/api/admin`. The marketing pages are still exported and add weight;
pruning them belongs with the hosted-route exclusion in `platform/web/scripts/desktop-build.mjs`.
