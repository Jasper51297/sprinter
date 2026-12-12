# Shared helpers for the scripts in this directory. Source it; it is not run on its own.
# shellcheck shell=bash

# Repository root (the working tree that holds this script).
REPO_ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export REPO_ROOT

# The pinned image reference of one tool, from scripts/tools.Dockerfile (`FROM <ref> AS <tool>`).
tool_image() {
  local ref
  ref=$(awk -v tool="$1" 'toupper($1) == "FROM" && tolower($3) == "as" && $4 == tool { print $2 }' \
    "$REPO_ROOT/scripts/tools.Dockerfile")
  if [ -z "$ref" ]; then
    echo "no tool '$1' in scripts/tools.Dockerfile" >&2
    return 1
  fi
  printf '%s\n' "$ref"
}

# `docker run` with the defaults every tool container gets: removed afterwards, read-only root
# filesystem, no capabilities, no privilege escalation, the caller's uid/gid, a private /tmp as
# HOME. Callers add mounts, the network mode and the image.
tool_run() {
  docker run --rm --read-only --cap-drop ALL --security-opt no-new-privileges:true \
    --user "$(id -u):$(id -g)" --tmpfs /tmp:rw,exec,size=512m --env HOME=/tmp "$@"
}

# Directory for reports (JSON etc.): $REPORT_DIR if set (CI uploads it as an artifact), else a new
# temporary directory. Created when missing; printed by the caller.
report_dir() {
  local dir=${REPORT_DIR:-}
  if [ -z "$dir" ]; then
    dir=$(mktemp -d "${TMPDIR:-/tmp}/sprinter-reports.XXXXXX")
  fi
  mkdir -p "$dir"
  (cd "$dir" && pwd)
}
