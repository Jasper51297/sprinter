"""Decision D27: every code the engine writes is listed in ``sprinter_contracts.texts`` with
its parameters, and every listed code is one the engine writes.

- Statically: the codes in the engine's source (the code argument of every ``RiskDriver``,
  ``Assumption``, ``_driver`` and ``_detail`` call, and every value assigned to ``code``) are
  exactly the catalogue's.
- Dynamically: the drivers and assumptions of many searches on the fixture timetable (four
  profiles and the whistle, leaving after and arriving by, planned and with realtime, with and
  without calibration) and the diagnoses of ``explain_transfer`` validate against the contract
  (code, parameter names and types).
"""

from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from pydantic import TypeAdapter

from api_helpers import DELAY_MODEL, FIXTURE_GTFS, STATIONS
from sprinter_contracts.modes import load_mode_config
from sprinter_contracts.realtime import RealtimeOverlay
from sprinter_contracts.texts import (
    ASSUMPTION_CODES,
    DIAGNOSIS_CODES,
    DIAGNOSIS_PARAMS,
    RISK_DRIVER_CODES,
    Assumption,
    RiskDriver,
)
from sprinter_data.snapshot.build import ensure_snapshot
from sprinter_data.verify.load import load_delay_model, load_snapshot, load_station_artefacts
from sprinter_engine import create_risk_model, create_transfer_models
from sprinter_engine.engine import create_engine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.serialize import to_json
from sprinter_engine.testing import network
from sprinter_engine.types import (
    CalibrationState,
    ExpectedTransfer,
    PersonalCalibration,
    Query,
    SearchResult,
    TransferLeg,
)

REPO = Path(__file__).resolve().parents[2]
ENGINE = REPO / "server/src/sprinter_engine"
MONDAY_0800 = 1797231600  # 2026-12-14 08:00 Europe/Amsterdam
PAIRS = (
    ("sdm", "ut"), ("rtd", "asd"), ("ledn", "nm"), ("asd", "ehv"), ("gvc", "gn"),
    ("ut", "mt"), ("dt", "lw"), ("shl", "ah"), ("hlm", "zl"), ("amf", "rtd"),
)  # fmt: skip
DRIVER = TypeAdapter(RiskDriver)
ASSUMPTION = TypeAdapter(Assumption)
CATALOGUE = {*RISK_DRIVER_CODES, *ASSUMPTION_CODES, *DIAGNOSIS_CODES}


def _codes_in_source() -> set[str]:
    found: set[str] = set()

    def text(node: ast.AST | None) -> str | None:
        return (
            node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None
        )

    for path in ENGINE.rglob("*.py"):
        if "testing" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                name, args = node.func.id, node.args
                if name == "Assumption" and args and (code := text(args[0])):
                    found.add(code)
                elif name == "RiskDriver" and len(args) > 2 and (code := text(args[2])):
                    found.add(code)
                elif name == "_detail" and len(args) > 1 and (code := text(args[1])):
                    found.add(code)
                elif name == "_driver" and args and (kind := text(args[0])):
                    variant = next(
                        (text(k.value) for k in node.keywords if k.arg == "variant"), None
                    )
                    found.add(kind if variant is None else f"{kind}.{variant}")
            elif isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "code" for t in node.targets
            ):
                found.update(
                    n.value
                    for n in ast.walk(node.value)
                    if isinstance(n, ast.Constant) and isinstance(n.value, str)
                )
    return found


def test_the_engine_writes_exactly_the_listed_codes() -> None:
    in_source = _codes_in_source()
    assert in_source - CATALOGUE == set(), "codes the contract does not list"
    assert CATALOGUE - in_source == set(), "listed codes the engine never writes"
    families = (set(RISK_DRIVER_CODES), set(ASSUMPTION_CODES), set(DIAGNOSIS_CODES))
    for i, first in enumerate(families):
        for second in families[i + 1 :]:
            assert not first & second, "a code in two families"


@pytest.fixture(scope="module")
def fixture(tmp_path_factory: pytest.TempPathFactory) -> Any:
    out = tmp_path_factory.mktemp("fixture") / "tt2027_20261214"
    ensure_snapshot(FIXTURE_GTFS, out, load_mode_config(REPO / "config/modes.yaml"))
    return load_snapshot(out)


def _check(result: SearchResult, seen: set[str]) -> None:
    for it in (*result.baseline, *result.aggressive):
        for leg in it.legs:
            if not isinstance(leg, TransferLeg):
                continue
            for driver in to_json(leg.risk)["drivers"]:
                assert DRIVER.validate_python(driver).root.code == driver["code"]  # type: ignore[attr-defined]
                seen.add(driver["code"])
            for estimate in (leg.needed, leg.personal_needed):
                if estimate is None:
                    continue
                for assumption in to_json(estimate)["assumptions"]:
                    ASSUMPTION.validate_python(assumption)
                    seen.add(assumption["code"])


def test_every_explanation_of_many_searches_matches_the_contract(fixture: Any) -> None:
    snap = fixture
    stations = load_station_artefacts(STATIONS)
    delay = load_delay_model(DELAY_MODEL)
    ids = {c.iff_code.lower(): c.id for c in snap.complexes if c.iff_code}
    plain = create_engine(
        snap, create_transfer_models(snap, stations), create_risk_model(snap, delay)
    )
    calibration = CalibrationState(
        personal={p: PersonalCalibration(0.9, 12) for p in DEFAULT_PROFILES},
        pairs={},
    )
    learned = create_engine(
        snap,
        create_transfer_models(snap, stations, calibration),
        create_risk_model(snap, delay, calibration),
    )
    trips = [
        t
        for t in snap.trips
        if MONDAY_0800 - 3600 <= int(snap.events.departure[t.first_event]) <= MONDAY_0800 + 3 * 3600
    ]
    overlay = RealtimeOverlay.model_validate(
        {
            "format_version": 1,
            "as_of": MONDAY_0800 - 20,
            "snapshot_id": snap.id,
            "sources": [],
            "trips": [
                {
                    "trip_id": t.id,
                    "cancelled": False,
                    "stops": [
                        {
                            "seq": 1,
                            "arrival_delay_s": 60 * (i % 4),
                            "departure_delay_s": 60 * (i % 4),
                            "skipped": False,
                            "actual_platform_code": None,
                        }
                    ],
                }
                for i, t in enumerate(trips)
            ],
        }
    )
    seen: set[str] = set()
    profiles = [*DEFAULT_PROFILES.values()]
    profiles.append(replace(DEFAULT_PROFILES["running"], respect_door_close_lead=True))
    for a, b in PAIRS:
        for profile in profiles:
            depart = Query(ids[a], ids[b], MONDAY_0800, 3600, profile, 3)
            arrive = Query(ids[a], ids[b], None, 3 * 3600, profile, 3, arrive_by=MONDAY_0800 + 7200)
            for engine in (plain, learned):
                _check(engine.search(depart), seen)
                _check(engine.search(arrive, None, MONDAY_0800), seen)
            _check(plain.search(depart, overlay), seen)
    assert seen <= CATALOGUE
    # The fixture reaches the common codes; the rest have their own engine tests.
    assert {
        "best-door",
        "learned.speed",
        "official.relaxed-floor",
        "official.station-time",
        "official.designated",
        "model-uncertainty",
        "inbound-delay.history",
        "inbound-delay.realtime",
        "official-only.change-time",
        "boards-after-whistle",
    } <= seen


def test_diagnoses_match_the_contract() -> None:
    net = (
        network()
        .station("a", "A", ["1"])
        .station("hub", "Hub", ["5", "14"])
        .station("b", "B", ["1"])
        .station("c", "C", ["1"])
        .trip("IC 1", [("a", "1", "07:59"), ("hub", "5", "08:03"), ("c", "1", "08:30")])
        .trip("IC 2", [("hub", "14", "08:05"), ("b", "1", "08:40")])
        .trip("IC 6", [("hub", "14", "08:06"), ("c", "1", "08:20")])
        .build()
    )
    snap = net.snapshot
    engine = create_engine(snap, create_transfer_models(snap), create_risk_model(snap))
    trip = {t: snap.trips[net.trip_idx(t)].id for t in ("IC 1", "IC 2", "IC 6")}
    q = Query("stoparea:a", "stoparea:b", net.time("07:59"), 3600, DEFAULT_PROFILES["running"], 3)
    cases = [
        (q, ExpectedTransfer("stoparea:zz", trip["IC 1"], trip["IC 2"])),
        (q, ExpectedTransfer("stoparea:b", trip["IC 1"], trip["IC 2"])),
        (
            Query("stoparea:a", "stoparea:b", net.time("08:00"), 600, q.profile, 3),
            ExpectedTransfer("stoparea:hub", trip["IC 1"], trip["IC 2"]),
        ),
        (q, ExpectedTransfer("stoparea:hub", trip["IC 1"], trip["IC 6"])),
    ]
    codes = []
    for query, expected in cases:
        diagnosis = engine.explain_transfer(query, expected)
        assert diagnosis.code is not None and diagnosis.params is not None
        DIAGNOSIS_PARAMS[diagnosis.code].validate_python(to_json(diagnosis)["params"])
        codes.append(diagnosis.code)
    assert codes == [
        "no-path.unknown-station",
        "no-path.does-not-call",
        "outside-window.inbound-unreachable",
        "outside-window.destination-unreachable",
    ]
