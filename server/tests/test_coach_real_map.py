"""Coach advice on a committed station map (decision D30): the sample bet Schiedam Centrum →
Utrecht Centraal changes at Rotterdam Centraal from platform 6 to 14. With a synthetic
composition, the arriving and departing trains are placed by the map's stop boards. This checks
that the map builder's conventions (the axis from ``axis_start`` to ``axis_end``, a board's
direction along it, path positions) agree with the engine's: each train travels along the axis
the way its neighbouring stops say, stands on its platform behind its front, and the refined
change uses those doors."""

from __future__ import annotations

from pathlib import Path

import pytest

from api_helpers import DELAY_MODEL, FIXTURE_GTFS, STATIONS
from sprinter_contracts.modes import load_mode_config
from sprinter_contracts.station import StationArtefact
from sprinter_data.snapshot.build import ensure_snapshot
from sprinter_data.verify.load import load_delay_model, load_snapshot
from sprinter_engine import create_risk_model, create_transfer_models
from sprinter_engine.engine import RideCall, create_engine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.transfer.vehicle import train_at_platform, travel_direction
from sprinter_engine.types import (
    Composition,
    Query,
    RideLeg,
    TrainUnit,
    TransferLeg,
    TransferVehicles,
)

REPO = Path(__file__).resolve().parents[2]
ROTTERDAM = STATIONS / "stoparea_17894.json"
MONDAY_0800 = 1797231600  # 2026-12-14 08:00 Europe/Amsterdam
RUNNING = DEFAULT_PROFILES["running"]
# Invented: two units of three coaches, 75 m each, order unknown (no drawing direction).
SIX_COACHES = Composition((TrainUnit(3, 75, None), TrainUnit(3, 75, None)), 150, None)


@pytest.fixture(scope="module")
def snapshot_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("fixture") / "tt2027_20261214"
    ensure_snapshot(FIXTURE_GTFS, out, load_mode_config(REPO / "config/modes.yaml"))
    return out


def test_trains_placed_by_the_rotterdam_map(snapshot_dir: Path) -> None:
    snap = load_snapshot(snapshot_dir)
    artefact = StationArtefact.model_validate_json(ROTTERDAM.read_text(encoding="utf-8"))
    stations = {artefact.complex_id: artefact}
    engine = create_engine(
        snap,
        create_transfer_models(snap, stations),
        create_risk_model(snap, load_delay_model(DELAY_MODEL)),
    )
    ids = {c.iff_code.lower(): c.id for c in snap.complexes if c.iff_code}
    query = Query(ids["sdm"], ids["ut"], MONDAY_0800, 3600, RUNNING, 3)
    bet = next(
        it
        for it in engine.search(query).aggressive
        if any(
            isinstance(leg, TransferLeg)
            and snap.complexes[leg.complex_idx].id == artefact.complex_id
            and (
                snap.platforms[leg.from_.planned_idx].code,
                snap.platforms[leg.to.planned_idx].code,
            )
            == ("6", "14")
            for leg in it.legs
        )
    )
    rides = engine.rides_of(
        [
            RideCall(
                leg.trip_idx, leg.from_.planned_idx, leg.to.planned_idx, leg.departure, leg.arrival
            )
            for leg in bet.legs
            if isinstance(leg, RideLeg)
        ]
    )
    (stop,) = engine.change_stops(rides)
    by_id = {p.platform_id: p for p in artefact.platforms}
    platform_a = by_id[snap.platforms[stop.from_platform_idx].id]
    platform_b = by_id[snap.platforms[stop.to_platform_idx].id]
    assert (platform_a.code, platform_b.code) == ("6", "14")

    # Both trains run west to east through Rotterdam, as each platform's axis does.
    for event, platform in ((stop.alight_event, platform_a), (stop.board_event, platform_b)):
        assert travel_direction(snap, event, platform) == 1
        train = train_at_platform(snap, event, platform, SIX_COACHES)
        assert train is not None and train.source == "stop-board"
        assert platform.length_m is not None
        front = max(b.position_m for b in platform.stop_boards if b.direction == "increasing")
        positions = [d.position_m for d in train.doors]
        # The train stands on the platform, behind its front (toward the start of the axis).
        assert all(0 <= p <= platform.length_m for p in positions)
        assert max(positions) < front and min(positions) > front - 150
        assert {d.unit for d in train.doors} == {None}

    inbound = train_at_platform(snap, stop.alight_event, platform_a, SIX_COACHES)
    onward = train_at_platform(snap, stop.board_event, platform_b, SIX_COACHES)
    refined = engine.refine(
        rides,
        [TransferVehicles(inbound, onward)],
        [leg.fallback for leg in bet.legs if isinstance(leg, TransferLeg)],
        profile=RUNNING,
        overlay=None,
        asked_at=MONDAY_0800,
        reference=bet.arrival + (bet.saving_s or 0),
    )
    leg = next(leg for leg in refined.legs if isinstance(leg, TransferLeg))
    assert leg.personal_needed is not None
    coach = next(a for a in leg.personal_needed.assumptions if a.code == "coach")
    assert 1 <= int(coach.params["coach"]) <= 6  # type: ignore[arg-type]
    assert coach.params["unit"] is None and coach.params["source"] == "stop-board"
    # The chosen path leaves platform 6 near that coach's door.
    path = leg.personal_needed.path
    assert path.from_position_m is not None and inbound is not None
    assert min(abs(d.position_m - path.from_position_m) for d in inbound.doors) < 15
