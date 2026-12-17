"""Trams through the API, on the tram fixture timetable (``tt2027_20261214_tram``: rail, metro and
tram, 14–15 December 2026) with the committed station maps and the delay model (decisions D31
and M16):

- a change from a train to a tram at a merged interchange (Utrecht Centraal, whose tram stops
  were the stop areas "Utrecht, CS Jaarbeursplein" and "Utrecht, CS Centrumzijde") is found and
  your estimate for it includes the ticket gates;
- a bet whose change has an inbound tram has an unknown chance, with ``no-delay-history.tram``;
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
from sprinter_contracts.modes import load_mode_config
from sprinter_contracts.search import SearchView, StationOption
from sprinter_data.snapshot.build import ensure_snapshot
from sprinter_data.verify.load import load_snapshot
from sprinter_engine.transfer.constants import GATE_S

TRAM_GTFS = REPO / "data/fixtures/timetables/tt2027_20261214_tram/gtfs.zip"
MONDAY_0800 = 1797231600  # 2026-12-14 08:00 Europe/Amsterdam
IJSSELSTEIN = "stoparea:595887"  # IJsselstein, Binnenstad (U-OV tram)
MUSEUMPLEIN = "stoparea:615210"  # Museumplein, Amsterdam (GVB tram)


def _snapshot(tmp_path_factory: pytest.TempPathFactory, gtfs: Path, name: str) -> Path:
    out = tmp_path_factory.mktemp(name) / name
    ensure_snapshot(gtfs, out, load_mode_config(REPO / "config/modes.yaml"))
    return out


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    """A signed-in client of an API serving the tram fixture with the station maps."""
    snapshot = _snapshot(tmp_path_factory, TRAM_GTFS, "tt2027_20261214_tram")
    data = tmp_path_factory.mktemp("data")
    install_snapshot(data, snapshot, "tt2027_20261214_tram")
    install_delay_model(data)
    with running_app(data, sprinter_stations_dir=STATIONS) as (client, host):
        assert host.state == "ready"
        yield client


def _search(client: TestClient, frm: str, to: str) -> dict[str, Any]:
    body = {"from": frm, "to": to, "departAfter": MONDAY_0800, "profileId": "running"}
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
    # Every complex of the timetable without trams keeps its id and name (favourites store ids).
    frozen = load_snapshot(_snapshot(tmp_path_factory, FIXTURE_GTFS, "tt2027_20261214"))
    missing = [
        (c.id, c.name) for c in frozen.complexes if c.id not in by_id or by_id[c.id].name != c.name
    ]
    assert missing == []
