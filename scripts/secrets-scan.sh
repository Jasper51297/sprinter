#!/usr/bin/env bash
# Secret scan of the git history with gitleaks (pinned image: scripts/tools.Dockerfile).
#
#   scripts/secrets-scan.sh          every commit reachable from any ref (the full history)
#   scripts/secrets-scan.sh A..B     the commits in A..B (CI: the commits of a push or a PR)
#
# gitleaks reads the git object store only, mounted read-only, with no network. The working
# tree, which holds .env, is never mounted. When the base of A..B is not a commit in the
# repository (all zeros for a new ref, or history rewritten by a force push), the full history is
# scanned instead. Rules: .gitleaks.toml (the default rules plus justified allowlists). Findings
# are redacted in the log and in the JSON report (gitleaks.json in $REPORT_DIR). Exit status 1
# when there is a finding.
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

range=${1:-}
gitdir=$(git -C "$REPO_ROOT" rev-parse --path-format=absolute --git-common-dir)
log_opts=()
if [ -n "$range" ]; then
  if ! [[ $range =~ ^[0-9a-f]{7,40}\.\.[0-9a-f]{7,40}$ ]]; then
    echo "secrets-scan: expected <base-sha>..<head-sha>, got something else" >&2
    exit 2
  fi
  base=${range%%..*}
  if [[ $base =~ ^0+$ ]] || ! git -C "$REPO_ROOT" cat-file -e "${base}^{commit}" 2>/dev/null; then
    echo "secrets-scan: base commit not in this clone; scanning the full history"
  else
    log_opts=(--log-opts "$range")
  fi
fi
if [ ${#log_opts[@]} -eq 0 ]; then
  echo "secrets-scan: full history (all refs)"
else
  echo "secrets-scan: commits $range"
fi

reports=$(report_dir)
# git refuses a repository owned by another uid unless it is marked safe; GIT_CONFIG_* is
# command-line configuration, which git honours for safe.directory.
tool_run --network none \
  --env GIT_CONFIG_COUNT=1 --env GIT_CONFIG_KEY_0=safe.directory --env GIT_CONFIG_VALUE_0='*' \
  --volume "$gitdir:/repo.git:ro" \
  --volume "$REPO_ROOT/.gitleaks.toml:/config/gitleaks.toml:ro" \
  --volume "$reports:/out" \
  "$(tool_image gitleaks)" \
  git /repo.git ${log_opts[@]+"${log_opts[@]}"} --config /config/gitleaks.toml \
  --redact --no-banner --verbose --report-format json --report-path /out/gitleaks.json
echo "secrets-scan: no leaks found (report: $reports/gitleaks.json)"
