"""The Python verification harness (sprinter_data.verify): cases, the NS baseline replay, the
report and the command line, on a small DSL network."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from network_files import write_network
from sprinter_contracts.baseline import BaselineRecording
from sprinter_contracts.cases import ResolvedCaseSet
from sprinter_data.verify.__main__ import main
from sprinter_data.verify.baseline import compare_recording, format_baseline
from sprinter_data.verify.run import (
    describe_diagnosis,
    exit_code,
    format_report,
    query_around_transfer,
    run_verification,
)
from sprinter_engine.engine import SprinterEngine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.risk import create_risk_model
from sprinter_engine.testing import network
from sprinter_engine.time_ams import format_local_time
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.types import TimetableSnapshot, TransferDiagnosis

NET = (
    network("20261214")
    .station("a", "A", ["1"])
    .station("hub", "Hub", ["5", "14"])
    .station("b", "B", ["1"])
    .station("c", "C", ["1"])
    .trip("IC 1", [("a", "1", "07:59"), ("hub", "5", "08:03"), ("c", "1", "08:30")])
    .trip("IC 2", [("c", "1", "08:00"), ("hub", "14", "08:04", "08:05"), ("b", "1", "08:40")])
    .trip("IC 3", [("hub", "14", "08:20"), ("b", "1", "08:55")])
    .build()
)
TRIPS = NET.snapshot.trips


def engine_for(snapshot: TimetableSnapshot) -> SprinterEngine:
    return SprinterEngine(
        snapshot, create_transfer_models(snapshot, NET.stations), create_risk_model(snapshot)
    )


def case(kind: str, arrive: str, depart: str, **over: Any) -> dict[str, Any]:
    ref = {"train_number": None, "platform_id": "hub-5", "time": NET.time("08:03")}
    return {
        "id": f"{kind}-case",
        "kind": kind,
        "source_file": f"{kind}/x.yaml",
        "fixture": "dsl",
        "service_date": "20261214",
        "query": {
            "from_complex_id": "stoparea:a",
            "to_complex_id": "stoparea:b",
            "depart_after": NET.time("07:55"),
            "profile": "running",
        }
        if kind == "golden"
        else None,
        "transfer": {
            "complex_id": "stoparea:hub",
            "arrive": {**ref, "trip_id": TRIPS[NET.trip_idx(arrive)].id},
            "depart": {**ref, "trip_id": TRIPS[NET.trip_idx(depart)].id},
        },
        "profiles": ["relaxed", "sprint"],
        **over,
    }


def test_golden_pass_negative_fail_and_errors_are_reported() -> None:
    cases = ResolvedCaseSet.model_validate(
        {
            "cases": [
                case("golden", "IC 1", "IC 2"),
                case("negative", "IC 1", "IC 2"),
                case("golden", "IC 1", "IC 3", id="g2", query=None),
            ],
            "errors": [{"source_file": "negative/bad.yaml", "message": "bad YAML"}],
        }
    )
    results = run_verification(cases, {"dsl": NET.snapshot}, engine_for)
    by_file = {(r.source_file, r.id): (r.status, r.detail) for r in results}
    assert by_file[("golden/x.yaml", "golden-case")] == ("PASS", "found")
    status, detail = by_file[("negative/x.yaml", "negative-case")]
    assert status == "FAIL" and detail.startswith("offered under profile(s): sprint")
    assert by_file[("golden/x.yaml", "g2")] == ("ERROR", "golden case without a query")
    assert by_file[("negative/bad.yaml", "negative/bad.yaml")] == ("ERROR", "bad YAML")
    assert exit_code(results) == 1
    report = format_report(results)
    assert report.splitlines()[0] == "golden   2 cases: 1 pass, 0 fail, 0 pending, 1 error"
    assert "  FAIL    negative/x.yaml: offered under profile(s): sprint" in report
    missing = run_verification(
        ResolvedCaseSet.model_validate(
            {"cases": [case("golden", "IC 1", "IC 2", fixture="other")], "errors": []}
        ),
        {},
        engine_for,
    )
    assert missing[0].detail == "snapshot for fixture 'other' not loaded"


def test_a_negative_case_that_is_not_offered_passes() -> None:
    relaxed_only = case("negative", "IC 1", "IC 2", profiles=["relaxed"])
    results = run_verification(
        ResolvedCaseSet.model_validate({"cases": [relaxed_only], "errors": []}),
        {"dsl": NET.snapshot},
        engine_for,
    )
    assert (results[0].status, results[0].detail) == ("PASS", "not offered under relaxed")
    assert exit_code(results) == 0


def test_queries_around_a_transfer_and_refuses_cases_that_do_not_fit() -> None:
    ok = ResolvedCaseSet.model_validate(
        {"cases": [case("negative", "IC 1", "IC 2")], "errors": []}
    ).cases[0]
    q = query_around_transfer(NET.snapshot, ok, DEFAULT_PROFILES["running"], 1)
    assert not isinstance(q, str)
    assert (q.from_, q.to, q.window_s) == ("stoparea:a", "stoparea:b", 0)
    reverse = ResolvedCaseSet.model_validate(
        {"cases": [case("negative", "IC 3", "IC 1")], "errors": []}
    ).cases[0]
    assert query_around_transfer(NET.snapshot, reverse, DEFAULT_PROFILES["running"], 1) == (
        "transfer station is not an intermediate stop of both trains"
    )
    unknown = ok.model_copy(
        update={
            "transfer": ok.transfer.model_copy(
                update={"arrive": ok.transfer.arrive.model_copy(update={"trip_id": "x"})}
            )
        }
    )
    assert query_around_transfer(NET.snapshot, unknown, DEFAULT_PROFILES["running"], 1) == (
        "transfer trips are not in the snapshot"
    )
    results = run_verification(
        ResolvedCaseSet.model_validate({"cases": [case("negative", "IC 3", "IC 1")], "errors": []}),
        {"dsl": NET.snapshot},
        engine_for,
    )
    assert results[0].status == "ERROR"


@pytest.mark.parametrize(
    ("diagnosis", "text"),
    [
        (TransferDiagnosis("trip-not-in-snapshot", trip_id="t"), "trip t is not in the snapshot"),
        (TransferDiagnosis("outside-window", detail="d"), "outside the search window: d"),
        (
            TransferDiagnosis("max-transfers", needed_transfers=5),
            "needs 5 transfers, above the limit",
        ),
        (TransferDiagnosis("no-path", detail="d"), "no legal walking path: d"),
    ],
)
def test_describes_each_diagnosis(diagnosis: TransferDiagnosis, text: str) -> None:
    assert describe_diagnosis(diagnosis) == text


def test_describes_infeasible_and_dominated_diagnoses() -> None:
    engine = engine_for(NET.snapshot)
    from sprinter_engine.types import ExpectedTransfer, Query

    q = Query("stoparea:a", "stoparea:b", NET.time("07:55"), 3600, DEFAULT_PROFILES["relaxed"], 4)
    d = engine.explain_transfer(q, ExpectedTransfer("stoparea:hub", TRIPS[0].id, TRIPS[1].id))
    assert d.kind == "infeasible"
    assert describe_diagnosis(d).startswith(
        "judged infeasible: needs 205 s, has 120 s (alight 20, platform 15.384615384615383, "
    )
    plan = engine.plan(replace_profile(q))
    it = plan.result.baseline[0]
    assert describe_diagnosis(TransferDiagnosis("dominated-by", itinerary=it)) == (
        f"dominated by an itinerary arriving {it.arrival} with {it.transfers} transfers"
    )
    floor = TransferDiagnosis("below-confidence-floor", itinerary=it, p_make=0.75, floor=0.8)
    assert describe_diagnosis(floor) == (
        f"below the confidence floor: the bet leaving {it.departure} and arriving {it.arrival} "
        "has a 0.75 chance of making it, under the profile's floor of 0.8, so it is not shown"
    )
    assert describe_diagnosis(TransferDiagnosis("saves-no-time", itinerary=it)) == (
        f"saves no time: an official itinerary leaving {it.departure} arrives {it.arrival} with "
        f"{it.transfers} transfers, so the bet is not shown"
    )


def replace_profile(q: Any) -> Any:
    from dataclasses import replace

    return replace(q, profile=DEFAULT_PROFILES["running"])


def _recording(
    itineraries: list[dict[str, Any]], frm: str = "a", to: str = "b"
) -> BaselineRecording:
    return BaselineRecording.model_validate(
        {
            "recorded_at": 0,
            "fixture": "dsl",
            "from_station": frm,
            "to_station": to,
            "query_time": NET.time("07:55"),
            "itineraries": itineraries,
        }
    )


def test_compares_ns_recordings_with_pass_1_and_reports_differences() -> None:
    engine = engine_for(NET.snapshot)
    ours = {
        "departure": NET.time("07:59"),
        "arrival": NET.time("08:55"),
        "train_numbers": ["1", "3"],
        "transfers": 1,
    }
    same = compare_recording("same.json", _recording([ours]), NET.snapshot, engine)
    assert same.agree and not same.ns_faster
    faster = dict(ours, arrival=NET.time("08:40"), train_numbers=["1", "2"])
    other = dict(
        ours,
        departure=NET.time("07:00"),
        arrival=NET.time("07:30"),
        train_numbers=["9"],
        transfers=0,
    )
    diff = compare_recording(
        "diff.json", _recording([faster, other]), NET.snapshot, engine, tolerance=0
    )
    assert not diff.agree and diff.ns_faster
    unknown = compare_recording("x.json", _recording([ours], frm="zz"), NET.snapshot, engine)
    assert unknown.detail == "station not in snapshot"
    empty = compare_recording("e.json", _recording([]), NET.snapshot, engine)
    assert empty.detail == "NS returned no itineraries"
    # The same NS answer within a tolerance of 1: it agrees, and is still a missed connection.
    within = compare_recording("within.json", _recording([faster, ours]), NET.snapshot, engine)
    assert within.agree and within.ns_faster
    text = format_baseline([same, diff, unknown, within], format_local_time)
    assert text.splitlines()[:2] == [
        "baseline 4 NS recordings: 2 agree within tolerance (at most 0 or 1 unmatched "
        "itineraries; matched by departure, arrival and number of rides), 2 differ (target: all)",
        "         over all 4: 0 where we accept a change NS refuses, 2 where NS is faster "
        "(would be a missed connection)",
    ]
    assert format_baseline([same], format_local_time).splitlines()[0] == (
        "baseline 1 NS recordings: 1 agree within tolerance (at most 1 unmatched itinerary; "
        "matched by departure, arrival and number of rides), 0 differ (target: all)"
    )
    assert "  DIFF    diff.json: NS FASTER; NS only 07:59→08:40 1>2" in text
    assert "  DIFF    x.json: station not in snapshot" in text
    assert "  CLASS   within.json: NS FASTER; NS only 07:59→08:40 1>2" in text
    assert "same.json" not in text
    assert format_baseline([], format_local_time) == (
        "baseline skipped: no NS recordings (make verify-record)"
    )


def test_the_command_line_prints_the_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snapshot_dir, stations_dir = write_network(NET, tmp_path, "dsl")
    snapshots = tmp_path / "snapshots"
    snapshot_dir.rename(snapshots / "dsl" if snapshots.mkdir() is None else snapshots)
    cases_file = tmp_path / "cases.json"
    cases_file.write_text(
        json.dumps({"cases": [case("golden", "IC 1", "IC 2")], "errors": []}), encoding="utf-8"
    )
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    rec = _recording(
        [
            {
                "departure": NET.time("07:59"),
                "arrival": NET.time("08:55"),
                "train_numbers": ["1", "3"],
                "transfers": 1,
            }
        ]
    )
    (recordings / "r.json").write_text(rec.model_dump_json(), encoding="utf-8")
    code = main(
        [
            "--cases", str(cases_file), "--snapshots", str(snapshots),
            "--recordings", str(recordings), "--stations", str(stations_dir),
            "--delay-model", str(tmp_path / "none.json"),
        ]
    )  # fmt: skip
    out = capsys.readouterr().out.splitlines()
    assert code == 0
    assert out[0] == "golden   1 cases: 1 pass, 0 fail, 0 pending, 0 error"
    assert out[2].startswith("baseline 1 NS recordings: 1 agree")
    assert out[-1] == (
        "models   station geometry: heuristic only (no data/stations); "
        "risk: unknown (no delay model)"
    )
