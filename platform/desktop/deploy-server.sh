#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
VERSION="D$(git rev-list --count HEAD)"
export NEXT_PUBLIC_APP_VERSION="$VERSION"
printf 'Deploying Bidar %s\n' "$VERSION"

# The web image builds from the platform/web context, which has no .git, so next.config.ts
# falls back to platform/web/VERSION when the env var is missing. That file is generated here and
# gitignored: keeping it current is what stops a bare `docker compose build web` from stamping the
# UI with a number from some earlier release.
if [ "$(cat platform/web/VERSION 2>/dev/null)" != "$VERSION" ]; then
    printf '%s' "$VERSION" > platform/web/VERSION
    printf 'platform/web/VERSION -> %s\n' "$VERSION"
fi

docker compose build api web
# The worker runs `python -m app.workers.runner` from the api image, so api code changes
# only take effect there once it is recreated too.
docker compose up -d --no-deps api web worker
