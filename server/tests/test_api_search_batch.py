"""The search and comfort batch on the server: arrive-by searches (decision D24), station options
with positions, other names and the nearest-station flag (D26), favourites (D25), the
onboarding setting, the database's schema 4, and the Permissions-Policy header."""

from __future__ import annotations

import gzip
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

from api_helpers import (
    AUTH,
    FIXTURE_GTFS,
    SAMPLE,
    SAMPLE_ID,
    account_id,
    install_delay_model,
    install_snapshot,
    make_account,
    running_app,
    services,
    use_session,
)
from engine.helpers import ALL_MODES
from sprinter_api.app import accepts_gzip
from sprinter_api.engine_host import _station_aliases
from sprinter_api.limits import Limits, LimitSettings
from sprinter_api.outcomes import SCHEMA_VERSION, OutcomeStore, backup_path
from sprinter_api.views import line_of, station_options
from sprinter_contracts.account import (
    AccountExport,
    AccountSettings,
    AccountSettingsUpdate,
    Favourite,
    FavouritesView,
)
from sprinter_contracts.aliases import StationAliases, load_station_aliases
from sprinter_contracts.modes import load_mode_config
from sprinter_contracts.search import SearchView, StationOption
from sprinter_contracts.yamlio import load_yaml
from sprinter_data.snapshot.build import ensure_snapshot
from sprinter_data.verify.load import load_snapshot
from sprinter_engine.testing import network
from sprinter_engine.types import Complex

REPO = Path(__file__).resolve().parents[2]
ALIASES = REPO / "config/station-aliases.yaml"
MONDAY_0900 = 1797235200  # 2026-12-14 09:00 Europe/Amsterdam
EARLY = MONDAY_0900 - 5 * 3600  # 04:00: a server clock before every departure searched


@pytest.fixture(scope="session")
def fixture_snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("fixture") / "tt2027_20261214"
    ensure_snapshot(FIXTURE_GTFS, out, load_mode_config(REPO / "config/modes.yaml"))
    return out


@pytest.fixture
def fixture_dir(tmp_path: Path, fixture_snapshot: Path) -> Path:
    install_snapshot(tmp_path, fixture_snapshot, "tt2027_20261214")
    install_delay_model(tmp_path)
    return tmp_path


def ids_by_code(fixture_snapshot: Path) -> dict[str, str]:
    snap = load_snapshot(fixture_snapshot)
    return {c.iff_code.lower(): c.id for c in snap.complexes if c.iff_code}


# ---- arrive by ---------------------------------------------------------------------------------


def test_arrive_by_search_reports_the_deadline_and_bets_that_leave_later(
    fixture_dir: Path, fixture_snapshot: Path
) -> None:
    ids = ids_by_code(fixture_snapshot)
    body = {"from": ids["sdm"], "to": ids["ut"], "arriveBy": MONDAY_0900, "profileId": "running"}
    with running_app(fixture_dir, clock=lambda: EARLY) as (client, _):
        r = client.post("/api/search", json=body, headers=AUTH)
        assert r.status_code == 200, r.text
        SearchView.model_validate_json(r.content)
        view = r.json()
        assert (view["timeMode"], view["deadline"]) == ("arrive-by", MONDAY_0900)
        window = view["result"]["window"]
        assert window["end"] - window["start"] == 3 * 3600 and window["end"] < MONDAY_0900
        assert view["result"]["arriveByEmpty"] is None
        query = view["query"]
        assert (query["departAfter"], query["arriveBy"], query["windowS"], query["earlierS"]) == (
            None,
            MONDAY_0900,
            3 * 3600,
            0,  # arriving by: no earlier departures (decision M17)
        )
        baseline = view["result"]["baseline"]
        assert baseline and all(it["arrival"] <= MONDAY_0900 for it in baseline)
        latest = max(it["departure"] for it in baseline)
        for it in view["result"]["aggressive"]:
            assert it["arrival"] <= MONDAY_0900 and it["departure"] > latest
            assert it["savingS"] == it["departure"] - latest
            bet = it["bet"]
            assert bet["lateIfMissedS"] is None or isinstance(bet["lateIfMissedS"], int | float)
        depart = client.post(
            "/api/search",
            json={**body, "arriveBy": None, "departAfter": MONDAY_0900 - 3600},
            headers=AUTH,
        ).json()
        # Decision M17: leaving after also considers the 30 min before, from the clock on.
        assert depart["result"]["window"] == {
            "start": max(EARLY, MONDAY_0900 - 3600 - 1800),
            "end": MONDAY_0900,
        }
        assert depart["query"]["earlierS"] == 1800
        assert depart["result"]["arriveByEmpty"] is None
        assert (depart["timeMode"], depart["deadline"], depart["query"]["windowS"]) == (
            "depart-after",
            None,
            3600,
        )
        for it in depart["result"]["aggressive"]:
            assert it["bet"] is None or it["bet"]["lateIfMissedS"] is None
        narrow = client.post("/api/search", json={**body, "windowS": 1800}, headers=AUTH)
        assert narrow.json()["query"]["windowS"] == 1800
        exact = client.post(
            "/api/search",
            json={**body, "arriveBy": None, "departAfter": MONDAY_0900 - 3600, "earlierS": 0},
            headers=AUTH,
        ).json()
        assert exact["result"]["window"] == {"start": MONDAY_0900 - 3600, "end": MONDAY_0900}


def test_arrive_by_uses_the_servers_clock_and_says_when_it_is_too_late(
    fixture_dir: Path, fixture_snapshot: Path
) -> None:
    """Decision D24: departures before the server's clock are not offered; when nothing leaving
    from now on can arrive by the deadline, the result is empty with arriveByEmpty 'past'."""
    ids = ids_by_code(fixture_snapshot)
    body = {"from": ids["sdm"], "to": ids["ut"], "arriveBy": MONDAY_0900, "profileId": "running"}
    at_0800 = MONDAY_0900 - 3600
    with running_app(fixture_dir, clock=lambda: at_0800) as (client, _):
        result = client.post("/api/search", json=body, headers=AUTH).json()["result"]
        assert result["window"]["start"] == at_0800
        shown = result["baseline"] + result["aggressive"]
        assert shown and all(it["departure"] >= at_0800 for it in shown)
    with running_app(fixture_dir, clock=lambda: MONDAY_0900 - 600) as (client, _):
        r = client.post("/api/search", json=body, headers=AUTH)
        assert r.status_code == 200
        result = r.json()["result"]
        assert (result["baseline"], result["aggressive"], result["window"]) == ([], [], None)
        assert result["arriveByEmpty"] == "past"


def test_arrive_by_finds_a_journey_longer_than_the_window(
    fixture_dir: Path, fixture_snapshot: Path
) -> None:
    """Maastricht → Groningen takes over 4 h: with the default 3 h window it is found, the window
    ending the shortest possible ride before the deadline."""
    ids = ids_by_code(fixture_snapshot)
    body = {
        "from": ids["mt"],
        "to": ids["gn"],
        "arriveBy": MONDAY_0900 + 9 * 3600,
        "profileId": "sprint",
        "maxTransfers": 5,
    }
    with running_app(fixture_dir, clock=lambda: EARLY) as (client, _):
        result = client.post("/api/search", json=body, headers=AUTH).json()["result"]
        assert result["baseline"]
        assert all(it["arrival"] - it["departure"] > 4 * 3600 for it in result["baseline"])


@pytest.mark.parametrize(
    "times",
    [
        {},
        {"departAfter": MONDAY_0900, "arriveBy": MONDAY_0900},
        {"departAfter": None, "arriveBy": None},
    ],
)
def test_a_search_names_exactly_one_of_depart_after_and_arrive_by(
    fixture_dir: Path, fixture_snapshot: Path, times: dict[str, Any]
) -> None:
    ids = ids_by_code(fixture_snapshot)
    body = {"from": ids["sdm"], "to": ids["ut"], "profileId": "running", **times}
    with running_app(fixture_dir) as (client, _):
        r = client.post("/api/search", json=body, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (422, "invalid-request")
        assert str(MONDAY_0900) not in r.text


def test_a_search_from_a_station_to_itself_is_refused(
    fixture_dir: Path, fixture_snapshot: Path
) -> None:
    ids = ids_by_code(fixture_snapshot)
    body = {"from": ids["ut"], "to": ids["ut"], "arriveBy": MONDAY_0900, "profileId": "running"}
    with running_app(fixture_dir) as (client, _):
        r = client.post("/api/search", json=body, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (422, "invalid-request")


# ---- station options ---------------------------------------------------------------------------


def test_station_options_carry_positions_aliases_and_the_nearest_flag(
    fixture_dir: Path, fixture_snapshot: Path
) -> None:
    with running_app(fixture_dir) as (client, _):
        r = client.get("/api/station-options", headers=AUTH)
        assert r.status_code == 200
        listed = {o["id"]: StationOption.model_validate(o) for o in r.json()}
    snap = load_snapshot(fixture_snapshot)
    by_code = {o.code: o for o in listed.values() if o.code}
    ht = by_code["ht"]
    assert ht.name == "'s-Hertogenbosch" and "Den Bosch" in ht.aliases
    assert "Amsterdam CS" in by_code["asd"].aliases and by_code["sdm"].aliases == []
    complex_ = next(c for c in snap.complexes if c.iff_code == "ht")
    assert (ht.lat, ht.lon) == (round(complex_.lat, 5), round(complex_.lon, 5))
    assert ht.nearest_excluded is False
    for option in listed.values():
        if option.lat is not None and option.lon is not None:
            assert round(option.lat, 5) == option.lat and round(option.lon, 5) == option.lon
    # GTFS-NL's RET stop areas named "Onbekend" take their stops' name (the snapshot builder).
    assert not [o for o in listed.values() if o.name == "Onbekend"]
    renamed = {
        "stoparea:617462": "Hoek van Holland Strand",
        "stoparea:617474": "Maassluis Centrum",
        "stoparea:617493": "Maassluis Steendijkpolder",
        "stoparea:617504": "Vlaardingen Centrum",
    }
    for complex_id, name in renamed.items():
        option = listed[complex_id]
        assert option.name == name and option.lat is not None and not option.nearest_excluded
    abroad = [o for o in listed.values() if o.lat is None]
    assert abroad and all(o.nearest_excluded and o.lon is None for o in abroad)


def test_station_options_without_a_position_or_name_and_with_aliases_by_code() -> None:
    net = (
        network()
        .station("a", "Onbekend", ["1"])
        .station("b", "Bergen", ["1"], iff_code="BGN")
        .station("c", "Cuijk", ["1"])
        .trip("IC 1", [("a", "1", "08:00"), ("b", "1", "08:10"), ("c", "1", "08:20")])
        .build()
    )
    snap = net.snapshot
    placed = replace(
        snap,
        complexes=(
            replace(snap.complexes[0], lat=51.9, lon=4.1),
            replace(snap.complexes[1], lat=52.123456, lon=4.987654),
            replace(snap.complexes[2], lat=0.0, lon=0.0),
        ),
    )
    options = {o["id"]: o for o in station_options(placed, {"bgn": ["Berg"], "zz": ["x"]})}
    assert options["stoparea:a"]["nearestExcluded"] is True  # no real name
    assert options["stoparea:b"] == {
        "id": "stoparea:b",
        "name": "Bergen",
        "code": "BGN",
        "lat": 52.12346,
        "lon": 4.98765,
        "aliases": ["Berg"],
        "nearestExcluded": False,
        "modes": ["rail"],
    }
    assert (options["stoparea:c"]["lat"], options["stoparea:c"]["nearestExcluded"]) == (None, True)
    assert all(o["aliases"] == [] for o in station_options(placed) if o["id"] != "stoparea:b")
    a, b, c = placed.complexes
    nan = replace(placed, complexes=(a, replace(b, lat=float("nan")), c))
    assert {o["id"]: o["lat"] for o in station_options(nan)}["stoparea:b"] is None


def test_station_options_list_the_modes_of_the_trips_that_let_passengers_on_or_off() -> None:
    """A station's modes are those of the trips that let passengers board or alight there: a
    bus at a stop served by tram and bus (a tram stop in the snapshot) is a bus; a train that
    calls at Utrecht Centraal adds rail, the station's tram stop where nothing calls adds
    nothing. A stop where nothing calls, or every trip calls only on demand (pickup and drop-off
    type 2 or 3), is not offered at all (decision D32)."""
    net = (
        network(modes=ALL_MODES)
        .station("ut", "Utrecht Centraal", ["5", (None, "tram"), ("A", "bus")])
        .station("nd", "Utrecht, Neude", [(None, "tram")])
        .station("dw", "Utrecht, Dorpsweg", [("A", "bus")])
        .station("lp", "Utrecht, Leeg", [(None, "tram")])
        .station("od", "Utrecht, Op afroep", [("A", "bus")])
        .station("am", "Amersfoort", ["1"])
        .trip("IC 1", [("am", "1", "07:30"), ("ut", "5", "07:50")])
        .trip("BUS 2", [("ut", "A", "08:00"), ("nd", (None, "tram"), "08:10")], mode="bus")
        .trip(
            "BUS 3",
            [("nd", (None, "tram"), "08:20"), ("od", "A", "08:25"), ("dw", "A", "08:30")],
            mode="bus",
        )
        .build()
    )
    snap = net.snapshot
    on_demand = net.platform_idx("od", ("A", "bus"))
    calls = snap.events.platform_idx == on_demand
    events = replace(
        snap.events,
        pickup=np.where(calls, 2, snap.events.pickup),
        drop_off=np.where(calls, 3, snap.events.drop_off),
    )
    modes = {o["id"]: o["modes"] for o in station_options(replace(snap, events=events))}
    assert modes == {
        "stoparea:ut": ["bus", "rail"],
        "stoparea:nd": ["bus"],
        "stoparea:dw": ["bus"],
        "stoparea:am": ["rail"],
    }
    # Without the on-demand flags the stop is offered.
    assert {o["id"]: o["modes"] for o in station_options(snap)}["stoparea:od"] == ["bus"]
    assert station_options(network().build().snapshot) == []
    assert station_options(network().station("x", "X", ["1"]).build().snapshot) == []


def test_the_alias_file_is_valid_and_names_stations_the_fixture_has(
    fixture_snapshot: Path,
) -> None:
    aliases = load_station_aliases(ALIASES)
    codes = {c.iff_code.lower() for c in load_snapshot(fixture_snapshot).complexes if c.iff_code}
    assert set(aliases.aliases) <= codes
    assert "Den Bosch" in aliases.aliases["ht"]


@pytest.mark.parametrize(
    "aliases",
    [
        {"ut": []},
        {"UT": ["Utrecht CS"]},
        {"ut": ["Utrecht CS", "utrecht cs"]},
        {"ut": [" Utrecht CS"]},
        {"ut": ["Utrecht\u202eCS"]},
        {"ut": ["x" * 61]},
        {"ut": [f"name {i}" for i in range(11)]},
    ],
)
def test_the_alias_contract_refuses_bad_entries(aliases: dict[str, list[str]]) -> None:
    with pytest.raises(ValueError):
        StationAliases.model_validate({"format_version": 1, "aliases": aliases})


def test_an_alias_file_that_cannot_be_read_gives_no_aliases(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    broken = tmp_path / "station-aliases.yaml"
    broken.write_text("format_version: 1\naliases:\n  ut: notalist\n", encoding="utf-8")
    assert _station_aliases(broken) == {}
    assert "station aliases not loaded (ValidationError)" in caplog.text
    unparsable = tmp_path / "unparsable.yaml"
    unparsable.write_text("aliases: [\n", encoding="utf-8")
    assert _station_aliases(unparsable) == {}
    assert _station_aliases(tmp_path / "missing.yaml") == {}
    assert _station_aliases(None) == {}
    assert _station_aliases(ALIASES)["ht"] == ["Den Bosch"]


# ---- favourites --------------------------------------------------------------------------------


def fav(frm: str, to: str, label: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"fromId": frm, "toId": to}
    if label is not None:
        out["label"] = label
    return out


def test_favourites_are_stored_in_order_per_account_and_flag_unknown_stations(
    fixture_dir: Path, fixture_snapshot: Path
) -> None:
    ids = ids_by_code(fixture_snapshot)
    with running_app(fixture_dir) as (client, _):
        assert client.get("/api/favourites", headers=AUTH).json() == {"favourites": []}
        items = [
            fav(ids["sdm"], ids["ut"], "Werk"),
            fav(ids["ut"], ids["sdm"]),
            fav("stoparea:gone", ids["ut"], "Oud"),
        ]
        r = client.put("/api/favourites", json={"favourites": items}, headers=AUTH)
        assert r.status_code == 200, r.text
        FavouritesView.model_validate_json(r.content)
        got = client.get("/api/favourites", headers=AUTH).json()["favourites"]
        assert [(f["fromId"], f["toId"], f.get("label")) for f in got] == [
            (ids["sdm"], ids["ut"], "Werk"),
            (ids["ut"], ids["sdm"], None),
            ("stoparea:gone", ids["ut"], "Oud"),
        ]
        assert [f["available"] for f in got] == [True, True, False]
        assert r.json() == {"favourites": got}
        # Another account sees none of them, and its own list leaves the first one's alone.
        _, other = make_account(client, "other")
        own = client.cookies.get("__Host-sprinter")
        use_session(client, other)
        assert client.get("/api/favourites", headers=AUTH).json() == {"favourites": []}
        assert (
            client.put(
                "/api/favourites", json={"favourites": [fav(ids["asd"], ids["ut"])]}, headers=AUTH
            ).status_code
            == 200
        )
        use_session(client, own)
        assert len(client.get("/api/favourites", headers=AUTH).json()["favourites"]) == 3
        # The list is replaced as a whole; an empty list clears it.
        client.put("/api/favourites", json={"favourites": items[1:2]}, headers=AUTH)
        assert len(client.get("/api/favourites", headers=AUTH).json()["favourites"]) == 1
        client.put("/api/favourites", json={"favourites": []}, headers=AUTH)
        assert client.get("/api/favourites", headers=AUTH).json() == {"favourites": []}


def test_favourites_without_a_timetable_are_unavailable(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        items = [fav("stoparea:a", "stoparea:b")]
        r = client.put("/api/favourites", json={"favourites": items}, headers=AUTH)
        assert r.json()["favourites"][0]["available"] is False


@pytest.mark.parametrize(
    "items",
    [
        [fav(f"stoparea:{i}", "stoparea:x") for i in range(21)],  # more than 20
        [fav("stoparea:a", "stoparea:a")],  # one station
        [fav("stoparea:a", "stoparea:b"), fav("stoparea:a", "stoparea:b", "again")],
        [fav("stoparea:a", "stoparea:b", "x" * 41)],
        [fav("stoparea:a", "stoparea:b", "")],
        [fav("stoparea:a", "stoparea:b", " Werk")],
        [fav("stoparea:a", "stoparea:b", "We\nrk")],
        [fav("stoparea:a", "stoparea:b", "Werk\u202e")],  # a bidirectional override
        [fav("stoparea:a", "stoparea:b", "Wer\u200bk")],  # a zero-width space
        [fav("stoparea:a", "stoparea:b", "W\u200dk")],  # a zero-width joiner
        [fav("stoparea:a", "stoparea:b", "Werk\ue000")],  # private use
        [fav("stoparea:a", "stoparea:b", "Werk\u0378")],  # unassigned
        [fav("stoparea:a", "stoparea:b", "Werk\ufdd0")],  # a noncharacter
        [fav("stoparea:a", "stoparea:b", "\u3164")],  # the Hangul filler, alone
        [fav("stoparea:a", "stoparea:b", "Werk\u2800")],  # the blank Braille pattern
        [fav("stoparea:a", "stoparea:b", "Werk\u115f")],
        [fav("stoparea:a", "stoparea:b", "Werk\uffa0")],
        [fav("stoparea:a", "stoparea:b", "We\u0301\u0301\u0301rk")],  # three marks on one e
        [fav("stoparea a", "stoparea:b")],
        [fav("stoparea:a" + "x" * 100, "stoparea:b")],
        [{"fromId": "stoparea:a", "toId": "stoparea:b", "extra": 1}],
        [{"fromId": 1, "toId": "stoparea:b"}],
    ],
)
def test_favourites_are_validated(tmp_path: Path, items: list[dict[str, Any]]) -> None:
    with running_app(tmp_path) as (client, _):
        r = client.put("/api/favourites", json={"favourites": items}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (422, "invalid-request")
        assert client.get("/api/favourites", headers=AUTH).json() == {"favourites": []}


def test_twenty_favourites_with_long_labels_fit_the_body_limit(tmp_path: Path) -> None:
    items = [
        fav(f"stoparea:{i:02d}" + "x" * 80, "stoparea:to" + "y" * 80, "é" * 40) for i in range(20)
    ]
    with running_app(tmp_path) as (client, _):
        r = client.put("/api/favourites", json={"favourites": items}, headers=AUTH)
        assert r.status_code == 200, r.text
        assert len(r.json()["favourites"]) == 20


def test_favourites_and_settings_count_as_writes(tmp_path: Path) -> None:
    limits = Limits.build(LimitSettings(writes_per_account_minute=3))
    with running_app(tmp_path, limits=limits) as (client, _):
        body = {"favourites": [fav("stoparea:a", "stoparea:b")]}
        for _ in range(2):
            assert client.put("/api/favourites", json=body, headers=AUTH).status_code == 200
        assert (
            client.put("/api/account/settings", json={"onboarded": True}, headers=AUTH).status_code
            == 200
        )
        r = client.put("/api/favourites", json=body, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (429, "rate-limited")
        r = client.put("/api/account/settings", json={"onboarded": False}, headers=AUTH)
        assert r.status_code == 429
        assert client.get("/api/favourites", headers=AUTH).status_code == 200  # reads still work


def test_stored_favourites_the_contract_refuses_read_as_none(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        aid = services(client).accounts.account_by_username("tester")
        assert aid is not None
        services(client).outcomes.run(
            lambda db: db.execute(
                "INSERT INTO favourites (account_id, items) VALUES (?, ?)", (aid.id, "[{}]")
            )
        )
        assert client.get("/api/favourites", headers=AUTH).json() == {"favourites": []}


# ---- onboarding --------------------------------------------------------------------------------


NO_SETTINGS = {"onboarded": False, "excludedModes": []}


def test_the_onboarding_setting_is_per_account(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        assert client.get("/api/account/settings", headers=AUTH).json() == NO_SETTINGS
        r = client.put("/api/account/settings", json={"onboarded": True}, headers=AUTH)
        seen = {**NO_SETTINGS, "onboarded": True}
        assert r.status_code == 200 and r.json() == seen
        AccountSettings.model_validate_json(r.content)
        assert client.get("/api/account/settings", headers=AUTH).json() == seen
        _, other = make_account(client, "other")
        use_session(client, other)
        assert client.get("/api/account/settings", headers=AUTH).json() == NO_SETTINGS
        for bad in ({"onboarded": "true"}, {"onboarded": 1}, {}, {"onboarded": True, "x": 1}):
            r = client.put("/api/account/settings", json=bad, headers=AUTH)
            assert (r.status_code, r.json()["code"]) == (422, "invalid-request")


def test_the_modes_left_out_are_per_account_and_change_only_when_named(tmp_path: Path) -> None:
    """Decision D34: the modes an account leaves out of its searches are stored with it; a
    ``PUT`` changes only the settings it names, and at least one mode stays on."""
    with running_app(tmp_path) as (client, _):
        svc = services(client)
        me = account_id(client)
        r = client.put(
            "/api/account/settings", json={"excludedModes": ["tram", "bus"]}, headers=AUTH
        )
        assert r.status_code == 200
        assert r.json() == {"onboarded": False, "excludedModes": ["bus", "tram"]}
        # Finishing the walkthrough keeps the modes; the modes keep the walkthrough.
        r = client.put("/api/account/settings", json={"onboarded": True}, headers=AUTH)
        assert r.json() == {"onboarded": True, "excludedModes": ["bus", "tram"]}
        r = client.put("/api/account/settings", json={"excludedModes": []}, headers=AUTH)
        assert r.json() == {"onboarded": True, "excludedModes": []}
        assert svc.accounts.row_counts(me)["settings"] == 0  # no row for "every mode"
        client.put("/api/account/settings", json={"excludedModes": ["metro"]}, headers=AUTH)
        export = AccountExport.model_validate_json(client.get("/api/account/export").content)
        assert export.settings.excluded_modes == ["metro"]
        _, other = make_account(client, "other")
        use_session(client, other)
        assert client.get("/api/account/settings", headers=AUTH).json() == NO_SETTINGS
        every = ["rail", "metro", "tram", "bus", "ferry"]
        # 400 entries fit the 4 KiB body limit of the route; the answer stays small.
        for bad in (["bus", "bus"], ["boat"], every, "bus", [1], ["boat"] * 400):
            r = client.put("/api/account/settings", json={"excludedModes": bad}, headers=AUTH)
            assert (r.status_code, r.json()["code"]) == (422, "invalid-request"), bad
            assert len(r.json().get("fields") or []) <= 5
        assert client.get("/api/account/settings", headers=AUTH).json() == NO_SETTINGS
        # A stored value the contract refuses reads as none left out (every mode searched).
        svc.outcomes.run(
            lambda db: db.execute(
                "UPDATE settings SET value = ? WHERE account_id = ? AND key = 'excluded-modes'",
                ('["boat"]', me),
            )
        )
        assert svc.accounts.settings(me).excluded_modes == []


def test_at_least_one_mode_of_the_timetable_in_service_stays_on(tmp_path: Path) -> None:
    """Decision D34: leaving out every mode the timetable holds is refused, even when the
    contract's other modes would remain."""
    install_snapshot(tmp_path, SAMPLE, SAMPLE_ID)
    with running_app(tmp_path) as (client, host):
        loaded = host.loaded()
        assert loaded is not None
        timetable = sorted(loaded.modes)
        assert timetable and set(timetable) < {"rail", "metro", "tram", "bus", "ferry"}
        r = client.put("/api/account/settings", json={"excludedModes": timetable}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (422, "invalid-request")
        assert r.json()["fields"] == ["body.excludedModes"]
        assert client.get("/api/account/settings", headers=AUTH).json() == NO_SETTINGS
        kept = timetable[1:]
        r = client.put("/api/account/settings", json={"excludedModes": kept}, headers=AUTH)
        assert r.status_code == 200 and r.json()["excludedModes"] == kept


def test_routes_need_a_session(tmp_path: Path) -> None:
    with running_app(tmp_path, signed_in=False) as (client, _):
        for method, path in (
            ("GET", "/api/favourites"),
            ("PUT", "/api/favourites"),
            ("GET", "/api/account/settings"),
            ("PUT", "/api/account/settings"),
        ):
            r = client.request(method, path, json={}, headers=AUTH)
            assert (r.status_code, r.json()["code"]) == (401, "signed-out")


# ---- the database --------------------------------------------------------------------------------


def test_a_schema_3_database_is_backed_up_and_gains_favourites_and_onboarded(
    tmp_path: Path,
) -> None:
    path = tmp_path / "sprinter.db"
    store = OutcomeStore(path)
    store.run(lambda db: db.execute("SELECT 1"))
    store.close()
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("DROP TABLE favourites")
        conn.execute("ALTER TABLE accounts DROP COLUMN onboarded")
        conn.execute("PRAGMA user_version = 3")
        conn.commit()
    assert SCHEMA_VERSION == 4
    reopened = OutcomeStore(path)
    reopened.run(lambda db: db.execute("SELECT 1"))
    reopened.close()
    assert backup_path(path, 3).is_file()
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
        columns = {row[1] for row in conn.execute("PRAGMA table_info(accounts)")}
        assert "onboarded" in columns
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
        assert "favourites" in tables
    with closing(sqlite3.connect(backup_path(path, 3))) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3


# ---- headers -----------------------------------------------------------------------------------


def test_the_app_may_ask_for_the_position_on_its_own_pages_only(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        for path in ("/healthz", "/api/favourites"):
            policy = client.get(path, headers=AUTH).headers["Permissions-Policy"]
            assert "geolocation=(self)" in policy.split(", ")
            assert "camera=()" in policy and "microphone=()" in policy


def test_station_option_model_accepts_what_the_view_writes() -> None:
    snap = (
        network()
        .station("a", "A", ["1"])
        .station("b", "B", ["1"])
        .trip("IC 1", [("a", "1", "08:00"), ("b", "1", "08:10")])
        .build()
        .snapshot
    )
    complexes = (Complex("stoparea:a", "A", 52.0, 5.0, "a", None), snap.complexes[1])
    options = station_options(replace(snap, complexes=complexes))
    assert len(options) == 2
    for option in options:
        StationOption.model_validate(option)


def test_labels_may_hold_accents_and_up_to_two_marks_per_letter(tmp_path: Path) -> None:
    labels = ["Café", "Cafe\u0301", "Ve\u0301\u0302n", "Ελλάδα", "Thuis \U0001f3e0", "Werk – Zuid"]
    items = [fav(f"stoparea:{i}", "stoparea:x", label) for i, label in enumerate(labels)]
    with running_app(tmp_path) as (client, _):
        r = client.put("/api/favourites", json={"favourites": items}, headers=AUTH)
        assert r.status_code == 200, r.text
        assert [f["label"] for f in r.json()["favourites"]] == labels


def test_the_export_holds_only_the_accounts_own_favourites(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        mine = {"favourites": [fav("stoparea:a", "stoparea:b", "Mine")]}
        assert client.put("/api/favourites", json=mine, headers=AUTH).status_code == 200
        _, other = make_account(client, "other")
        use_session(client, other)
        theirs = {"favourites": [fav("stoparea:c", "stoparea:d", "Theirs")]}
        assert client.put("/api/favourites", json=theirs, headers=AUTH).status_code == 200
        body = client.get("/api/account/export").content
        export = AccountExport.model_validate_json(body)
        assert [f.label for f in export.favourites] == ["Theirs"]
        assert b"Mine" not in body


def test_deleting_an_account_deletes_its_favourites_and_settings(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        svc = services(client)
        gone, _ = make_account(client, "gone")
        kept, _ = make_account(client, "kept")
        for who in (gone, kept):
            svc.accounts.put_favourites(
                who.id, [Favourite(from_id="stoparea:a", to_id="stoparea:b")]
            )
            svc.accounts.put_settings(
                who.id, AccountSettingsUpdate(onboarded=True, excluded_modes=["bus"])
            )
        assert svc.accounts.row_counts(gone.id)["settings"] == 1
        assert svc.accounts.delete_account(None, gone.id, svc.now())
        assert svc.accounts.row_counts(gone.id)["settings"] == 0
        assert svc.accounts.row_counts(gone.id)["favourites"] == 0
        assert svc.accounts.row_counts(kept.id)["favourites"] == 1
        assert svc.accounts.settings(kept.id).onboarded is True


def test_an_account_with_favourites_or_the_walkthrough_seen_is_not_unused(tmp_path: Path) -> None:
    """The admin's bulk action takes only unused accounts: no outcomes, no favourites, the
    first-run walkthrough not finished."""
    with running_app(tmp_path) as (client, _):
        svc = services(client)
        admin = account_id(client)
        plain, _ = make_account(client, "plain")
        keeps, _ = make_account(client, "keeps")
        seen, _ = make_account(client, "seen")
        svc.accounts.put_favourites(keeps.id, [Favourite(from_id="stoparea:a", to_id="stoparea:b")])
        svc.accounts.put_settings(seen.id, AccountSettingsUpdate(onboarded=True))
        assert svc.accounts.bulk(admin, "disable", 0, 2**40, svc.now()) == [plain.id]
        assert svc.accounts.bulk(admin, "delete", 0, 2**40, svc.now()) == [plain.id]
        svc.accounts.put_favourites(keeps.id, [])  # an emptied list is no favourites
        assert svc.accounts.row_counts(keeps.id)["favourites"] == 0
        assert svc.accounts.bulk(admin, "delete", 0, 2**40, svc.now()) == [keeps.id]
        assert svc.accounts.account(seen.id) is not None


def test_reading_favourites_settings_and_station_options_counts_as_reads(
    fixture_dir: Path,
) -> None:
    limits = Limits.build(LimitSettings(reads_per_account_minute=3))
    paths = ("/api/favourites", "/api/account/settings", "/api/station-options")
    with running_app(fixture_dir, limits=limits) as (client, _):
        for path in paths:
            assert client.get(path, headers=AUTH).status_code == 200
        for path in paths:
            r = client.get(path, headers=AUTH)
            assert (r.status_code, r.json()["code"]) == (429, "rate-limited")


def test_station_options_are_gzipped_once_and_sent_as_they_are(fixture_dir: Path) -> None:
    with running_app(fixture_dir) as (client, host):
        loaded = host.loaded()
        assert loaded is not None
        assert gzip.decompress(loaded.station_options_gzip) == loaded.station_options
        r = client.get("/api/station-options", headers={**AUTH, "Accept-Encoding": "gzip"})
        assert r.headers["content-encoding"] == "gzip"
        assert "Accept-Encoding" in r.headers["vary"]
        assert r.content == loaded.station_options  # httpx decodes it
        assert int(r.headers["content-length"]) == len(loaded.station_options_gzip)
        plain = client.get("/api/station-options", headers={**AUTH, "Accept-Encoding": "identity"})
        assert "content-encoding" not in plain.headers
        assert plain.content == loaded.station_options
        assert "Accept-Encoding" in plain.headers["vary"]
        assert plain.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    ("header", "gzipped"),
    [
        ("gzip", True),
        ("gzip, deflate, br", True),
        ("br;q=1.0, gzip;q=0.5", True),
        ("*", True),
        ("GZIP", True),
        ("gzip;q=0", False),
        ("identity", False),
        ("", False),
        ("gzip;q=nonsense", False),
        ("deflate, *;q=0", False),
    ],
)
def test_accept_encoding_is_read_with_its_weights(header: str, gzipped: bool) -> None:
    assert accepts_gzip(header) is gzipped


def test_duplicate_keys_and_deep_nesting_in_yaml(tmp_path: Path) -> None:
    with pytest.raises(yaml.YAMLError, match="found the key 'ut' twice"):
        load_yaml("aliases:\n  ut: [a]\n  ut: [b]\n")
    deep = tmp_path / "deep.yaml"
    deep.write_text("aliases:\n  ut: " + "[" * 5000 + "]" * 5000 + "\n", encoding="utf-8")
    assert _station_aliases(deep) == {}


def test_station_options_add_the_names_of_merged_stop_areas() -> None:
    """Decision D31: a complex's other names follow its configured aliases, each once, and never
    repeat its own name."""
    net = (
        network()
        .station("b", "Bergen", ["1"], iff_code="BGN")
        .station("a", "Alkmaar", ["1"])
        .trip("SPR 1", [("b", "1", "08:00"), ("a", "1", "08:10")])
        .build()
    )
    snap = net.snapshot
    named = replace(
        snap,
        complexes=(
            replace(
                snap.complexes[0],
                lat=52.0,
                lon=4.5,
                other_names=("Bergen Busstation", "berg", "Bergen", "Bergen Busstation"),
            ),
            snap.complexes[1],
        ),
    )
    (option,) = [o for o in station_options(named, {"bgn": ["Berg"]}) if o["name"] == "Bergen"]
    assert option["aliases"] == ["Berg", "Bergen Busstation"]


def test_a_ride_shows_its_line_and_a_train_only_one_with_a_digit() -> None:
    """Decision D33: GTFS route_short_name; a train's only when it holds a digit."""
    assert line_of("rail", "IC37") == "IC37"
    assert line_of("rail", "RB51") == "RB51"
    assert line_of("rail", "Sprinter") is None
    assert line_of("rail", "Intercity") is None
    assert line_of("rail", "ICE") is None
    assert line_of("metro", "A") == "A"
    assert line_of("tram", " 9 ") == "9"
    assert line_of("bus", "Flex") == "Flex"
    assert line_of("bus", "") is None
    assert line_of("bus", None) is None
