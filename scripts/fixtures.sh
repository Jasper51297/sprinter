#!/usr/bin/env bash
# The frozen timetable fixtures (data/fixtures/timetables/README.md): cut from the downloaded
# GTFS-NL zip with sprinter_data.gtfs.subset. `make fixtures` runs this.
#
# The paths come from the environment, so no value passes through a shell command line; a
# relative path is taken from the repository root:
#   FIXTURE_FEED_DIR  the directory that holds NL-20261211/ (default data/raw/gtfs-nl)
#   FIXTURE_OUT_DIR   where the fixture directories are written (default data/fixtures/timetables)
#   FIXTURE_WORK_DIR  scratch space for extraction (default data/raw)
set -euo pipefail
# shellcheck source=scripts/lib.sh
source "$(dirname "$0")/lib.sh"

absolute() {
  case $1 in
    /*) printf '%s\n' "$1" ;;
    *) printf '%s/%s\n' "$REPO_ROOT" "$1" ;;
  esac
}

feed="$(absolute "${FIXTURE_FEED_DIR:-data/raw/gtfs-nl}")/NL-20261211/NL-20261211.gtfs.zip"
out=$(absolute "${FIXTURE_OUT_DIR:-data/fixtures/timetables}")
work=$(absolute "${FIXTURE_WORK_DIR:-data/raw}")
if [ ! -f "$feed" ]; then
  echo "download the source feed first (see data/fixtures/timetables/README.md)" >&2
  exit 1
fi
mkdir -p "$work"
cd "$REPO_ROOT/server"

subset() { # fixture, service dates, route types, then further arguments of the subset tool
  local fixture=$1 dates=$2 types=$3
  shift 3
  uv run python -m sprinter_data.gtfs.subset --source="$feed" --workdir="$work" \
    --out-dir="$out/$fixture" --dates="$dates" --route-types="$types" "$@"
}
subset tt2026_20261211 20261211,20261212 1,2
subset tt2027_20261214 20261214,20261215 1,2
subset tt2027_20261214_tram 20261214,20261215 0,1,2
# Buses only where a route stops inside the Utrecht box (Utrecht Centraal, Nieuwegein, Zeist) or
# the Rotterdam box (Rotterdam Centraal, Zuidplein, Capelsebrug): south,west,north,east.
subset tt2027_20261214_bus 20261214,20261215 0,1,2,3 --box-route-types=3 \
  --box=52.027,5.077,52.092,5.252 --box=51.885,4.464,51.926,4.560
