#!/usr/bin/env bash
# Stop hook: when Claude finishes a turn with uncommitted changes to anything that can change a
# routing answer (both engines, both verify harnesses, the contracts, cases, fixtures, baseline
# recordings, station maps, the delay model, mode config, the Python case/snapshot builders), run
# `make verify`. On failure, exit 2 so the summary goes back to
# Claude and the turn continues until it is fixed. Turns that touched none of those paths cost
# nothing. Configured in .claude/settings.json; see docs/verification.md.
set -u

input=$(cat)
# A Stop hook that already blocked once gets stop_hook_active=true: let the turn end then, so a
# failure Claude cannot fix in one go never loops.
if [ "$(printf '%s' "$input" | jq -r '.stop_hook_active // false')" = "true" ]; then
  exit 0
fi

cd "${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel)}" || exit 0

paths=(
  web/engine web/verify web/contracts
  server/src/sprinter_engine server/src/sprinter_data/verify
  data/golden data/negative data/fixtures data/stations data/baseline-recordings data/models
  config/modes.yaml
  server/src/sprinter_data/cases server/src/sprinter_data/snapshot server/src/sprinter_contracts
)
changed=$( { git diff --name-only HEAD -- "${paths[@]}"; \
             git ls-files --others --exclude-standard -- "${paths[@]}"; } 2>/dev/null | head -1)
[ -z "$changed" ] && exit 0

log=$(mktemp "${TMPDIR:-/tmp}/sprinter-verify.XXXXXX")
trap 'rm -f "$log"' EXIT
if make verify >"$log" 2>&1; then
  exit 0
fi

{
  echo "make verify failed after this turn's changes to routing inputs. Summary:"
  grep -E '^(golden|negative|baseline|cases:)|FAIL|ERROR|Error' "$log" | head -40
  echo "(full output: run make verify)"
} >&2
exit 2
