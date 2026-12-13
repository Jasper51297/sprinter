"""Your golden cases' observed outcomes as an outcome import file (decision M8).

    python -m sprinter_data.calibration.golden --cases FILE --snapshots DIR --out FILE
                                               [--stations DIR]

Reads the resolved cases (``make cases`` writes them) and, for every golden case with an
``observed`` section, builds an ``OutcomeRecord`` the way the app logs one:

- the transfer as the case resolved it in its fixture timetable (station, platforms, trips);
- ``predicted``: the uncalibrated personal model of the case's profile (default parameters)
  for that pair, and the available time between the two trains;
- ``outcome`` and ``spare_s`` from ``observed`` (negative seconds: missed by);
- ``at`` and ``inbound_arrival``: the arrival's local clock time on ``observed.on`` (the day
  you did it), or the case's own arrival without a date;
- id ``golden-<case id>``, so importing the file again adds nothing.

The result is an ``OutcomeExport`` for History's Import JSON. A case whose fixture snapshot is
missing, or whose transfer the model has no path for, is reported and left out.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from sprinter_contracts.cases import ResolvedCase, ResolvedCaseSet
from sprinter_contracts.outcome import OutcomeExport, OutcomeRecord
from sprinter_contracts.station import StationArtefact
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.transfer import TransferModels, create_transfer_models
from sprinter_engine.types import TimetableSnapshot, TransferContext

from ..verify.load import load_snapshot, load_station_artefacts

AMS = ZoneInfo("Europe/Amsterdam")
REPO_ROOT = Path(__file__).resolve().parents[4]
APP_VERSION = "sprinter golden cases"


def observed_at(case: ResolvedCase) -> int:
    """The arrival's local clock time on the day you did it (the case's arrival without one)."""
    arrival = case.transfer.arrive.time
    if case.observed is None or case.observed.on is None:
        return arrival
    local = datetime.fromtimestamp(arrival, AMS)
    on = case.observed.on
    return int(local.replace(year=on.year, month=on.month, day=on.day).timestamp())


def golden_record(
    case: ResolvedCase, snapshot: TimetableSnapshot, models: TransferModels
) -> OutcomeRecord | None:
    """The outcome a golden case observed, or None when it has none or no model path."""
    if case.observed is None or case.query is None:
        return None
    t = case.transfer
    platforms = {p.id: i for i, p in enumerate(snapshot.platforms)}
    trips = {tr.id: i for i, tr in enumerate(snapshot.trips)}
    complexes = {c.id: i for i, c in enumerate(snapshot.complexes)}
    frm = platforms.get(t.arrive.platform_id)
    to = platforms.get(t.depart.platform_id)
    cx = complexes.get(t.complex_id)
    if frm is None or to is None or cx is None:
        return None
    estimate = models.aggressive.estimate(
        TransferContext(
            complex_idx=cx,
            from_platform_idx=frm,
            to_platform_idx=to,
            profile=DEFAULT_PROFILES[str(case.query.profile)],
            at=t.arrive.time,
            inbound_trip_idx=trips.get(t.arrive.trip_id, -1),
            onward_trip_idx=trips.get(t.depart.trip_id, -1),
        )
    )
    if estimate is None:
        return None
    b = estimate.breakdown
    at = observed_at(case)
    return OutcomeRecord.model_validate(
        {
            "id": f"golden-{case.id}",
            "at": at,
            "transfer": {
                "complex_id": t.complex_id,
                "from_platform_id": t.arrive.platform_id,
                "to_platform_id": t.depart.platform_id,
                "inbound_trip_id": t.arrive.trip_id,
                "onward_trip_id": t.depart.trip_id,
                "service_date": case.service_date,
                "inbound_arrival": at,
            },
            "profile_id": str(case.query.profile),
            "predicted": {
                "needed_s": estimate.seconds,
                "available_s": float(t.depart.time - t.arrive.time),
                "breakdown": {
                    "alight": b.alight,
                    "on_platform": b.on_platform,
                    "horizontal": b.horizontal,
                    "vertical": b.vertical,
                    "gates": b.gates,
                    "door_lead": b.door_lead,
                    "reserve": b.reserve,
                    "calibration": b.calibration,
                },
            },
            "outcome": str(case.observed.outcome),
            "spare_s": case.observed.spare_s,
            "live": None,
        }
    )


def golden_export(
    cases: ResolvedCaseSet,
    snapshots: Mapping[str, TimetableSnapshot],
    stations: Mapping[str, StationArtefact],
    exported_at: int,
) -> tuple[OutcomeExport, list[tuple[str, str]]]:
    """The import file, and the observed cases left out with the reason."""
    records: list[OutcomeRecord] = []
    left_out: list[tuple[str, str]] = []
    models: dict[str, TransferModels] = {}
    for case in cases.cases:
        if case.kind != "golden" or case.observed is None:
            continue
        snapshot = snapshots.get(case.fixture)
        if snapshot is None:
            left_out.append((case.id, f"fixture snapshot {case.fixture} not loaded"))
            continue
        if case.fixture not in models:
            models[case.fixture] = create_transfer_models(snapshot, stations)
        record = golden_record(case, snapshot, models[case.fixture])
        if record is None:
            left_out.append((case.id, "no model path for its transfer"))
        else:
            records.append(record)
    export = OutcomeExport(exported_at=exported_at, app_version=APP_VERSION, records=records)
    return export, left_out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--snapshots", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--stations", type=Path, default=REPO_ROOT / "data/stations")
    args = parser.parse_args(argv)
    cases = ResolvedCaseSet.model_validate_json(args.cases.read_text(encoding="utf-8"))
    observed = [c for c in cases.cases if c.kind == "golden" and c.observed is not None]
    snapshots = {
        f: load_snapshot(args.snapshots / f)
        for f in dict.fromkeys(c.fixture for c in observed)
        if (args.snapshots / f).is_dir()
    }
    export, left_out = golden_export(
        cases, snapshots, load_station_artefacts(args.stations), int(datetime.now(UTC).timestamp())
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(export.model_dump_json(indent=2) + "\n", encoding="utf-8")
    print(f"golden outcomes: {len(export.records)} written to {args.out}")
    for case_id, reason in left_out:
        print(f"  left out {case_id}: {reason}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
