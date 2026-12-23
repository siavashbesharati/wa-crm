#!/usr/bin/env bash
# The server half of publishing Bidar, from the VPS.
#
#   bash deploy.sh                    push this branch, rebuild api+web, recreate, verify
#   bash deploy.sh -m "Auth: say why"  commit what is already staged, then deploy it
#   bash deploy.sh --to-master        fast-forward master to this commit as well
#   bash deploy.sh --no-push          build and deploy what is already on this box
#   bash deploy.sh --dry              print every git/docker step, run none
#
# Version consistency is the reason this file exists. platform/desktop/deploy-server.sh reads
# `git rev-list --count HEAD` and `git rev-parse --short HEAD` at build time and stamps them into
# the images (D<count> for a desktop artifact, <count>-<sha> for the hosted footer), so this script
# never invents a number — it takes HEAD once, and at the end reads the built number back out of
# the *running* web container. A deploy that recreates only api leaves the old number being served:
# that is how the live panel said 349 while HEAD was 350, and the verify step below is what turns
# that into a non-zero exit instead of a confusing screenshot.
#
# It cannot build a Windows exe (PyInstaller does not cross-compile, and platform/desktop/publish.ps1
# on the operator's own machine is the only build host) — see platform/desktop/README.md.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

DRY=0
PUSH=1
TO_MASTER=0
MSG=""
while [ $# -gt 0 ]; do
    case "$1" in
        -m) MSG="${2:-}"; shift 2 ;;
        --to-master) TO_MASTER=1; shift ;;
        --no-push) PUSH=0; shift ;;
        --dry) DRY=1; shift ;;
        -h | --help) sed -n '2,20p' "$0"; exit 0 ;;
        *) printf 'unknown option: %s\n' "$1" >&2; exit 2 ;;
    esac
done

die() {
    printf '\033[31mdeploy stopped: %s\033[0m\n' "$*" >&2
    exit 1
}

run() {
    printf '  + %s\n' "$*"
    [ "$DRY" = 1 ] && return 0
    "$@"
}

[ -d .git ] || die "no .git here — run this from the repository root on the server"

# The same lock the Windows publish path uses, so two deploys cannot interleave buildx steps.
exec 9>/tmp/bidar-deploy.lock
if [ "$DRY" != 1 ] && ! flock -n 9; then
    die "another deploy holds /tmp/bidar-deploy.lock — wait for it (tail -f /tmp/bidar-deploy.log)"
fi

BRANCH="$(git symbolic-ref --short -q HEAD)" || die "detached HEAD: check out the branch you mean to deploy"
printf '\033[33mdeploying from %s\033[0m\n' "$BRANCH"

# ── 1. the tree must be committed, and only what is committed gets deployed ──────────────────
if ! git diff --quiet; then
    die "working tree has uncommitted edits:
$(git status --porcelain --untracked-files=no)"
fi
untracked="$(git ls-files --others --exclude-standard | head -10)"
[ -z "$untracked" ] || die "untracked files would be left behind:
$untracked"

if ! git diff --cached --quiet; then
    [ -n "$MSG" ] || die "staged work is not committed; pass -m \"…\" or commit it yourself"
    run git commit -m "$MSG"
fi

# ── 2. agree with origin before pushing anything ─────────────────────────────────────────────
if [ "$PUSH" = 1 ]; then
    run git fetch --quiet origin "$BRANCH"
    behind="$(git rev-list --count "HEAD..origin/$BRANCH" 2>/dev/null || echo 0)"
    ahead="$(git rev-list --count "origin/$BRANCH..HEAD" 2>/dev/null || echo 0)"
    if [ "$behind" != 0 ] && [ "$ahead" = 0 ]; then
        run git merge --ff-only "origin/$BRANCH"
    elif [ "$behind" != 0 ]; then
        die "this branch and origin/$BRANCH have diverged ($behind behind, $ahead ahead) — reconcile by hand"
    fi
    run git push origin "HEAD:$BRANCH"
fi

# ── 3. master is a pointer, not a checkout: moving it must not touch the tree mid-build ───────
if [ "$TO_MASTER" = 1 ]; then
    run git fetch --quiet origin master
    git merge-base --is-ancestor origin/master HEAD 2>/dev/null &&
        git merge-base --is-ancestor master HEAD 2>/dev/null ||
        die "master (local or on origin) has commits this branch does not — merging it is a human decision"
    run git branch -f master HEAD
    if [ "$PUSH" = 1 ]; then
        run git push origin master:master
    fi
fi

# ── 4. build and recreate (deploy-server.sh owns the version numbers) ─────────────────────────
COUNT="$(git rev-list --count HEAD)"
SHA="$(git rev-parse --short HEAD)"
IDENT="$COUNT-$SHA"
printf '\033[33mthis deploy is %s (next Windows build label: D%s)\033[0m\n' "$IDENT" "$COUNT"

# What the panel prints right now, before anything is rebuilt. A commit that only touches docs or
# this file moves HEAD without moving the served number, so the gap is normal — but it should be
# stated at the start of a run rather than discovered in a screenshot an hour later.
serving="$(docker exec iranexpedia-web sh -c \
    "grep -rhoE '[^0-9a-z][0-9]{3}-[0-9a-f]{7}[^0-9a-z]' /app/.next/static/chunks/ 2>/dev/null | sed 's/^.//;s/.\$//' | sort | uniq -c | sort -rn | head -1 | awk '{print \$2}'" \
    2>/dev/null)"
printf '  currently served: %s\n' "${serving:-(nothing running, or no number stamped in it yet)}"

run bash platform/desktop/deploy-server.sh

if [ "$DRY" = 1 ]; then
    printf '\ndry run: nothing was built, pushed or recreated\n'
    exit 0
fi

# ── 5. read the number back out of what is actually serving traffic ───────────────────────────
printf '\nverifying %s\n' "$IDENT"
for name in iranexpedia-api iranexpedia-web iranexpedia-worker; do
    printf '  %-22s started %s\n' "$name" "$(docker inspect --format '{{.State.StartedAt}}' "$name" 2>/dev/null || echo 'missing')"
done

served="$(docker exec iranexpedia-web sh -c "grep -rl '$IDENT' /app/.next/static/chunks/ 2>/dev/null | head -1" || true)"
[ -n "$served" ] || die "the served web bundle does not contain $IDENT — web was not rebuilt, so the panel still prints an older version"
printf '  web bundle carries %s\n' "$IDENT"

# The api entrypoint runs the bootstrap migrations before uvicorn binds, so the first request after
# `up -d` answers 502 from nginx. Polling, not retrying on failure: a container that is crash-looping
# still runs out of attempts here.
health=""
for _ in $(seq 1 24); do
    health="$(curl -sS --max-time 15 https://bidar-app.ir/api/health 2>/dev/null || true)"
    case "$health" in *'"ok":true'*) break ;; esac
    sleep 5
done
printf '  health: %s\n' "$health"
case "$health" in *'"ok":true'*) ;; *) die "api did not answer /api/health within 2 minutes" ;; esac

printf '\033[32mdeployed %s\033[0m\n' "$IDENT"
