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

# One service per invocation. Four of the five combined `build api web` runs on the VPS stalled
# inside BuildKit at "[web internal] load metadata for docker.io/library/node:20-bookworm-slim" —
# the api half finished, the web half sat at 0% CPU with no open socket until the client was
# killed; the fifth run passed the same step in twenty seconds. Building web alone clears that
# step in seconds, and a build that only ever touches one service cannot show that pattern.
# (The classic engine builder is not an alternative: it refuses this Dockerfile's
# `COPY --chown=app:app`, because node:20-bookworm-slim has no `app` user.)
docker compose build api
docker compose build web
# Same one-service-per-invocation rule for the connectors: `up -d` alone would recreate them from
# whatever image is already on the box, so a connector change would look deployed while the old
# code kept running. Unchanged sources are a cached no-op.
docker compose build wa-connector
docker compose build divar-connector
docker compose build bale-connector
# The worker runs `python -m app.workers.runner` from the api image, so api code changes
# only take effect there once it is recreated too.
# All app services, not just api/web/worker: the three connectors ship in this repo too, and
# leaving them out means their containers keep running old code until somebody runs a manual
# `up -d` — which is also the only thing that changes a container id and therefore needs the
# WhatsApp egress re-pin below.
docker compose up -d --no-deps api web worker wa-connector divar-connector bale-connector
# db/redis carry the same logging cap as the app services; naming them here applies it without
# an extra restart, because compose leaves a container alone when nothing about it changed.
docker compose up -d --no-deps db redis

# The WhatsApp connector's VPN egress is pinned to its container id and bridge address: one nft
# source-mark rule plus six WhatsApp host entries injected into that container's hosts file. A
# recreate invalidates both, and until wa-exit-sync.timer fires again (up to five minutes) the
# socket dies with "Opening handshake has timed out" while every generic egress probe still passes.
if [ -f /etc/systemd/system/wa-exit-sync.service ]; then
    systemctl start wa-exit-sync.service \
        && printf 'wa egress re-pinned\n' \
        || printf 'WARN wa egress re-pin failed — run: systemctl start wa-exit-sync\n' >&2
fi
