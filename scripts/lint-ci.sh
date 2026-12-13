#!/usr/bin/env bash
# Lint the CI and container infrastructure, each tool in its pinned image (scripts/tools.Dockerfile):
#
#   - actionlint: .github/workflows/*.yml, including shellcheck on every `run:` block;
#   - zizmor: the workflows and .github/dependabot.yml (GitHub Actions security);
#   - hadolint: every Dockerfile (.hadolint.yaml);
#   - shellcheck: every *.sh file.
#
# Files are those git tracks plus new ones it does not ignore. Each container sees only the files
# its tool checks, read-only, and has no network, except zizmor when GH_TOKEN is set: its online
# audits then also look up the pinned actions on GitHub (CI passes the job's read-only token).
# Every tool runs; the exit status is 1 if any of them failed. Runs on bash 3.2 (macOS).
set -uo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"
cd "$REPO_ROOT" || exit 1

failed=""

# Repository files matching the given pathspecs, one per line.
files() {
  git ls-files --cached --others --exclude-standard -- "$@" | sort -u
}

# Run one tool on the given files: lint <name> <image> <files...> -- <tool arguments...>
# The files are mounted read-only at the same paths under /repo, the working directory.
# An "@files" argument after -- is replaced by the file list.
lint() {
  local name=$1 image=$2
  shift 2
  local mounts=() list=() args=() f
  while [ $# -gt 0 ] && [ "$1" != "--" ]; do
    mounts+=(--volume "$REPO_ROOT/$1:/repo/$1:ro")
    list+=("$1")
    shift
  done
  shift
  for f in "$@"; do
    if [ "$f" = "@files" ]; then
      args+=("${list[@]}")
    else
      args+=("$f")
    fi
  done
  echo "== $name (${#list[@]} files)"
  local network=(--network none)
  if [ "$name" = zizmor ] && [ -n "${GH_TOKEN:-}" ]; then
    network=(--env GH_TOKEN)
  fi
  if tool_run "${network[@]}" "${mounts[@]}" --workdir /repo "$image" ${args[@]+"${args[@]}"}; then
    echo "   $name: ok"
  else
    failed="$failed $name"
  fi
}

workflows=()
while IFS= read -r f; do workflows+=("$f"); done < <(files '.github/workflows/*.yml' '.github/workflows/*.yaml')
dockerfiles=()
while IFS= read -r f; do dockerfiles+=("$f"); done < <(files 'Dockerfile' '*/Dockerfile' '*.Dockerfile')
shells=()
while IFS= read -r f; do shells+=("$f"); done < <(files '*.sh')

lint actionlint "$(tool_image actionlint)" "${workflows[@]}" -- -color=false @files

# zizmor reads GH_TOKEN itself; without it, --offline skips the audits that need GitHub.
zizmor_mode=--persona=regular
if [ -z "${GH_TOKEN:-}" ]; then
  zizmor_mode=--offline
  echo "(zizmor: GH_TOKEN is not set, so its online audits are skipped)"
fi
lint zizmor "$(tool_image zizmor)" "${workflows[@]}" .github/dependabot.yml -- \
  --no-progress "$zizmor_mode" @files

lint hadolint "$(tool_image hadolint)" "${dockerfiles[@]}" .hadolint.yaml -- \
  hadolint --config .hadolint.yaml "${dockerfiles[@]}"

lint shellcheck "$(tool_image shellcheck)" "${shells[@]}" -- --external-sources @files

if [ -n "$failed" ]; then
  echo "lint-ci: failed:$failed" >&2
  exit 1
fi
echo "lint-ci: all clean"
