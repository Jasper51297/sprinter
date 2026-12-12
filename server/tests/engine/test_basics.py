"""Time, profiles, JavaScript-number helpers, serialisation, the snapshot adapter, engine purity."""

from __future__ import annotations

import ast
import itertools
import json
from dataclasses import fields
from pathlib import Path

import pytest

from sprinter_engine.jsmath import js_round, num_str
from sprinter_engine.profiles import DEFAULT_PROFILES, PROFILE_ORDER
from sprinter_engine.serialize import (
    calibration_from_json,
    camel,
    context_from_json,
    expected_from_json,
    profile_from_json,
    query_from_json,
    to_json,
)
from sprinter_engine.time_ams import (
    LocalTime,
    amsterdam_local,
    amsterdam_offset_s,
    civil_from_days,
    days_from_civil,
    format_local_time,
    next_bucket_mark,
    time_bucket,
    weekday_of_days,
)
from sprinter_engine.types import TransferDiagnosis

ENGINE_SRC = Path(__file__).resolve().parents[2] / "src" / "sprinter_engine"


def utc(y: int, mo: int, d: int, h: int = 0, mi: int = 0) -> int:
    return days_from_civil(y, mo, d) * 86400 + h * 3600 + mi * 60


@pytest.mark.parametrize(
    "date", [(1970, 1, 1), (2000, 2, 29), (2026, 12, 14), (2100, 3, 1), (1969, 12, 31)]
)
def test_round_trips_days_and_dates(date: tuple[int, int, int]) -> None:
    assert civil_from_days(days_from_civil(*date)) == date
    assert days_from_civil(1970, 1, 1) == 0


def test_knows_the_weekday() -> None:
    assert weekday_of_days(0) == 4
    assert weekday_of_days(days_from_civil(2026, 12, 14)) == 1
    assert weekday_of_days(-1) == 3


def test_switches_on_the_last_sunday_of_march_and_october() -> None:
    assert amsterdam_offset_s(utc(2026, 3, 29, 0, 59)) == 3600
    assert amsterdam_offset_s(utc(2026, 3, 29, 1, 0)) == 7200
    assert amsterdam_offset_s(utc(2026, 10, 25, 0, 59)) == 7200
    assert amsterdam_offset_s(utc(2026, 10, 25, 1, 0)) == 3600
    assert amsterdam_offset_s(utc(2026, 12, 14, 7, 3)) == 3600
    assert amsterdam_offset_s(utc(2027, 3, 28, 1, 0)) == 7200


def test_local_wall_clock_parts_and_hhmm() -> None:
    t = utc(2026, 12, 14, 7, 3)
    assert amsterdam_local(t) == LocalTime(2026, 12, 14, 1, 8 * 3600 + 3 * 60)
    assert format_local_time(t) == "08:03"
    assert format_local_time(utc(2026, 7, 1, 22, 30)) == "00:30"


def test_time_buckets() -> None:
    assert time_bucket(utc(2026, 12, 14, 5, 29)) == "weekday-offpeak"
    assert time_bucket(utc(2026, 12, 14, 5, 30)) == "weekday-peak"
    assert time_bucket(utc(2026, 12, 14, 7, 59)) == "weekday-peak"
    assert time_bucket(utc(2026, 12, 14, 8, 0)) == "weekday-offpeak"
    assert time_bucket(utc(2026, 12, 14, 15, 0)) == "weekday-peak"
    assert time_bucket(utc(2026, 12, 14, 17, 30)) == "weekday-offpeak"
    assert time_bucket(utc(2026, 12, 12, 8, 0)) == "weekend"
    assert time_bucket(utc(2026, 12, 13, 8, 0)) == "weekend"


def test_next_bucket_mark_on_weekdays_weekends_and_dst() -> None:
    assert next_bucket_mark(utc(2026, 12, 14, 7, 0)) == utc(2026, 12, 14, 8, 0)  # 08:00 → 09:00
    assert next_bucket_mark(utc(2026, 12, 12, 8, 0)) == utc(2026, 12, 12, 23, 0)  # Saturday
    # Saturday 28 March 2026 → midnight; Sunday 29 March: the clock jumps, the mark is midnight.
    assert next_bucket_mark(utc(2026, 3, 29, 0, 30)) == utc(2026, 3, 29, 22, 0)


def test_default_profiles_in_order_and_getting_faster() -> None:
    profiles = [DEFAULT_PROFILES[i] for i in PROFILE_ORDER]
    assert [p.id for p in profiles] == ["relaxed", "brisk", "running", "sprint"]
    for a, b in itertools.pairwise(profiles):
        assert b.flat_pace_mps > a.flat_pace_mps
        assert b.stair_up_mps > a.stair_up_mps
        assert b.alight_s < a.alight_s
    sprint = DEFAULT_PROFILES["sprint"]
    assert sprint.stair_down_mps < sprint.stair_up_mps
    for p in profiles:
        assert p.personal_reserve_s >= 0
        assert "door_close_lead_s" not in {f.name for f in fields(p)}
        assert p.confidence_floor is None


def test_javascript_rounding_and_number_strings() -> None:
    assert [js_round(x) for x in (2.5, -2.5, 0.49999999999999994, 1.4999, -0.5)] == [3, -2, 0, 1, 0]
    assert [num_str(x) for x in (180, 180.0, 1.5, -0.25, 0, 1e21, 1.5e-7, 123456.789)] == [
        "180", "180", "1.5", "-0.25", "0", "1e+21", "1.5e-7", "123456.789",
    ]  # fmt: skip
    assert [num_str(x) for x in (1e-6, 0.000015, float("nan"), float("inf"), -float("inf"))] == [
        "0.000001", "0.000015", "NaN", "Infinity", "-Infinity",
    ]  # fmt: skip


def test_json_both_ways() -> None:
    assert camel("available_s") == "availableS" and camel("from_") == "from"
    running = DEFAULT_PROFILES["running"]
    as_json = to_json(running)
    assert as_json["flatPaceMps"] == 3.2 and as_json["escalator"]["addedSpeedMps"] == 1
    assert profile_from_json(as_json) == running
    assert to_json(float("inf")) is None and to_json(2.0) == 2
    assert to_json({"a": (1, 2)}) == {"a": [1, 2]}
    with pytest.raises(TypeError):
        to_json(object())
    cal = calibration_from_json(
        {"version": 1, "personal": {"running": {"alpha": 1.1, "n": 2}},
         "pairs": {"c|a|b|weekend": {"betaS": 3, "sigmaS": 4, "n": 5}}}
    )  # fmt: skip
    assert cal is not None and cal.pairs["c|a|b|weekend"].beta_s == 3
    assert calibration_from_json(None) is None
    ctx = context_from_json(
        {"complexIdx": 1, "fromPlatformIdx": 2, "toPlatformIdx": 3, "profile": as_json,
         "at": 10, "inboundTripIdx": -1, "onwardTripIdx": 4}
    )  # fmt: skip
    assert (ctx.to_platform_idx, ctx.profile) == (3, running)
    q = query_from_json(
        {"from": "a", "to": "b", "departAfter": 5, "windowS": 60, "profile": as_json,
         "maxTransfers": 2}
    )  # fmt: skip
    assert (q.from_, q.window_s) == ("a", 60)
    assert (
        expected_from_json(
            {"complexId": "c", "arriveTripId": "x", "departTripId": "y"}
        ).depart_trip_id
        == "y"
    )


@pytest.mark.parametrize(
    ("diagnosis", "shape"),
    [
        (TransferDiagnosis("trip-not-in-snapshot", trip_id="t"), {"tripId": "t"}),
        (TransferDiagnosis("outside-window", detail="d"), {"detail": "d"}),
        (TransferDiagnosis("no-path", detail="d"), {"detail": "d"}),
        (TransferDiagnosis("max-transfers", needed_transfers=3), {"needed": 3}),
        (
            TransferDiagnosis("infeasible", available_s=5, needed=None),
            {"availableS": 5, "needed": None},
        ),
        (TransferDiagnosis("found"), {"itinerary": None}),
    ],
)
def test_diagnoses_serialise_in_the_typescript_shape(
    diagnosis: TransferDiagnosis, shape: dict[str, object]
) -> None:
    assert to_json(diagnosis) == {"kind": diagnosis.kind, **shape}
    json.dumps(to_json(diagnosis))


BANNED_CALLS = {"open", "input", "print", "exec", "eval", "__import__", "breakpoint"}


def test_the_engine_source_does_no_io_and_reads_no_clock() -> None:
    """Complements ruff's banned-api list (CLAUDE.md rule 6): builtins it cannot ban."""
    for file in ENGINE_SRC.rglob("*.py"):
        tree = ast.parse(file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in BANNED_CALLS, f"{file.name}: {node.func.id}()"


def test_number_strings_for_zero_and_bools_in_json() -> None:
    assert (num_str(0.0), num_str(-0.0)) == ("0", "0")
    assert to_json(True) is True and to_json(None) is None


def test_a_written_snapshot_reads_back_as_the_same_network(tmp_path: Path) -> None:
    from sprinter_data.parity.networks import random_network, write_network
    from sprinter_data.snapshot.arrow_io import read_snapshot
    from sprinter_engine.snapshot import snapshot_from_tables

    net, _ = random_network(3)
    snapshot_dir, stations_dir = write_network(net, tmp_path, "r3")
    snap = snapshot_from_tables(*read_snapshot(snapshot_dir))
    original = net.snapshot
    assert sorted(t.id for t in snap.trips) == sorted(t.id for t in original.trips)
    assert sorted(p.id for p in snap.platforms) == sorted(p.id for p in original.platforms)
    assert len(snap.change_rules) == len(original.change_rules)
    assert snap.events.length == original.events.length
    for t in snap.trips:
        o = original.trips[[x.id for x in original.trips].index(t.id)]
        assert list(snap.events.arrival[t.first_event : t.first_event + t.event_count]) == list(
            original.events.arrival[o.first_event : o.first_event + o.event_count]
        )
    assert {p.name for p in stations_dir.glob("*.json")} == {
        f"{c.replace(':', '_')}.json" for c in net.stations
    }


def test_the_compiled_search_uses_the_same_buckets_and_marks_as_time_ams() -> None:
    """search/raptor.py computes time buckets and bucket marks on floats for the compiled search;
    they must agree with time_ams, including on both DST switch days."""
    from sprinter_engine.search.raptor import bucket_index, next_mark

    buckets = ("weekday-peak", "weekday-offpeak", "weekend")
    starts = [utc(2026, 12, 14), utc(2026, 3, 28), utc(2026, 10, 24), utc(2027, 3, 27)]
    for start in starts:
        for t in range(start, start + 3 * 86400, 7 * 60 + 13):
            assert buckets[bucket_index(float(t))] == time_bucket(t)
            assert next_mark(float(t)) == next_bucket_mark(t)
