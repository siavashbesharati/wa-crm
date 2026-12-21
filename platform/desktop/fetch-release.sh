#!/usr/bin/env bash
# Pull the newest Windows exe from GitHub Releases into this server's public releases directory.
#
# Direction matters: the server fetches with a read-only token, so nothing that happens on GitHub
# (a compromised workflow, a stolen GITHUB_TOKEN, anyone with repo write) can put a binary on this
# box. The reverse — CI ssh-ing an exe in — would hand every repo collaborator the ability to ship
# code to every desktop customer. Do not add that step.
#
#   GH_TOKEN=<fine-grained PAT, Contents: Read-only, this repo only> platform/desktop/fetch-release.sh
#
# Token is read from the environment only. Never write it into a file here, into docker-compose.yml,
# or into /opt/server-brain.
set -euo pipefail

REPO="${BIDAR_REPO:-siavashbesharati/wa-crm}"
DEST="${BIDAR_RELEASES_DIR:-/var/lib/bidar/releases}"
KEEP="${BIDAR_RELEASES_KEEP:-5}"

say() { printf '%s\n' "$*"; }
die() { printf 'FAILED: %s\n' "$*" >&2; exit 1; }

[ -n "${GH_TOKEN:-}" ] || die "GH_TOKEN is not set (fine-grained PAT, Contents: read-only)"
command -v gh >/dev/null || die "gh CLI is required on this host"

say "repo : $REPO"
say "dest : $DEST"

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

# --latest follows GitHub's "latest" flag; build-desktop-exe.yml marks every release, so the newest
# build wins. Pattern grabs the exe and the sidecar that build.ps1 wrote next to it.
if ! gh release download --repo "$REPO" --latest --pattern 'bidar-desktop-*-win-x64-*.exe*' --dir "$STAGE"; then
    die "no release with a bidar-desktop exe (did the Actions build finish? is it published?)"
fi

mkdir -p "$DEST"
pulled=0
for f in "$STAGE"/bidar-desktop-*-win-x64-*.exe; do
    [ -f "$f" ] || continue
    base="$(basename "$f")"
    # A sidecar is only trusted if it agrees; a mismatch means the artifact changed in transit.
    if [ -f "$f.sha256" ]; then
        want="$(awk '{print $1}' "$f.sha256" | tr 'A-Z' 'a-z')"
        got="$(sha256sum "$f" | awk '{print $1}')"
        [ "$want" = "$got" ] || die "$base sha256 mismatch: expected $want got $got"
        say "verified: $base ($got)"
    else
        say "sha256  : $(sha256sum "$f" | awk '{print $1}') (no sidecar in the release)"
    fi
    [ -f "$DEST/$base" ] && die "$DEST/$base already exists — refusing to overwrite a published build"
    mv "$f" "$DEST/$base"
    [ -f "$f.sha256" ] && mv "$f.sha256" "$DEST/$base.sha256"
    pulled=$((pulled + 1))
done

[ "$pulled" -gt 0 ] || die "the latest release has no .exe asset (only zips?)"

# Rollback needs the previous file, so prune above KEEP rather than replacing everything.
ls -1t "$DEST"/bidar-desktop-*.exe 2>/dev/null | tail -n "+$((KEEP + 1))" | while read -r old; do
    say "pruning: $(basename "$old")"
    rm -f "$old" "$old.sha256"
done

say ""
say "published. download link:"
say "  https://bidar-app.ir/api/desktop/download/latest"
say "panel: /super/desktop (the API reads $DEST live — no restart needed)"
