#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
VERSION="D$(git rev-list --count HEAD)"
export NEXT_PUBLIC_APP_VERSION="$VERSION"
export NEXT_PUBLIC_SERVER_IDENTITY="$(git rev-list --count HEAD)-$(git rev-parse --short HEAD)"
printf 'Deploying Bidar %s (server build %s)\n' "$VERSION" "$NEXT_PUBLIC_SERVER_IDENTITY"

# The web image builds from the platform/web context, which has no .git, so the two numbers have to
# come in as build args: SERVER_IDENTITY labels the hosted footer, and VERSION (gitignored, written
# here) is only the fallback for the desktop payload UI that build-payload.sh exports from this
# checkout. Without them a bare `docker compose build web` shows "نسخهٔ سرور" and nothing else.
if [ "$(cat platform/web/VERSION 2>/dev/null)" != "$VERSION" ]; then
    printf '%s' "$VERSION" > platform/web/VERSION
    printf 'platform/web/VERSION -> %s\n' "$VERSION"
fi

docker compose build api web
# The worker runs `python -m app.workers.runner` from the api image, so api code changes
# only take effect there once it is recreated too.
docker compose up -d --no-deps api web worker
