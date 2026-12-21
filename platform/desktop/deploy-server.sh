#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"
VERSION="D$(git rev-list --count HEAD)"
export NEXT_PUBLIC_APP_VERSION="$VERSION"
printf 'Deploying Bidar %s\n' "$VERSION"
docker compose build api web
docker compose up -d --no-deps api web
