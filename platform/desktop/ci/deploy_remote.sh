#!/usr/bin/env bash
# Runs locally on the production VPS from platform/desktop/ci/bidar_release.py via deploy_local.py.
# Arguments: APP_DIR STAGE EXE_NAME VERSION COMMIT_SHA EXPECTED_SHA PR_NUMBER RUN_KEY
set -Eeuo pipefail

APP_DIR="${1:?missing APP_DIR}"
STAGE="${2:?missing STAGE}"
EXE_NAME="${3:?missing EXE_NAME}"
VERSION="${4:?missing VERSION}"
COMMIT_SHA="${5:?missing COMMIT_SHA}"
EXPECTED_SHA="${6:?missing EXPECTED_SHA}"
PR_NUMBER="${7:?missing PR_NUMBER}"
RUN_KEY="${8:?missing RUN_KEY}"
HEALTH_URL="${BIDAR_HEALTH_URL:-http://127.0.0.1:8000/api/health}"

fail() {
    printf '!! %s\n' "$*" >&2
    exit 1
}

case "$APP_DIR" in
    /*) ;;
    *) fail "APP_DIR must be absolute" ;;
esac
case "$APP_DIR" in
    *..*|*" "*|*$'\t'*|*$'\n'*) fail "APP_DIR contains forbidden characters" ;;
esac
case "$STAGE" in
    /tmp/bidar-release-*) ;;
    *) fail "unexpected staging path" ;;
esac
case "$STAGE" in
    *..*|*" "*) fail "invalid staging path" ;;
esac
[[ "$VERSION" =~ ^D[0-9]+$ ]] || fail "invalid version: $VERSION"
[[ "$COMMIT_SHA" =~ ^[0-9a-f]{40}$ ]] || fail "invalid commit SHA"
[[ "$EXPECTED_SHA" =~ ^[0-9a-f]{64}$ ]] || fail "invalid expected SHA-256"
[[ "$PR_NUMBER" =~ ^[0-9]+$ ]] || fail "invalid PR number"
[[ "$RUN_KEY" =~ ^[A-Za-z0-9._-]{1,80}$ ]] || fail "invalid run key"
EXPECTED_SHA="$(printf '%s' "$EXPECTED_SHA" | tr 'A-F' 'a-f')"
[ "$EXE_NAME" = "bidar-app.${VERSION}.exe" ] || fail "unexpected artifact name: $EXE_NAME"
[[ "$HEALTH_URL" =~ ^http://(127\.0\.0\.1|localhost):[0-9]+/api/health$ ]] || fail "invalid health URL"

STAGE_EXE="$STAGE/$EXE_NAME"
STAGE_SIDECAR="$STAGE/$EXE_NAME.sha256"
RELEASES="$APP_DIR/platform/desktop/releases"
EXE_DEST="$RELEASES/$EXE_NAME"
SIDECAR_DEST="$EXE_DEST.sha256"
TMP_EXE=""
TMP_SIDE=""

STAGE_CLEANED=0
cleanup_stage() {
    if [ "$STAGE_CLEANED" = 0 ] && [ -n "${STAGE:-}" ]; then
        rm -rf -- "$STAGE" 2>/dev/null || true
        STAGE_CLEANED=1
    fi
}

ROLLBACK_ARMED=0
DEPLOY_OK=0
ROLLBACK_RUNNING=0
PREV_HEAD=""
PREV_BRANCH=""
OLD_API_ID=""
OLD_WEB_ID=""
OLD_API_TAG=""
OLD_WEB_TAG=""
ADDED_RELEASE=0
ROLLBACK_TAG="bidar-rollback-$(printf '%s' "$RUN_KEY" | tr 'A-Z' 'a-z' | tr -c 'a-z0-9_.-' '-')"
OLD_API_TAG="iranexpedia-api:${ROLLBACK_TAG}"
OLD_WEB_TAG="iranexpedia-web:${ROLLBACK_TAG}"

wait_health() {
    local body tries=0
    while [ "$tries" -lt 90 ]; do
        if body="$(curl -fsS --max-time 5 "$HEALTH_URL" 2>/dev/null)"; then
            if printf '%s' "$body" | grep -Eq '"ok"[[:space:]]*:[[:space:]]*true' &&
               printf '%s' "$body" | grep -Eq '"read_only"[[:space:]]*:[[:space:]]*false'; then
                return 0
            fi
        fi
        tries=$((tries + 1))
        sleep 2
    done
    return 1
}

rollback() {
    trap - EXIT
    set +e
    ROLLBACK_RUNNING=1
    printf '!! Deployment %s failed; restoring previous release %s...\n' "$VERSION" "${PREV_HEAD:-unknown}" >&2

    if [ "$ADDED_RELEASE" = 1 ]; then
        qdir="$APP_DIR/.build/ci-rollback/${VERSION}-${RUN_KEY}-$(date +%s)"
        mkdir -p -- "$qdir" 2>/dev/null
        [ -f "$EXE_DEST" ] && mv -f -- "$EXE_DEST" "$qdir/$EXE_NAME"
        [ -f "$SIDECAR_DEST" ] && mv -f -- "$SIDECAR_DEST" "$qdir/$EXE_NAME.sha256"
        printf 'Moved failed release artifact to %s\n' "$qdir" >&2
    fi
    [ -n "$TMP_EXE" ] && rm -f -- "$TMP_EXE"
    [ -n "$TMP_SIDE" ] && rm -f -- "$TMP_SIDE"

    if [ -n "$PREV_BRANCH" ]; then
        git checkout -f "$PREV_BRANCH" >/dev/null 2>&1 || \
            git checkout --detach "$PREV_HEAD" >/dev/null 2>&1 || true
    else
        git checkout --detach "$PREV_HEAD" >/dev/null 2>&1 || true
    fi
    if [ "$(git rev-parse HEAD 2>/dev/null || true)" != "$PREV_HEAD" ]; then
        git checkout --detach "$PREV_HEAD" >/dev/null 2>&1 || true
    fi
    if [ "$(git rev-parse HEAD 2>/dev/null || true)" = "$PREV_HEAD" ]; then
        printf 'Restored server checkout to %s\n' "$PREV_HEAD" >&2
    else
        printf '!! Could not restore server checkout to %s (HEAD=%s)\n' \
            "$PREV_HEAD" "$(git rev-parse HEAD 2>/dev/null || echo unknown)" >&2
    fi

    restored_api=0
    restored_web=0
    if [ -n "$OLD_API_ID" ] && docker image inspect "$OLD_API_TAG" >/dev/null 2>&1; then
        docker tag "$OLD_API_TAG" iranexpedia-api:latest && restored_api=1
    elif [ -n "$OLD_API_ID" ] && docker image inspect "$OLD_API_ID" >/dev/null 2>&1; then
        docker tag "$OLD_API_ID" iranexpedia-api:latest && restored_api=1
    fi
    if [ -n "$OLD_WEB_ID" ] && docker image inspect "$OLD_WEB_TAG" >/dev/null 2>&1; then
        docker tag "$OLD_WEB_TAG" iranexpedia-web:latest && restored_web=1
    elif [ -n "$OLD_WEB_ID" ] && docker image inspect "$OLD_WEB_ID" >/dev/null 2>&1; then
        docker tag "$OLD_WEB_ID" iranexpedia-web:latest && restored_web=1
    fi

    if [ "$restored_api" = 1 ] && [ "$restored_web" = 1 ]; then
        docker compose up -d --no-deps --force-recreate api web
    elif [ "$restored_api" = 1 ] || [ "$restored_web" = 1 ]; then
        docker compose up -d --no-deps api web
    else
        printf '!! No snapshot images available; rebuilding previous commit with deploy-server.sh\n' >&2
        bash platform/desktop/deploy-server.sh
    fi

    if bash platform/desktop/fetch-release.sh; then
        printf 'Previous releases still verify after rollback.\n' >&2
    else
        printf '!! Previous releases failed verification during rollback.\n' >&2
    fi
    if wait_health; then
        printf 'Rollback health check passed at %s.\n' "$(git rev-parse --short HEAD 2>/dev/null || echo unknown)" >&2
    else
        printf '!! Rollback health check FAILED; operator attention required.\n' >&2
    fi
    cleanup_stage
    exit 1
}

on_exit() {
    local code=$?
    trap - EXIT
    if [ "$ROLLBACK_ARMED" = 1 ] && [ "$DEPLOY_OK" != 1 ] && [ "$ROLLBACK_RUNNING" = 0 ]; then
        rollback
    fi
    cleanup_stage
    exit "$code"
}
trap on_exit EXIT

[ -f "$STAGE_EXE" ] || fail "staged executable missing"
[ -f "$STAGE_SIDECAR" ] || fail "staged checksum sidecar missing"
STAGE_ACTUAL="$(sha256sum "$STAGE_EXE" | awk '{print $1}')"
STAGE_SIDECAR_SHA="$(cut -d ' ' -f 1 "$STAGE_SIDECAR" | tr 'A-F' 'a-f' | tr -d '\r\n')"
[ "$STAGE_ACTUAL" = "$EXPECTED_SHA" ] || fail "staged executable checksum mismatch"
[ "$STAGE_SIDECAR_SHA" = "$EXPECTED_SHA" ] || fail "staged sidecar checksum mismatch"

cd "$APP_DIR"
[ -z "$(git status --porcelain)" ] || fail "server checkout has uncommitted changes"
[ -d "$RELEASES" ] || fail "releases directory missing: $RELEASES"

PREV_HEAD="$(git rev-parse HEAD)"
PREV_BRANCH="$(git symbolic-ref -q --short HEAD || true)"
OLD_API_ID="$(docker image inspect -f '{{.Id}}' iranexpedia-api:latest 2>/dev/null || true)"
OLD_WEB_ID="$(docker image inspect -f '{{.Id}}' iranexpedia-web:latest 2>/dev/null || true)"
if [ -n "$OLD_API_ID" ]; then
    docker tag "$OLD_API_ID" "$OLD_API_TAG"
fi
if [ -n "$OLD_WEB_ID" ]; then
    docker tag "$OLD_WEB_ID" "$OLD_WEB_TAG"
fi
ROLLBACK_ARMED=1

git fetch --no-tags origin "+refs/pull/${PR_NUMBER}/head:refs/remotes/origin/ci-pr-${PR_NUMBER}"
if ! git cat-file -e "${COMMIT_SHA}^{commit}" 2>/dev/null; then
    git fetch --no-tags origin "$COMMIT_SHA" || true
fi
git cat-file -e "${COMMIT_SHA}^{commit}" || fail "commit $COMMIT_SHA is not available on the server"
git checkout --detach "$COMMIT_SHA"
[ "$(git rev-parse HEAD)" = "$COMMIT_SHA" ] || fail "server HEAD does not match tested commit"
ACTUAL_VERSION="D$(git rev-list --count HEAD)"
[ "$ACTUAL_VERSION" = "$VERSION" ] || fail "version mismatch on server: $ACTUAL_VERSION != $VERSION"

if [ -e "$EXE_DEST" ] || [ -e "$SIDECAR_DEST" ]; then
    [ -f "$EXE_DEST" ] && [ -f "$SIDECAR_DEST" ] || fail "partial existing release for $VERSION"
    EXISTING_SHA="$(sha256sum "$EXE_DEST" | awk '{print $1}')"
    EXISTING_SIDE="$(cut -d ' ' -f 1 "$SIDECAR_DEST" | tr 'A-F' 'a-f' | tr -d '\r\n')"
    [ "$EXISTING_SHA" = "$EXISTING_SIDE" ] || fail "existing release checksum sidecar is corrupt"
    [ "$EXISTING_SHA" = "$EXPECTED_SHA" ] || \
        fail "release $EXE_NAME already exists with a different checksum; refusing to overwrite"
    printf 'Release %s already present with identical checksum; preserving it.\n' "$EXE_NAME"
else
    TMP_SIDE="$RELEASES/.${EXE_NAME}.sha256.tmp.$$"
    TMP_EXE="$RELEASES/.${EXE_NAME}.tmp.$$"
    cp -- "$STAGE_SIDECAR" "$TMP_SIDE"
    cp -- "$STAGE_EXE" "$TMP_EXE"
    chmod 0644 "$TMP_SIDE" "$TMP_EXE"
    [ "$(sha256sum "$TMP_EXE" | awk '{print $1}')" = "$EXPECTED_SHA" ] || \
        fail "copied executable checksum mismatch"
    mv -f -- "$TMP_SIDE" "$SIDECAR_DEST"
    TMP_SIDE=""
    ADDED_RELEASE=1
    mv -f -- "$TMP_EXE" "$EXE_DEST"
    TMP_EXE=""
    printf 'Placed %s atomically into %s\n' "$EXE_NAME" "$RELEASES"
fi

bash platform/desktop/fetch-release.sh
bash platform/desktop/deploy-server.sh
wait_health || fail "deployed API did not become healthy at $HEALTH_URL"

DEPLOY_OK=1
ROLLBACK_ARMED=0
# The rollback tags are only needed if deployment failed; remove the extra tags now.
docker image rm "$OLD_API_TAG" >/dev/null 2>&1 || true
docker image rm "$OLD_WEB_TAG" >/dev/null 2>&1 || true
printf 'PASS deploy: Bidar %s commit %s is running and healthy on the VPS.\n' "$VERSION" "$COMMIT_SHA"
