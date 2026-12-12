#!/usr/bin/env bash
# Static application security testing (SAST) of the TypeScript in web/ with Semgrep Community
# Edition (pinned image: scripts/tools.Dockerfile).
#
# Rules: every security rule (the `security` directories) of the JavaScript, TypeScript and HTML
# rule sets of github.com/semgrep/semgrep-rules at RULES_COMMIT. git fetches that commit into
# ${XDG_CACHE_HOME:-~/.cache}/sprinter/semgrep-rules; a commit hash fixes the rules' content.
# The rules are not copied into this repository: their licence (Semgrep Rules License v1.0)
# allows use for internal purposes but not redistribution. To update them, set RULES_COMMIT to
# the head of their release branch:
#   git ls-remote https://github.com/semgrep/semgrep-rules refs/heads/release
#
# Targets: the source files under web/ that git tracks (or would track), except unit and browser
# tests. Semgrep runs with no network and --metrics=off, so neither code nor results leave the
# machine. Any finding fails (exit status 1); semgrep.json in $REPORT_DIR lists them.
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

RULES_COMMIT=5f7cf67b58fc9214d48c12e7b0e6eab685caa033
RULES_REPO=https://github.com/semgrep/semgrep-rules.git

rules=${XDG_CACHE_HOME:-$HOME/.cache}/sprinter/semgrep-rules/$RULES_COMMIT
if [ "$(git -C "$rules" rev-parse HEAD 2>/dev/null || true)" != "$RULES_COMMIT" ]; then
  echo "sast-web: fetching the semgrep rules at $RULES_COMMIT"
  rm -rf "$rules"
  mkdir -p "$rules"
  git -C "$rules" init --quiet
  git -C "$rules" sparse-checkout set --no-cone '/javascript/' '/typescript/' '/html/' '/LICENSE'
  git -C "$rules" fetch --quiet --depth 1 --filter=blob:none "$RULES_REPO" "$RULES_COMMIT"
  git -C "$rules" -c advice.detachedHead=false checkout --quiet FETCH_HEAD
fi

configs=()
while IFS= read -r dir; do
  configs+=(--config "/rules/$dir")
done < <(cd "$rules" && find javascript typescript html -type d -name security | sort)

targets=()
while IFS= read -r f; do
  targets+=("${f#web/}")
done < <(git -C "$REPO_ROOT" ls-files --cached --others --exclude-standard -- \
  'web/*.ts' 'web/*.tsx' 'web/*.js' 'web/*.mjs' 'web/*.cjs' 'web/*.html' |
  grep -Ev '\.test\.tsx?$|^web/app/src/test/|^web/app/e2e/' | sort)

reports=$(report_dir)
echo "sast-web: ${#configs[@]} rule directories, ${#targets[@]} files"
tool_run --network none --env SEMGREP_ENABLE_VERSION_CHECK=0 --env SEMGREP_SEND_METRICS=off \
  --volume "$REPO_ROOT/web:/src:ro" --volume "$rules:/rules:ro" --volume "$reports:/out" \
  --workdir /src "$(tool_image semgrep)" \
  semgrep scan --metrics=off --disable-version-check --error \
  "${configs[@]}" --json-output=/out/semgrep.json "${targets[@]}"
echo "sast-web: no findings (report: $reports/semgrep.json)"
