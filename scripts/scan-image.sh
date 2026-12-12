#!/usr/bin/env bash
# Vulnerability scan of a Sprinter image with Trivy (pinned image: scripts/tools.Dockerfile).
#
#   scripts/scan-image.sh [image]                    a local image (default: $IMAGE, else sprinter:local)
#   scripts/scan-image.sh --remote --platform P ref  an image in a registry, one platform
#
# A local image is exported with `docker save` and scanned from that archive, so Trivy needs no
# access to the Docker daemon. With --remote, Trivy pulls the image itself, with the credentials in
# TRIVY_USERNAME / TRIVY_PASSWORD when they are set. Trivy downloads its vulnerability database
# on each run into ${XDG_CACHE_HOME:-~/.cache}/sprinter/trivy.
#
# The gate: exit status 1 when there is a HIGH or CRITICAL vulnerability with a fixed version,
# that .trivyignore does not accept. Findings without a fix are listed but do not fail. The log
# shows every HIGH and CRITICAL finding; trivy-image*.json in $REPORT_DIR has all severities.
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

remote=no
platform=""
while [ $# -gt 0 ]; do
  case $1 in
    --remote) remote=yes; shift ;;
    --platform) platform=$2; shift 2 ;;
    -*) echo "scan-image: unknown option $1" >&2; exit 2 ;;
    *) break ;;
  esac
done
image=${1:-${IMAGE:-sprinter:local}}

reports=$(report_dir)
cache=${XDG_CACHE_HOME:-$HOME/.cache}/sprinter/trivy
mkdir -p "$cache"
work=$(mktemp -d "${TMPDIR:-/tmp}/sprinter-scan.XXXXXX")
trap 'rm -rf "$work"' EXIT

report=trivy-image.json
source_args=()
if [ "$remote" = yes ]; then
  [ -n "$platform" ] && report="trivy-image-${platform//\//-}.json"
  source_args=(--image-src remote "$image")
  [ -n "$platform" ] && source_args=(--platform "$platform" "${source_args[@]}")
  echo "scan-image: $image ${platform:-} (from the registry)"
else
  docker save --output "$work/image.tar" "$image"
  source_args=(--input /in/image.tar)
  echo "scan-image: $image (local, $(du -h "$work/image.tar" | cut -f1) archive)"
fi

trivy() {
  tool_run --env TRIVY_USERNAME --env TRIVY_PASSWORD \
    --volume "$work:/in:ro" --volume "$cache:/cache" --volume "$reports:/out" \
    --volume "$REPO_ROOT/.trivyignore:/config/.trivyignore:ro" \
    "$(tool_image trivy)" "$@"
}

scan=(image --cache-dir /cache --scanners "vuln,secret" --ignorefile /config/.trivyignore)
# 1. The full report (every severity) and, from it, every HIGH and CRITICAL finding in the log.
trivy "${scan[@]}" --format json --output "/out/$report" --quiet "${source_args[@]}"
echo "== HIGH and CRITICAL findings, with or without a fix"
trivy convert --format table --severity HIGH,CRITICAL "/out/$report"
# 2. The gate: the same scan (database and layers cached), only findings with a fix.
echo "== Gate: HIGH and CRITICAL findings with a fix"
if ! trivy "${scan[@]}" --skip-db-update --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 \
  --format table --quiet "${source_args[@]}"; then
  echo "scan-image: FAIL, HIGH or CRITICAL findings that have a fix (above)." >&2
  echo "Update the base image or the dependency; to accept a residual risk, see .trivyignore." >&2
  exit 1
fi
echo "scan-image: no HIGH or CRITICAL vulnerability with a fix (report: $reports/$report)"
