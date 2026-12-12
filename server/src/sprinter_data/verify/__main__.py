"""``make verify``: resolved golden and negative cases and the NS baseline replay, through the
Python engine.

    python -m sprinter_data.verify --cases FILE --snapshots DIR [--recordings DIR]
                                   [--stations DIR] [--delay-model FILE]

Exits with 1 when any case is not PASS (``run.exit_code``); baseline differences are reported
but do not change the exit code.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sprinter_contracts.baseline import BaselineRecording
from sprinter_contracts.cases import ResolvedCaseSet
from sprinter_engine.engine import SprinterEngine, create_engine
from sprinter_engine.risk import create_risk_model
from sprinter_engine.time_ams import format_local_time
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.types import TimetableSnapshot

from .baseline import BaselineComparison, compare_recording, format_baseline
from .load import load_delay_model, load_snapshot, load_station_artefacts
from .run import exit_code, format_report, run_verification

REPO_ROOT = Path(__file__).resolve().parents[4]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--snapshots", type=Path, required=True)
    parser.add_argument("--recordings", type=Path)
    parser.add_argument("--stations", type=Path, default=REPO_ROOT / "data/stations")
    parser.add_argument(
        "--delay-model", type=Path, default=REPO_ROOT / "data/models/delay-model.json"
    )
    args = parser.parse_args(argv)

    cases = ResolvedCaseSet.model_validate_json(args.cases.read_text(encoding="utf-8"))
    snapshots: dict[str, TimetableSnapshot] = {}
    for fixture in dict.fromkeys(c.fixture for c in cases.cases):
        snapshots[fixture] = load_snapshot(args.snapshots / fixture)
    stations = load_station_artefacts(args.stations)
    delay_model = load_delay_model(args.delay_model)
    engines: dict[str, SprinterEngine] = {}

    def engine_for(snapshot: TimetableSnapshot) -> SprinterEngine:
        engine = engines.get(snapshot.id)
        if engine is None:
            engine = create_engine(
                snapshot,
                create_transfer_models(snapshot, stations),
                create_risk_model(snapshot, delay_model),
            )
            engines[snapshot.id] = engine
        return engine

    results = run_verification(cases, snapshots, engine_for)

    comparisons: list[BaselineComparison] = []
    recordings = args.recordings
    files = sorted(recordings.glob("*.json")) if recordings and recordings.exists() else []
    for file in files:
        rec = BaselineRecording.model_validate_json(file.read_text(encoding="utf-8"))
        snapshot = snapshots.get(rec.fixture)
        if snapshot is None:
            snapshot = load_snapshot(args.snapshots / rec.fixture)
            snapshots[rec.fixture] = snapshot
        comparisons.append(compare_recording(file.name, rec, snapshot, engine_for(snapshot)))

    print(format_report(results))
    print(format_baseline(comparisons, format_local_time))
    geometry = (
        "heuristic only (no data/stations)"
        if not stations
        else f"{len(stations)} station artefacts"
    )
    risk = (
        "unknown (no delay model)"
        if delay_model is None
        else f"delay model from {delay_model.source}"
    )
    print(f"models   station geometry: {geometry}; risk: {risk}")
    return exit_code(results)


if __name__ == "__main__":
    sys.exit(main())
