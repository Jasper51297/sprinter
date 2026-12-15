#!/usr/bin/env bash
# Smoke test of a built Sprinter image, run the way compose.yaml runs the api container:
# read-only root filesystem, uid 10001, all capabilities dropped, no-new-privileges, a tmpfs
# /tmp, 1 GiB of memory, and /data as a volume (here the image's anonymous one).
#
#   scripts/smoke-image.sh [image]     default: $IMAGE, else sprinter:local
#
# The device token is generated here, used once and thrown away; only its SHA-256 reaches the
# container, as SPRINTER_DEVICE_TOKEN_SHA256. A fresh container has no accounts.
# Checks: /healthz answers 200; / serves the PWA with a Content-Security-Policy; /api/status
# answers 401 without a session, and with the device token too (it opens only the claim);
# /api/auth/state says the first admin account can be claimed; the claim's options answer with
# the token and 401 without; a cross-origin request (Origin, or Sec-Fetch-Site: cross-site) gets
# 403; the process runs as uid 10001; the root filesystem is read-only; /data is writable; the
# worker's modules import, and the worker finds the official change-times file (decision D28).
# The container and its volume are removed afterwards.
# Needs docker, curl and python3. Runs on bash 3.2 (macOS).
set -euo pipefail

image=${1:-${IMAGE:-sprinter:local}}
origin=https://sprinter.example.org
docker image inspect "$image" >/dev/null

work=$(mktemp -d "${TMPDIR:-/tmp}/sprinter-smoke.XXXXXX")
cid=""
cleanup() {
  if [ -n "$cid" ]; then
    docker rm --force --volumes "$cid" >/dev/null 2>&1 || true
  fi
  rm -rf "$work"
}
trap cleanup EXIT

# Throwaway token; the header file keeps it out of the process list.
token=$(python3 -I -c 'import secrets; print(secrets.token_urlsafe(32))')
SPRINTER_DEVICE_TOKEN_SHA256=$(printf '%s' "$token" |
  python3 -I -c 'import hashlib, sys; print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest())')
export SPRINTER_DEVICE_TOKEN_SHA256
(umask 077 && printf 'Authorization: Bearer %s\n' "$token" >"$work/auth")
unset token

hardening=(--read-only --tmpfs /tmp:size=64m --cap-drop ALL --security-opt no-new-privileges:true
  --user 10001:10001 --memory 1g)

cid=$(docker run --detach "${hardening[@]}" \
  --env SPRINTER_DEVICE_TOKEN_SHA256 --env SPRINTER_PUBLIC_ORIGIN="$origin" \
  --publish 127.0.0.1::8000 "$image")
port=$(docker port "$cid" 8000/tcp | head -1 | sed 's/.*://')
base="http://127.0.0.1:$port"
echo "smoke-image: $image as container ${cid:0:12} on $base"

failures=0
check() {
  if [ "$2" = "$3" ]; then
    echo "  ok    $1"
  else
    echo "  FAIL  $1 (expected $2, got $3)"
    failures=$((failures + 1))
  fi
}
status_of() {
  curl --silent --output /dev/null --write-out '%{http_code}' --max-time 10 "$@" || true
}

for _ in $(seq 1 90); do
  if [ "$(status_of "$base/healthz")" = 200 ]; then
    break
  fi
  if [ "$(docker inspect --format '{{.State.Running}}' "$cid")" != true ]; then
    break
  fi
  sleep 1
done

check "GET /healthz" 200 "$(status_of "$base/healthz")"

curl --silent --max-time 10 --dump-header "$work/root.headers" --output "$work/root.html" "$base/" || true
check "GET / serves the PWA" yes "$(grep -qi '<div id="root"' "$work/root.html" && echo yes || echo no)"
check "GET / sends a Content-Security-Policy" yes \
  "$(grep -qi '^content-security-policy:' "$work/root.headers" && echo yes || echo no)"

check "GET /api/status without a session" 401 "$(status_of "$base/api/status")"
check "GET /api/status with the device token" 401 \
  "$(status_of --header @"$work/auth" "$base/api/status")"
code=$(curl --silent --max-time 10 --output "$work/state.json" --write-out '%{http_code}' \
  "$base/api/auth/state" || true)
check "GET /api/auth/state" 200 "$code"
check "the first admin account can be claimed" True "$(python3 -I -c '
import json, sys
try:
    print(json.load(open(sys.argv[1]))["claimable"])
except Exception as exc:
    print(type(exc).__name__)
' "$work/state.json")"
claim=(--request POST --header 'Content-Type: application/json'
  --data '{"username":"smoke","acceptPrivacy":true}')
check "POST /api/auth/claim/options without the token" 401 \
  "$(status_of "${claim[@]}" "$base/api/auth/claim/options")"
check "POST /api/auth/claim/options with the token" 200 \
  "$(status_of "${claim[@]}" --header @"$work/auth" "$base/api/auth/claim/options")"
check "GET /api/auth/state from another origin" 403 \
  "$(status_of --header 'Origin: https://cross-site.example' "$base/api/auth/state")"
check "GET /api/auth/state marked cross-site" 403 \
  "$(status_of --header 'Sec-Fetch-Site: cross-site' "$base/api/auth/state")"

check "runs as uid 10001" 10001 "$(docker exec "$cid" id -u 2>&1 || true)"
check "root filesystem is read-only" refused \
  "$(docker exec "$cid" sh -c 'touch /app/smoke 2>/dev/null && echo written || echo refused')"
check "/data is writable" yes \
  "$(docker exec "$cid" sh -c 'touch /data/.smoke && rm /data/.smoke && echo yes || echo no')"
check "worker modules import" ok "$(docker run --rm --network none "${hardening[@]}" "$image" \
  python -c 'import sprinter_worker.main; print("ok")' 2>&1 | tail -1)"
check "the worker finds NS's change times" ok "$(docker run --rm --network none "${hardening[@]}" \
  "$image" python -c 'from sprinter_data.settings import load_settings
from sprinter_worker.jobs import official_change_times
print("ok" if official_change_times(load_settings().paths) else "missing")' 2>&1 | tail -1)"

if [ "$failures" -gt 0 ]; then
  echo "smoke-image: $failures check(s) failed; the container's log:"
  docker logs "$cid" 2>&1 | tail -40
  exit 1
fi
echo "smoke-image: all checks passed"
