# Bidar Desktop VPS → CircleCI → VPS release architecture

End-to-end release control runs on the Linux production VPS and CircleCI Cloud. A personal
Windows PC is **not** part of Build, Test, Release, or Deployment. GitHub is the private source
repository and GitHub Release destination only; **GitHub Actions is not used anywhere in the
release pipeline**.

```
Linux VPS (bidar release)
  -> git commit/push (explicit confirmation)
  -> GitHub PR branch / PR approval
  -> signed CircleCI API v2 trigger (branch: master)
  -> CircleCI: authorize_pr -> build_windows -> test_windows -> release_gate -> release
  -> VPS downloads and verifies the CircleCI artifacts through the CircleCI API
  -> VPS deploy_remote.sh: atomic release placement, service restart, health check, rollback on failure
  -> VPS verify_production.py: production health, listing, downloads, frontend version
```

Design rules:

- **VPS** is the only release operator: runs `bidar release`, manages commit-count versions, signs
  the trigger, talks to the CircleCI API, receives the verified artifact, deploys, and verifies
  production.
- **CircleCI** is the only builder/tester of the Windows EXE (`windows-server-2022` machine
  executor). The VPS never builds or runs the EXE.
- **No Windows Operator Machine** is required. There is no `bidar.cmd`, no Windows config/state
  directory for the operator, and no Windows documentation step for releasing.
- **No CircleCI SSH access to the VPS**: the old `deploy` / `verify_production` jobs and
  `bidar-ci-vps` (`VPS_SSH_KEY`, etc.) context are removed. Deployment and production checks run
  locally on the VPS.
- Secrets stay out of pipeline parameters, repository files, logs, and command arguments. The
  trigger HMAC key exists only on the VPS and in the restricted `bidar-ci-trigger` CircleCI
  context.

## Trigger contract

Pipeline parameters in `.circleci/config.yml`, sent by `bidar release`:

| parameter | type | meaning |
| --- | --- | --- |
| `release_requested` | boolean | workflow gate; default `false`, so ordinary push pipelines run no jobs |
| `release_id` | string | random 32-character lowercase hex id for this release request |
| `pr_number` | integer | pull request number |
| `pr_head_sha` | string | exact 40-character PR head commit |
| `requested_by` | string | operator identity (1-80 chars: letters, digits, `. _ @ -` or spaces) |
| `triggered_at` | string | UTC timestamp `YYYY-MM-DDTHH:MM:SSZ` |
| `trigger_signature` | string | 64-character lowercase hex HMAC-SHA256 over the canonical payload |

The signature is HMAC-SHA256 over compact sorted-key JSON containing `pr_head_sha`, `pr_number`,
`release_id`, `requested_by`, and `triggered_at`. `authorize_pr` is the only job with the
`bidar-ci-trigger` context; it verifies:

1. the HMAC signature with constant-time comparison;
2. timestamp freshness: at most 1800 seconds old and at most 300 seconds in the future;
3. all parameter formats and ranges;
4. the PR through GitHub: open, non-draft, same-repository branch, base `master`, head equals
   `pr_head_sha`, `reviewDecision == "APPROVED"`, and `mergeable == "MERGEABLE"`.

`build_windows` and `test_windows` receive no CircleCI contexts (no GitHub token, no trigger key,
no VPS credentials). `release_gate` and `release` re-check live PR approval/mergeability, exact
head, artifact metadata, and the **monotonic version guard**. `release` remains in the
`bidar-desktop-production` serial group. All jobs are filtered to `master` only.

The VPS never needs a GitHub API token to trigger/build/release; pushing uses the repository's
normal Git transport (deploy key or SSH credential), while CircleCI API calls use a separate
CircleCI personal API token. If an optional GitHub read token is configured in the VPS shell, the
local production verification also cross-checks the GitHub Release assets; otherwise the
CircleCI `release` job remains authoritative for that publication check.

## One-time VPS setup

Prerequisites on the Linux VPS (the production checkout, normally `/var/www/bidar`):

- Git with push access to `siavashbesharati/wa-crm` and full history (not shallow).
- Python 3.10+ (standard library only; no Windows toolchain).
- `bash`, `git`, `docker`/`docker compose`, `curl`, and `sha256sum` for the local deploy script.
- A clean production checkout that is the VPS deployment directory (or pass `--app-dir` /
  `BIDAR_DEPLOY_APP_DIR` only if you intentionally manage another checkout).
- CircleCI personal API token (not a project token) from CircleCI User Settings -> Personal API
  Tokens.

Store the token in a private mode-600 file (do not pass it as a command-line argument):

```bash
mkdir -p ~/.config/bidar ~/.local/state/bidar
chmod 700 ~/.config/bidar ~/.local/state/bidar
install -m 600 /dev/null ~/.config/bidar/circleci-token
# Edit ~/.config/bidar/circleci-token and paste the token.
```

Token precedence: `--token-file` -> `CIRCLECI_TOKEN` env -> `~/.config/bidar/circleci-token` ->
`~/.circleci/cli.yml` (if present and mode 600). Group/world-readable secret files are rejected.

Generate the trigger HMAC key directly into a private file:

```bash
(umask 077 && python3 -c 'import secrets; print(secrets.token_hex(32))' \
  > ~/.config/bidar/trigger-hmac)
chmod 600 ~/.config/bidar/trigger-hmac
```

Put the exact same value in the CircleCI organization context `bidar-ci-trigger` as
`BIDAR_TRIGGER_HMAC_KEY`. Never reuse the CircleCI API token as the HMAC key. The CLI rejects keys
shorter than 32 characters.

Install/link the POSIX launcher (it is the only operator launcher):

```bash
mkdir -p ~/.local/bin
ln -sf "$(pwd)/platform/desktop/ci/bidar" ~/.local/bin/bidar
bidar --help
```

Optional overrides: `BIDAR_PYTHON`, `BIDAR_CONFIG_DIR`, `BIDAR_STATE_DIR`,
`CIRCLECI_PROJECT_SLUG`, `CIRCLECI_API_BASE`, `BIDAR_PRODUCTION_URL`, `BIDAR_DEPLOY_APP_DIR`,
`BIDAR_REQUESTED_BY`, `BIDAR_HEALTH_URL` (local health URL used by `deploy_remote.sh`, default
`http://127.0.0.1:8000/api/health`). Config lives under `~/.config/bidar` (or
`$XDG_CONFIG_HOME/bidar`); non-secret state and the release lock live under
`~/.local/state/bidar` (or `$XDG_STATE_HOME/bidar`). Both are POSIX-only paths; no Windows
`%APPDATA%`/`%LOCALAPPDATA%` operator paths are used.

## CircleCI project settings

Follow the project for `siavashbesharati/wa-crm` using the checked-in `.circleci/config.yml`
(do not replace it with a sample config). Pipeline parameters are declared there. The account/plan
must allow Windows machine execution (`windows.medium` with
`windows-server-2022-gui:current`).

### Project environment variables (non-secret only)

| name | value |
| --- | --- |
| `PRODUCTION_BASE_URL` | optional public URL, default `https://bidar-app.ir` |
| `CI_ARTIFACTS_DIR` | optional, default `ci-artifacts` |

**Never put secrets in project environment variables.** Windows build/test jobs run PR code with
no context, so project variables are visible to that code. Remove obsolete
`BIDAR_CI_ALLOWED_USERS` if present.

### Contexts and restrictions

Create three organization contexts (`bidar-ci-trigger`, `bidar-ci-pr`, `bidar-ci-release`).
Restrict every context to this project and a trusted security group, and add this expression
restriction to each:

```
pipeline.git.branch == "master" and not job.ssh.enabled
```

| context | used by | variable names |
| --- | --- | --- |
| `bidar-ci-trigger` | `authorize_pr` only | `BIDAR_TRIGGER_HMAC_KEY` |
| `bidar-ci-pr` | `authorize_pr`, `release_gate` | `GITHUB_TOKEN` — fine-grained read-only: Contents read, Pull requests read, Metadata read |
| `bidar-ci-release` | `release` | `GITHUB_TOKEN` — contents-write token: Contents read/write, Pull requests read, Metadata read (classic: `repo`) |

Notes:

- The read and write GitHub tokens are separate; do not define `GITHUB_TOKEN` at project level.
- `bidar-ci-trigger` is attached only to `authorize_pr`; no GitHub or release token shares it.
- The former `bidar-ci-vps` context and its `VPS_*` secrets are no longer referenced by any job.
  Do not attach it to any workflow. Leave or remove those credentials according to your credential
  policy; this patch does not delete secrets.
- `release` uses the `bidar-desktop-production` serial group so concurrent pipelines cannot
  publish releases out of order.
- `build_windows` and `test_windows` receive no context.

## GitHub repository settings

### Branch protection

Configure `master` branch protection to require pull requests and at least one approving review,
and dismiss stale approvals on new pushes. `authorize_pr`, `release_gate`, and the `release` job's
gate require GitHub GraphQL `reviewDecision == "APPROVED"` and mergeable state; they reject
conflicts, drafts, missing approvals, stale head SHAs, forks, and non-master bases.

### GitHub Actions removal

All `.github/workflows` files have been removed. In GitHub repository settings, delete obsolete
Actions secrets/variables if present, and keep `.github/workflows` empty. `bidar release` preflight
fails if any workflow files exist so the old architecture cannot silently return. GitHub Releases
are still created on GitHub by CircleCI's `release` job; GitHub remains the source and release
asset destination.

## VPS release runbook

Create a non-master branch, make changes on the VPS checkout, push the branch, open a PR against
`master`, and get it approved. The personal Windows PC is not needed at any step.

1. Validate first (read-only; never commits, pushes, triggers, deploys, or writes state):

   ```bash
   bidar release --dry-run
   ```

   This checks the repository, tracked/untracked sensitive paths, required CI files (including the
   absence of `bidar.cmd`), Python syntax, `.circleci/config.yml` markers (no GitHub Actions and no
   removed CircleCI VPS deploy markers), `deploy_remote.sh` syntax, absence of GitHub Actions
   workflows, branch/remote/PR/tag state, production monotonic guard (fail-closed), and the signed
   trigger plan (signature redacted). If the working tree is dirty, dry-run stops after reporting
   what would be committed.

2. Run the release:

   ```bash
   bidar release
   # or: bidar release -m "Release desktop update"
   # or: bidar release --pr 42
   ```

   The CLI (`platform/desktop/ci/bidar_release.py`):

   - acquires a non-blocking local exclusive lock for this repository so two VPS release commands
     cannot race;
   - requires a clean full-history checkout on a non-master branch with a configured `origin` and
     a valid deployment directory;
   - shows `git status` and asks for explicit confirmation before `git add -A` + `git commit` when
     dirty (no `--no-verify`, hooks not skipped);
   - refuses sensitive-looking paths and still leaves the final tracked-secret check to
     `check_tracked_secrets.ps1` and the gates;
   - computes `D<git rev-list --count HEAD>`, checks remote history is not diverged, and asks for
     explicit confirmation before a plain `git push` (never force-push);
   - resolves the PR from `refs/pull/*/head` matching HEAD (or verifies `--pr`), refusing ambiguous
     or missing PRs;
   - rejects a remote tag `desktop-Dxxx` pointing at a different commit;
   - enforces the **monotonic version guard** against production (strictly newer; unreachable,
     malformed, equal, or older versions fail closed; `--rerun` never bypasses it);
   - asks for explicit confirmation before posting the signed CircleCI trigger;
   - tracks the CircleCI workflow and all five jobs, printing status transitions and a final report
     for PR authorization, Windows build, Windows tests, release gate, and GitHub Release;
   - after CircleCI success, downloads `artifacts/metadata.json` and the EXE/sidecar from the
     `build_windows` job via the CircleCI artifacts API, validates metadata against the signed
     request/PR head/version, checks EXE size >= 40 MB, SHA-256 and sidecar, then runs the local VPS
     deployment and production verification;
   - exits `0` on full success, `1` on failure/timeout/preflight error, `2` when the operator
     declines a confirmation, and `130` on Ctrl-C (pipeline id and local phase state remain in
     local state).

   Use `--yes` only for intentional non-interactive operation; it auto-confirms commit, push, and
   trigger. `--message` supplies the commit message. **No secrets are passed on the command line.**

3. Resume or inspect any pipeline at any time:

   ```bash
   bidar status <pipeline-id>
   bidar status <pipeline-id> --watch
   bidar status --watch            # uses the tracked pipeline for the current repo
   ```

   A snapshot prints pipeline state, workflow state, all job statuses, and recorded local
   deploy/verify state. `--watch` polls CircleCI until terminal and exits non-zero if any job
   failed or a required job is missing. If the pipeline succeeded but the VPS was interrupted
   before local deployment/verification finished, running `bidar release` for the same commit
   attaches to the successful pipeline and resumes local deployment/verification without triggering
   a duplicate pipeline.

## Monotonic version guard

The version guard is implemented once in `platform/desktop/ci/version_utils.py` and enforced at
three points:

1. **VPS CLI before trigger** — reads `<production>/api/desktop/releases`; fails closed if the
   endpoint is unreachable, non-200, invalid JSON, not `ok=true`, or `latest` is malformed. Only
   strictly newer `D<commit-count>` versions pass. Equal/older versions are rejected even with
   `--rerun`.
2. **CircleCI release gate** — `verify_pr_state.py --mode release-gate` repeats the same check
   using `PRODUCTION_BASE_URL` (public, non-secret) before `release` and again immediately before
   GitHub Release publication, so a stale pipeline cannot publish after a newer version shipped.
3. **VPS before local deploy** — repeats the guard immediately before calling `deploy_remote.sh`.
   If local state records a completed deploy and only verification is pending, production latest
   must already equal that exact version before verification resumes.

Version ordering matches production `_version_key` semantics for `D<n>`/`v<n>`/dotted numeric
versions; malformed production latest values fail closed.

## Local VPS deployment, rollback, and production verification

- `circleci_utils.py` calls the CircleCI artifacts API using the CircleCI token on the API host
  only. Artifact download URLs are validated (https except localhost tests, no credentials),
  redirects are handled manually, tokens are never sent to artifact hosts, sizes are capped
  (metadata 1 MiB, sidecar 64 KiB, EXE 512 MiB), and partial downloads are deleted on error.
- `deploy_local.py` stages the verified EXE/sidecar under `/tmp/bidar-release-*`, strips release
  secrets from the subprocess environment, and runs `deploy_remote.sh` locally with the configured
  deployment directory.
- `deploy_remote.sh` verifies staged checksums, refuses a dirty checkout, snapshots the previous
  Git commit/branch and Docker images, checks out the exact tested PR commit, verifies
  `D<rev-list --count HEAD>` matches, atomically places the release into
  `platform/desktop/releases` (preserving an identical existing release), runs
  `fetch-release.sh` and `deploy-server.sh`, and waits for local health. On failure it moves a
  newly added release to `.build/ci-rollback/`, restores the previous checkout/images (or rebuilds
  via `deploy-server.sh`), re-verifies releases and health, and exits non-zero.
- `verify_production.py` checks public `/api/health`, `/api/desktop/releases` latest/entry
  metadata, full downloads and SHA-256/size/headers for both `/api/desktop/download/<version>` and
  `/latest`, and the deployed frontend version marker. It optionally cross-checks the GitHub
  Release tag/assets when `GITHUB_TOKEN`/`GH_TOKEN` is present on the VPS; otherwise the CircleCI
  `release` job already verified the published assets.

### Idempotency and duplicate protection

- Before posting a CircleCI trigger, `bidar release` persists a non-secret `triggering` intent in
  local state. If the connection drops or CircleCI returns an ambiguous response, state becomes
  `trigger_uncertain` and later runs for the same commit refuse to trigger again unless `--rerun`
  is explicitly given after inspecting CircleCI. A confirmed HTTP 4xx rejection is recorded as
  `trigger_rejected` and does not require `--rerun` after fixing configuration.
- Local state records pipeline id, commit, PR, version, jobs, and local `deploy_status` /
  `verify_status` (no secrets). An active pipeline for the same commit is attached to; an active
  pipeline for another commit blocks unless `--rerun` is explicitly given.
- A succeeded tracked pipeline for the same commit resumes local deployment/verification if not
  complete, or reports already complete without re-triggering.
- A remote tag at the same commit requires `--rerun` when no resumable successful pipeline state
  exists; a tag at a different commit is a hard failure and never overwritten.
- `--rerun` only overrides duplicate/idempotency state/tag guards. It never bypasses signature,
  approval, mergeability, artifact integrity, tag-collision, serial-group, or monotonic version
  guards.
- `github_release.py` never clobbers existing tags/assets; `deploy_remote.sh` rolls back; the
  local lock prevents overlapping VPS operations for the same repository.

### Failure and recovery

| failed/suspect step | recovery |
| --- | --- |
| `authorize_pr` | Trigger expired (>30 min), bad HMAC, PR not approved/mergeable, head moved, fork, or non-master base. Fix PR/approval, then rerun `bidar release`. Check `BIDAR_TRIGGER_HMAC_KEY` matches VPS and CircleCI context. |
| `build_windows` / `test_windows` | Inspect the CircleCI job log (Windows test failure includes session log tail). Fix the commit, push, get approval, rerun `bidar release`. |
| `release_gate` | PR approval/mergeability/head changed, artifact metadata mismatch, or monotonic version guard rejected the version. Resolve and rerun. |
| `release` | GitHub Release failure: tag collision, asset upload limit, or contents-write token. Existing tags/assets are never overwritten. Inspect before `--rerun`. |
| local deploy | `deploy_remote.sh` restores previous checkout/images and moves a failed new release to `.build/ci-rollback/`. Inspect deploy output and production health before retrying. |
| local production verification | Deployment may have occurred. Inspect production health, release listing/download SHA-256 and frontend version. If deploy state is recorded as passed, rerunning `bidar release` for the same commit resumes verification without redeploying. |
| local Ctrl-C/timeout | Pipeline continues in CircleCI. Resume with `bidar status <pipeline-id> --watch`; rerun `bidar release` to attach/resume local phases. Never trigger a duplicate before checking status. |
| trigger response lost | Local state is `trigger_uncertain` and blocks duplicate triggers for that commit. Inspect CircleCI for the commit/release id; use `--rerun` only after confirming no pipeline exists. |

## Windows build and tests (CircleCI only)

`build_windows.ps1` runs on CircleCI's Windows executor:

- verifies the pipeline runs on `master`, validates signed-trigger metadata parameters, fetches
  `refs/pull/<n>/head`, and checks out the exact PR head SHA;
- runs `check_tracked_secrets.ps1` before building;
- computes `D<rev-list --count HEAD>` and invokes `platform/desktop/build.ps1`, producing
  `dist/desktop/bidar-app.<version>.exe` and `.sha256`;
- writes `artifacts/metadata.json` (version, commit SHA, PR, release id, requester, trigger time,
  workflow id, size, SHA-256).

`setup_windows_toolchain.ps1` selects/installs Python 3.11+ 64-bit and Node.js 20 LTS.
`test_windows_exe.ps1` verifies artifact size/sidecar/hash, boots the packaged EXE with
`BIDAR_NO_BROWSER=1`, checks local health/static assets/version, confirms hosted-only routes are
404/405, checks default `%LOCALAPPDATA%\Bidar` SQLite/log isolation, and checks `BIDAR_DATA_DIR`
override isolation. No Windows machine belonging to the operator is used.

## Mock tests

All local tests are mock/isolated and never trigger CircleCI, publish releases, deploy, or touch
production:

```bash
python3 -m unittest discover -s platform/desktop/ci/tests -v
```

They cover version ordering and fail-closed monotonic guard (newer/equal/older/unreachable/invalid
and `--rerun` blocked), signed trigger authorization and rejection, GitHub PR gate checks,
CircleCI artifact download/redirect/secret-safety and metadata validation, VPS-local
deploy/verify orchestration with mocked deploy and local HTTP production server, resume after a
successful pipeline, trigger idempotency/`trigger_uncertain`, status/output redaction, and shell
syntax/rollback behavior.

## Remaining live prerequisites

No live trigger, release, or deployment was performed during this architecture preparation.

1. CircleCI project followed/activated for `siavashbesharati/wa-crm`; plan allows Windows machine
   jobs.
2. Organization contexts `bidar-ci-trigger`, `bidar-ci-pr`, `bidar-ci-release` configured with
   least-privilege variables, project/security-group restriction, and
   `pipeline.git.branch == "master" and not job.ssh.enabled`. HMAC key matches the VPS private
   file. The obsolete `bidar-ci-vps` context is unused.
3. GitHub `master` branch protection requires PR approval and dismisses stale reviews; GitHub
   Actions workflows remain absent.
4. VPS has Python 3.10+, full-history production checkout with push credentials, CircleCI
   personal API token file (mode 600), HMAC key file (mode 600), `bidar` launcher on PATH, and
   local deploy prerequisites (`docker`, `docker compose`, `curl`, `bash`, clean checkout).
5. A real test PR targeting `master` from a same-repo non-master branch has an approving review and
   is mergeable.
6. From the VPS: `bidar release --dry-run`, then `bidar release`; confirm all five CircleCI jobs
   reach `success`, the VPS downloads/verifies artifacts, local deploy succeeds (with rollback
   ready), and production verification passes.
