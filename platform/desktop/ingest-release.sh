#!/usr/bin/env bash
# Server half of platform/desktop/publish.ps1. Lives in a file so the Windows side only ever
# sends ssh a command with no double quotes in it: Windows PowerShell 5.1 eats embedded quotes
# when it builds the argv for a native program, which silently rewrites `test -z "$(git ...)"`
# into `test -z M path` on the server.
#
#   pre   prepare the checkout and the staging directory (runs before the scp)
#   post  verify everything that was staged, install it, deploy (runs after the scp)
set -euo pipefail

phase="${1:-}"
repo="${2:-}"
branch="${3:-}"
stage="${4:-}"
releases="${5:-}"

case "$phase" in
pre)
    [ -d "$repo/.git" ] || { printf 'No git repository at %s\n' "$repo" >&2; exit 1; }
    cd "$repo"
    dirty="$(git status --porcelain)"
    if [ -n "$dirty" ]; then
        printf 'Server tree is not clean, refusing to pull:\n%s\n' "$dirty" >&2
        printf 'Fix it on the server (git checkout -- <file>), then publish again.\n' >&2
        exit 1
    fi
    git pull --ff-only origin "$branch"
    # A dropped upload leaves the 41MB partial behind, and each run stages under a new timestamp.
    find /tmp -maxdepth 1 -name 'bidar-release-*' -mtime +1 -exec rm -rf {} + 2>/dev/null || true
    mkdir -p "$releases" "$stage"
    printf 'Server at %s, staging in %s\n' "$(git rev-parse --short HEAD)" "$stage"
    ;;
post)
    # One build can arrive as two artifacts — the frozen exe and the installer wrapped around a
    # payload — so the upload is a directory, not a filename: every artifact in it is checked against
    # its own sidecar before anything is allowed to land.
    shopt -s nullglob
    uploads=("$stage"/*.exe "$stage"/*.zip)
    [ "${#uploads[@]}" -gt 0 ] || { printf 'Nothing was staged in %s\n' "$stage" >&2; exit 1; }
    cd "$repo"
    # Nothing lands until every upload has been checked: a build published as two artifacts where one
    # arrived truncated should leave the previous release whole rather than half-swapped.
    verified=()
    for file in "${uploads[@]}"; do
        name="$(basename "$file")"
        sidecar="$file.sha256"
        [ -f "$sidecar" ] || { printf 'Upload missing checksum: %s\n' "$sidecar" >&2; exit 1; }
        expected="$(cut -d ' ' -f 1 "$sidecar" | tr 'A-F' 'a-f' | tr -d '\r\n')"
        actual="$(sha256sum "$file" | cut -d ' ' -f 1)"
        [ "$expected" = "$actual" ] || {
            printf 'Checksum mismatch for %s\nexpected %s\nactual   %s\n' "$name" "$expected" "$actual" >&2
            exit 1
        }
        # The UI version string is compiled into the archive on Windows, so the file name is only a
        # claim: an exe exported without NEXT_PUBLIC_APP_VERSION shows an old number forever and keeps
        # telling its customers an update exists. Read the claim back out of the binary before it
        # lands. A payload zip and the installer built from it carry their own version.txt instead.
        case "$name" in
        bidar-app.*.exe | bidar-desktop-*.exe)
            if command -v python3 >/dev/null 2>&1; then
                python3 "$repo/platform/desktop/inspect-exe.py" "$file"
            else
                printf 'python3 is not installed here, the bundled UI version was NOT verified\n' >&2
            fi
            ;;
        esac
        verified+=("$file" "$sidecar" "$name")
    done
    for ((i = 0; i < ${#verified[@]}; i += 3)); do
        mv -f "${verified[i]}" "$releases/${verified[i + 2]}"
        mv -f "${verified[i + 1]}" "$releases/${verified[i + 2]}.sha256"
    done
    rmdir "$stage"
    printf 'Installed %s\n' "$(for ((i = 2; i < ${#verified[@]}; i += 3)); do printf '%s ' "${verified[i]}"; done)"
    bash platform/desktop/fetch-release.sh
    # The build runs detached behind a lock: deploy-server.sh needs minutes, and a Windows ssh
    # session that drops mid-build used to leave the deploy half-done with nothing to read back.
    lock=/tmp/bidar-deploy.lock
    exec 9>"$lock"
    flock -n 9 || { printf 'Another deploy is already running (lock: %s)\n' "$lock" >&2; exit 1; }
    log=/tmp/bidar-deploy.log
    : >"$log"
    nohup bash platform/desktop/deploy-server.sh >"$log" 2>&1 &
    pid=$!
    while kill -0 "$pid" 2>/dev/null; do sleep 5; done
    while kill -0 "$pid" 2>/dev/null; do sleep 5; done
    rc=0
    wait "$pid" || rc=$?
    if [ "$rc" -eq 0 ]; then printf 'Deploy ok:\n'; else printf 'Deploy failed (exit %s):\n' "$rc" >&2; fi
    tail -n 15 "$log"
    [ "$rc" -eq 0 ] || exit 1
    ;;
*)
    printf 'Usage: ingest-release.sh pre|post <repo> <branch> <stage> <releases>\n' >&2
    exit 2
    ;;
esac
