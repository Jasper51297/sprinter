"""Trams through the API, on the tram fixture timetable (``tt2027_20261214_tram``: rail, metro and
tram, 14–15 December 2026) with the committed station maps and the delay model (decisions D31,
M16 and M18):

- a change from a train to a tram at a merged interchange (Utrecht Centraal, whose tram stops
  were the stop areas "Utrecht, CS Jaarbeursplein" and "Utrecht, CS Centrumzijde") is found and
  your estimate for it includes the ticket gates;
- a bet whose change has an inbound tram has an unknown chance, with ``no-delay-history.tram``;
- an official-style change time without a rule is never shorter than the relaxed profile's walk
  (Amsterdam Zuid's tram stops 481 m apart);
- an NS platform change resolves rail platforms only (metro and tram stops share codes);
- ``/api/station-options`` gives a merged complex its stop areas' names as other names ("Weena"
  for Stadhuis), and lists every complex of the frozen fixture ``tt2027_20261214`` with its id
  and name.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api_helpers import (
    AUTH,
    FIXTURE_GTFS,
    REPO,
    STATIONS,
    install_delay_model,
    install_snapshot,
    running_app,
)
from sprinter_api.views import complex_modes
from sprinter_contracts.modes import load_mode_config
from sprinter_contracts.search import SearchView, StationOption
from sprinter_data.snapshot.build import ensure_snapshot
from sprinter_data.verify.load import load_snapshot, load_station_artefacts
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.transfer.constants import GATE_S
from sprinter_engine.types import TransferContext

TRAM_GTFS = REPO / "data/fixtures/timetables/tt2027_20261214_tram/gtfs.zip"
MONDAY_0800 = 1797231600  # 2026-12-14 08:00 Europe/Amsterdam
IJSSELSTEIN = "stoparea:595887"  # IJsselstein, Binnenstad (U-OV tram)
MUSEUMPLEIN = "stoparea:615210"  # Museumplein, Amsterdam (GVB tram)


def _snapshot(tmp_path_factory: pytest.TempPathFactory, gtfs: Path, name: str) -> Path:
    out = tmp_path_factory.mktemp(name) / name
    ensure_snapshot(gtfs, out, load_mode_config(REPO / "config/modes.yaml"))
    return out


@pytest.fixture(scope="module")
def tram_snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _snapshot(tmp_path_factory, TRAM_GTFS, "tt2027_20261214_tram")


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory, tram_snapshot: Path) -> Iterator[TestClient]:
    """A signed-in client of an API serving the tram fixture with the station maps."""
    data = tmp_path_factory.mktemp("data")
    install_snapshot(data, tram_snapshot, "tt2027_20261214_tram")
    install_delay_model(data)
    with running_app(data, sprinter_stations_dir=STATIONS) as (client, host):
        assert host.state == "ready"
        yield client


def _search(
    client: TestClient,
    frm: str,
    to: str,
    depart: int = MONDAY_0800,
    profile: str = "running",
    modes: list[str] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"from": frm, "to": to, "departAfter": depart, "profileId": profile}
    if modes is not None:
        body["modes"] = modes
    r = client.post("/api/search", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    SearchView.model_validate_json(r.content)
    view: dict[str, Any] = r.json()
    return view


def _ids(client: TestClient) -> dict[str, str]:
    options = client.get("/api/station-options", headers=AUTH).json()
    return {o["code"]: o["id"] for o in options if o["code"] is not None}


def _changes(view: dict[str, Any], kind: str) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    for it in view["result"][kind]:
        for leg in it["legs"]:
            if leg["kind"] == "transfer":
                yield it, leg


def test_a_change_from_train_to_tram_at_a_merged_interchange_includes_the_gates(
    client: TestClient,
) -> None:
    ut = _ids(client)["ut"]
    view = _search(client, _ids(client)["asd"], IJSSELSTEIN)
    lookup = view["lookup"]
    found = []
    for _, leg in _changes(view, "baseline"):
        complex_ = lookup["complexes"][str(leg["complexIdx"])]
        inbound = lookup["trips"][str(leg["inboundTripIdx"])]
        onward = lookup["trips"][str(leg["onwardTripIdx"])]
        to = lookup["platforms"][str(leg["to"]["plannedIdx"])]
        if complex_["id"] == ut and (inbound["mode"], onward["mode"]) == ("rail", "tram"):
            assert to["mode"] == "tram" and to["complexIdx"] == leg["complexIdx"]
            found.append(leg)
    assert found, "a train to a tram at Utrecht Centraal"
    for leg in found:
        mine = leg["personalNeeded"]
        assert mine["breakdown"]["gates"] == GATE_S
        assert "gates" in [a["code"] for a in mine["assumptions"]]
        # The official-style time between modes has no separate gate term.
        assert leg["needed"]["breakdown"]["gates"] == 0


def test_a_bet_whose_change_has_an_inbound_tram_has_an_unknown_chance(client: TestClient) -> None:
    view = _search(client, _ids(client)["asd"], MUSEUMPLEIN)
    trips = view["lookup"]["trips"]
    from_tram = [
        (it, leg)
        for it, leg in _changes(view, "aggressive")
        if trips[str(leg["inboundTripIdx"])]["mode"] == "tram" and leg["tight"]
    ]
    assert from_tram, "a bet with a tight change from a tram"
    for it, leg in from_tram:
        assert (leg["risk"]["pMake"], leg["risk"]["band"]) == (None, "unknown")
        assert leg["risk"]["drivers"][0]["code"] == "no-delay-history.tram"
        assert it["bet"]["pMake"] is None


def test_station_options_name_merged_stop_areas_and_keep_the_fixture_complexes(
    client: TestClient, tmp_path_factory: pytest.TempPathFactory
) -> None:
    r = client.get("/api/station-options", headers=AUTH)
    assert r.status_code == 200
    options = [StationOption.model_validate(o) for o in r.json()]
    by_id = {o.id: o for o in options}
    stadhuis = [o for o in options if o.name == "Stadhuis" and "Weena" in o.aliases]
    assert len(stadhuis) == 1
    utrecht = next(o for o in options if o.code == "ut")
    assert utrecht.name == "Utrecht Centraal"
    assert "Utrecht, CS Jaarbeursplein" in utrecht.aliases
    # Every complex of the timetable without trams keeps its id and name (favourites store ids);
    # the options leave out complexes where no trip lets anyone board or alight.
    frozen = load_snapshot(_snapshot(tmp_path_factory, FIXTURE_GTFS, "tt2027_20261214"))
    usable = complex_modes(frozen)
    missing = [
        (c.id, c.name)
        for c, modes in zip(frozen.complexes, usable, strict=True)
        if modes and (c.id not in by_id or by_id[c.id].name != c.name)
    ]
    assert missing == []
    assert not any(
        c.id in by_id for c, modes in zip(frozen.complexes, usable, strict=True) if not modes
    )


def test_a_platform_change_resolves_rail_platforms_only(
    client: TestClient, tram_snapshot: Path
) -> None:
    """At RandstadRail stations a metro and a tram stop share codes 1 and 2 (Leidschenveen);
    an NS platform change names a rail platform, so such a code gives no new estimate."""
    snapshot_id = client.get("/api/status", headers=AUTH).json()["snapshotId"]
    loaded = load_snapshot(tram_snapshot)  # the API's timetable: its indices are the API's
    leidschenveen = next(i for i, c in enumerate(loaded.complexes) if c.name == "Leidschenveen")
    stops = [
        (i, str(p.mode), p.code)
        for i, p in enumerate(loaded.platforms)
        if p.complex_idx == leidschenveen and p.code in ("1", "2")
    ]
    assert {m for _, m, _ in stops} == {"metro", "tram"}
    metro_1 = next(i for i, m, c in stops if (m, c) == ("metro", "1"))
    body = {
        "complexIdx": leidschenveen,
        "fromPlatformIdx": metro_1,
        "toPlatformCode": "2",
        "inboundTripIdx": 0,
        "onwardTripIdx": 1,
        "at": MONDAY_0800,
        "profileId": "running",
        "snapshotId": snapshot_id,
    }
    r = client.post("/api/reestimate", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    assert r.json() is None
    # A rail platform still resolves: Utrecht Centraal's platform of the same search.
    ut = next(i for i, c in enumerate(loaded.complexes) if c.iff_code == "ut")
    rail = next(
        (i, p.code)
        for i, p in enumerate(loaded.platforms)
        if p.complex_idx == ut and p.mode == "rail" and p.code is not None
    )
    other = next(
        i
        for i, p in enumerate(loaded.platforms)
        if p.complex_idx == ut and p.mode == "rail" and i != rail[0]
    )
    found = client.post(
        "/api/reestimate",
        json={**body, "complexIdx": ut, "fromPlatformIdx": other, "toPlatformCode": rail[1]},
        headers=AUTH,
    )
    assert found.status_code == 200 and found.json() is not None


def test_an_official_time_is_never_shorter_than_the_relaxed_walk(
    client: TestClient, tram_snapshot: Path
) -> None:
    """Decision M18. Amsterdam Zuid's tram stops 4251308 and 4234962 lie 481 m apart (two stop
    areas merged into one complex): the tram default of 120 s is far shorter than the relaxed
    profile's walk, so the official-style time is that walk with the tram's door-close lead."""
    snap = load_snapshot(tram_snapshot)
    models = create_transfer_models(snap, load_station_artefacts(STATIONS))
    index = {p.id: i for i, p in enumerate(snap.platforms)}
    a, b = index["4251308"], index["4234962"]
    zuid = snap.platforms[a].complex_idx
    assert (
        snap.complexes[zuid].name
        == "Amsterdam Zuid"
        == snap.complexes[snap.platforms[b].complex_idx].name
    )
    ctx = TransferContext(zuid, a, b, DEFAULT_PROFILES["relaxed"], MONDAY_0800, -1, -1)
    relaxed = models.aggressive.needed_seconds(ctx)  # type: ignore[attr-defined]
    official = models.conservative.estimate(ctx)
    assert official is not None and relaxed > 300
    assert abs(official.seconds - (relaxed + 10)) < 1e-6  # the tram's door-close lead
    assert official.assumptions[0].code == "official.relaxed-floor"
    # The relaxed search that took 120 s for this change before: every official-style change
    # without a rule leaves at least the relaxed walk.
    view = _search(client, "stoparea:615622", "stoparea:615214", MONDAY_0800 - 69 * 60, "relaxed")
    defaults = {"official.default-for-mode", "official.default-between-modes"}
    checked = 0
    for _, leg in _changes(view, "baseline"):
        codes = {x["code"] for x in leg["needed"]["assumptions"]}
        if codes & (defaults | {"official.relaxed-floor"}):
            checked += 1
            assert leg["conservativeNeededS"] >= leg["personalNeeded"]["seconds"]
            assert leg["availableS"] >= leg["conservativeNeededS"]
    assert checked > 0


def _ridden(view: dict[str, Any]) -> set[str]:
    trips = view["lookup"]["trips"]
    return {
        trips[str(leg["tripIdx"])]["mode"]
        for kind in ("baseline", "aggressive")
        for it in view["result"][kind]
        for leg in it["legs"]
        if leg["kind"] == "ride"
    }


def test_a_search_boards_only_the_modes_chosen(client: TestClient) -> None:
    """Decision D34: the timetable's modes are in the status; a search names a non-empty subset
    of them (422 otherwise); all of them gives the answer of a search that names none."""
    status = client.get("/api/status", headers=AUTH).json()
    assert status["timetable"]["modes"] == ["metro", "rail", "tram"]
    ids = _ids(client)
    every = _search(client, ids["asd"], MUSEUMPLEIN)
    assert every["query"]["modes"] is None
    assert "tram" in _ridden(every)
    chosen = _search(client, ids["asd"], MUSEUMPLEIN, modes=["tram", "rail", "metro"])
    assert chosen["query"]["modes"] == ["metro", "rail", "tram"]
    assert chosen["result"] == every["result"]
    trains = _search(client, ids["asd"], ids["ut"], modes=["rail"])
    assert _ridden(trains) == {"rail"}
    no_trams = _search(client, ids["asd"], MUSEUMPLEIN, modes=["metro", "rail"])
    assert "tram" not in _ridden(no_trams)
    too_long = ["boat"] * 6000  # at most one entry per mode: the error stays small
    for bad in (["bus"], ["rail", "ferry"], [], ["rail", "rail"], ["boat"], "rail", too_long):
        body = {"from": ids["asd"], "to": MUSEUMPLEIN, "departAfter": MONDAY_0800}
        r = client.post(
            "/api/search", json={**body, "profileId": "running", "modes": bad}, headers=AUTH
        )
        assert (r.status_code, r.json()["code"]) == (422, "invalid-request"), bad
        assert r.json()["fields"][0].startswith("body.modes"), r.json()
        assert len(r.json()["fields"]) <= 5


def test_rides_name_their_line_a_train_only_when_it_holds_a_digit(client: TestClient) -> None:
    """Decision D33: trams and metros by their route short name; a train's short name only when
    it holds a digit ('IC37'), never a product name ('Intercity')."""
    ids = _ids(client)
    trips = _search(client, ids["asd"], MUSEUMPLEIN)["lookup"]["trips"]
    trips |= _search(client, ids["rtd"], ids["ut"])["lookup"]["trips"]
    by_mode: dict[str, set[str | None]] = {}
    for t in trips.values():
        by_mode.setdefault(t["mode"], set()).add(t["line"])
    assert by_mode["tram"] and None not in by_mode["tram"]
    assert all(line is None or any(ch.isdigit() for ch in line) for line in by_mode["rail"])
    assert any(line is not None for line in by_mode["rail"])
