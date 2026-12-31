#!/usr/bin/env bash
# Dedicated Compose project. Never use deployment secrets, a real binding or an existing volume.
set -euo pipefail
cd "$(dirname "$0")/.."
unset DOTLINK_PUBLIC_URL DOTLINK_MASTER_KEY DOTLINK_SETUP_KEY DOTLINK_VOLUME
export DOTLINK_ADMIN_KEY="$(openssl rand -hex 24)"
export DOTLINK_LOCAL_PORT=18767
project="dotlinktest$(openssl rand -hex 10)"
dc() { docker compose --env-file /dev/null -p "$project" -f compose.yaml "$@"; }
trap 'dc down -v' EXIT
dc config --quiet
dc --profile tunnel config --quiet
dc up --build -d --wait --wait-timeout 150
base="http://127.0.0.1:$DOTLINK_LOCAL_PORT"
http() { curl -fsS -H "Origin: $base" "$@"; }
http "$base/health" | grep -q '"ok":true'
http "$base/login" | grep -q 'name="key"'
dc run --rm --no-deps dotlink backup | grep -q '.dlb'
dc up --force-recreate -d --wait --wait-timeout 150
test "$(http -o /dev/null -w '%{http_code}' --data "key=$DOTLINK_ADMIN_KEY" "$base/login")" = 303
dc run --rm --no-deps dotlink doctor | grep -q '"mount_checked": true'
