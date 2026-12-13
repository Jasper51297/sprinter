"""The learning loop on the server: the setting, the fit after outcome changes, the engine it
builds, /api/calibration, and the calibration parts of /api/status and /api/search."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest

from api_helpers import (
    AUTH,
    FIXTURE_GTFS,
    STATIONS,
    install_delay_model,
    install_snapshot,
    running_app,
)
from sprinter_api.calibration import DEFAULT_SETTINGS, read_settings
from sprinter_api.engine_host import HostOptions, Loaded, default_warmup
from sprinter_api.outcomes import SCHEMA_VERSION, OutcomeStore
from sprinter_contracts.calibration import CalibrationSettings, CalibrationView
from sprinter_contracts.modes import load_mode_config
from sprinter_contracts.outcome import BREAKDOWN_TERMS as BREAKDOWN
from sprinter_contracts.search import SearchView, StatusView
from sprinter_data.snapshot.build import ensure_snapshot
from sprinter_data.verify.load import load_snapshot
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.serialize import to_json
from sprinter_engine.time_ams import time_bucket

REPO = Path(__file__).resolve().parents[2]
MONDAY_0800 = 1797231600  # 2026-12-14 08:00 Europe/Amsterdam
LOGGED = MONDAY_0800 + 1800
RUNNING = to_json(DEFAULT_PROFILES["running"])
QUICK = HostOptions(calibration_debounce_s=0.0)


@pytest.fixture(scope="session")
def fixture_snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("fixture") / "tt2027_20261214"
    ensure_snapshot(FIXTURE_GTFS, out, load_mode_config(REPO / "config/modes.yaml"))
    return out


@pytest.fixture
def data_dir(tmp_path: Path, fixture_snapshot: Path) -> Path:
    install_snapshot(tmp_path, fixture_snapshot, "tt2027_20261214")
    install_delay_model(tmp_path)
    return tmp_path


def app(data_dir: Path, **kw: Any) -> Any:
    kw.setdefault("options", QUICK)
    return running_app(data_dir, sprinter_stations_dir=STATIONS, clock=lambda: LOGGED, **kw)


def search(client: Any) -> dict[str, Any]:
    stations = {o["code"]: o["id"] for o in client.get("/api/station-options", headers=AUTH).json()}
    body = {
        "from": stations["sdm"],
        "to": stations["ut"],
        "departAfter": MONDAY_0800,
        "profile": RUNNING,
    }
    r = client.post("/api/search", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    SearchView.model_validate_json(r.content)
    return r.json()  # type: ignore[no-any-return]


def first_bet(view: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The first bet's tight transfer and the ride that arrives there."""
    for it in view["result"]["aggressive"]:
        for i, leg in enumerate(it["legs"]):
            if leg["kind"] == "transfer" and leg["tight"]:
                return leg, it["legs"][i - 1]
    raise AssertionError("the fixture search should hold a bet")


def outcome(
    view: dict[str, Any], rid: str, outcome: str = "room", spare: int | None = 80, **kw: Any
) -> dict[str, Any]:
    """A StoredOutcome for the first bet's transfer, built as the app builds it."""
    leg, ride = first_bet(view)
    lookup = view["lookup"]
    b = leg["needed"]["breakdown"]
    live = kw.pop("live", True)
    return {
        "record": {
            "id": rid,
            "at": kw.pop("at", LOGGED),
            "transfer": {
                "complex_id": lookup["complexes"][str(leg["complexIdx"])]["id"],
                "from_platform_id": lookup["platforms"][str(leg["from"]["plannedIdx"])]["id"],
                "to_platform_id": lookup["platforms"][str(leg["to"]["plannedIdx"])]["id"],
                "inbound_trip_id": lookup["trips"][str(leg["inboundTripIdx"])]["id"],
                "onward_trip_id": lookup["trips"][str(leg["onwardTripIdx"])]["id"],
                "service_date": "20261214",
                "inbound_arrival": ride["arrival"],
            },
            "profile_id": "running",
            "predicted": {
                "needed_s": leg["needed"]["seconds"],
                "available_s": leg["availableS"],
                "breakdown": {
                    "alight": b["alight"],
                    "on_platform": b["onPlatform"],
                    "horizontal": b["horizontal"],
                    "vertical": b["vertical"],
                    "gates": b["gates"],
                    "door_lead": b["doorLead"],
                    "reserve": b["reserve"],
                    "calibration": b["calibration"],
                },
            },
            "outcome": outcome,
            "spare_s": spare,
            "live": {
                "platform_code": None,
                "platform_changed": False,
                "available_s": leg["availableS"],
                "needed_s": None,
                "age_s": 4,
            }
            if live
            else None,
        },
        "display": None,
    }


def post(client: Any, body: dict[str, Any]) -> None:
    assert client.post("/api/outcomes", json=body, headers=AUTH).status_code == 201


def calibration(client: Any) -> dict[str, Any]:
    r = client.get("/api/calibration", headers=AUTH)
    assert r.status_code == 200, r.text
    CalibrationView.model_validate_json(r.content)
    return r.json()  # type: ignore[no-any-return]


def tight_leg(view: dict[str, Any]) -> dict[str, Any]:
    return first_bet(view)[0]


# ---- the setting --------------------------------------------------------------------------------


def test_the_setting_is_stored_and_checked(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        r = client.get("/api/calibration/settings", headers=AUTH)
        assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
        assert r.json() == {"enabled": True, "learnFrom": None}
        new = {"enabled": False, "learnFrom": LOGGED}
        assert client.put("/api/calibration/settings", json=new, headers=AUTH).json() == new
        assert client.get("/api/calibration/settings", headers=AUTH).json() == new
        bad_bodies = (
            {"enabled": "yes", "learnFrom": None},
            {"enabled": True, "learnFrom": "1"},
            {"enabled": True, "learnFrom": -1},
            {"enabled": True},
            {**new, "x": 1},
        )
        for bad in bad_bodies:
            r = client.put("/api/calibration/settings", json=bad, headers=AUTH)
            assert r.status_code == 422, bad
            assert "yes" not in r.text and '"x"' not in r.text
        assert client.get("/api/calibration/settings", headers=AUTH).json() == new
        # Without an engine, the view waits for one (but the setting does not).
        assert client.get("/api/calibration", headers=AUTH).status_code == 503


def test_an_older_database_gains_the_settings_table(tmp_path: Path) -> None:
    path = tmp_path / "sprinter.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE outcomes (id TEXT PRIMARY KEY NOT NULL, at INTEGER NOT NULL,"
                 " record TEXT NOT NULL, display TEXT)")  # fmt: skip
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()
    store = OutcomeStore(path)
    assert store.list_outcomes() == []
    assert read_settings(store) == DEFAULT_SETTINGS
    store.put_setting("calibration", '{"enabled": false, "learnFrom": 5}')
    assert read_settings(store) == CalibrationSettings(enabled=False, learn_from=5)
    store.put_setting("calibration", '{"enabled": "maybe"}')
    assert read_settings(store) == DEFAULT_SETTINGS  # a broken stored value counts as the default
    store.close()
    check = sqlite3.connect(path)
    assert check.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 2
    check.close()


# ---- the loop -----------------------------------------------------------------------------------


def test_outcomes_feed_back_into_the_engine(data_dir: Path) -> None:
    with app(data_dir) as (client, host):
        plain = search(client)
        assert plain["calibration"] == {"used": False, "outcomes": 0}
        before = tight_leg(plain)
        assert before["needed"]["learned"] is None
        empty = calibration(client)
        assert (empty["inUse"], empty["outcomesUsed"], empty["stations"]) == (False, 0, [])

        # Twelve times through Rotterdam 6 → 14 (120 s available, the model needs 48 s of
        # walking) with 80 s to spare: 16 s quicker than the model.
        for i in range(12):
            post(client, outcome(plain, f"o{i}"))
        host.wait_idle(120)
        assert not host.calibration_behind()

        status = StatusView.model_validate_json(client.get("/api/status", headers=AUTH).content)
        assert status.calibration.in_use and status.calibration.outcomes_used == 12
        assert status.calibration.learning == "on" and not status.calibration.updating

        view = calibration(client)
        assert view["inUse"] and view["outcomes"] == view["outcomesUsed"] == 12
        assert view["overall"]["factor"] < 1
        running = next(p for p in view["profiles"] if p["profileId"] == "running")
        assert running["outcomes"] == 12 and running["factor"] < view["overall"]["factor"]
        station = view["stations"][0]
        assert station["name"] == "Rotterdam Centraal"
        assert (station["outcomes"], station["room"], station["timed"]) == (12, 12, 12)
        assert station["medianVsModelS"] < 0  # faster than the model
        pair = station["pairs"][0]
        assert (pair["fromPlatform"]["code"], pair["toPlatform"]["code"]) == ("6", "14")
        # The bucket is the one the walk started in: the inbound train's arrival.
        arrival = first_bet(plain)[1]["arrival"]
        assert [c["bucket"] for c in pair["corrections"]] == [time_bucket(arrival)]
        assert pair["corrections"][0]["outcomes"] == 12

        learned = search(client)
        assert learned["calibration"] == {"used": True, "outcomes": 12}
        after = tight_leg(learned)
        assert after["needed"]["seconds"] < before["needed"]["seconds"]
        assert after["needed"]["learned"]["pairOutcomes"] == 12
        assert any(
            a.startswith("includes a correction learned from your logged outcomes: speed ×")
            for a in after["needed"]["assumptions"]
        )
        # The fixed terms are untouched (decision M14).
        for term in ("alight", "gates", "doorLead", "reserve"):
            assert after["needed"]["breakdown"][term] == before["needed"]["breakdown"][term]

        # Off: searches use the model as it is again, exactly; what was learned stays visible.
        off = {"enabled": False, "learnFrom": None}
        client.put("/api/calibration/settings", json=off, headers=AUTH)
        host.wait_idle(120)
        unlearned = search(client)
        assert unlearned["calibration"] == {"used": False, "outcomes": 0}
        assert unlearned["result"] == plain["result"]
        shown = calibration(client)
        assert not shown["inUse"] and shown["settings"] == off and shown["outcomesUsed"] == 12
        assert client.get("/api/status", headers=AUTH).json()["calibration"]["learning"] == "off"

        # Reset: learn only from outcomes logged from now on; history keeps all of them.
        client.put(
            "/api/calibration/settings",
            json={"enabled": True, "learnFrom": LOGGED + 1},
            headers=AUTH,
        )
        host.wait_idle(120)
        reset = calibration(client)
        assert not reset["inUse"] and reset["outcomesUsed"] == 0
        assert reset["leftOut"] == [{"reason": "before-reset", "outcomes": 12}]
        assert reset["stations"][0]["outcomes"] == 12
        assert search(client)["result"] == plain["result"]


def test_every_kind_of_change_is_learned_from(data_dir: Path) -> None:
    with app(data_dir) as (client, host):
        plain = search(client)
        post(client, outcome(plain, "a"))
        host.wait_idle(120)
        assert calibration(client)["outcomesUsed"] == 1
        # A spare edit, a delete and an import each lead to a new fit.
        assert calibration(client)["stations"][0]["medianVsModelS"] == pytest.approx(-16, abs=1)
        r = client.patch("/api/outcomes/a", json={"spare_s": 20}, headers=AUTH)
        assert r.status_code == 200
        host.wait_idle(120)
        assert calibration(client)["stations"][0]["medianVsModelS"] == pytest.approx(44, abs=1)
        assert client.delete("/api/outcomes/a", headers=AUTH).status_code == 204
        host.wait_idle(120)
        assert calibration(client)["outcomesUsed"] == 0
        export = {
            "format_version": 1,
            "exported_at": LOGGED,
            "app_version": "test",
            "records": [outcome(plain, f"i{i}")["record"] for i in range(3)],
        }
        assert client.post("/api/outcomes/import", json=export, headers=AUTH).json()["added"] == 3
        host.wait_idle(120)
        assert calibration(client)["outcomesUsed"] == 3
        assert search(client)["calibration"] == {"used": True, "outcomes": 3}


def test_changes_are_debounced_and_searches_never_wait(data_dir: Path) -> None:
    release = threading.Event()
    warming = threading.Event()
    blocking = {"on": False}

    def warmup(loaded: Loaded) -> None:
        if blocking["on"]:
            warming.set()
            assert release.wait(60)
        default_warmup(loaded)

    options = HostOptions(calibration_debounce_s=1.0)
    with app(data_dir, options=options, warmup=warmup) as (client, host):
        plain = search(client)
        fits = []
        learn = host._learn

        def counting(*args: Any) -> Any:
            fits.append(1)
            return learn(*args)

        host._learn = counting  # type: ignore[method-assign]
        blocking["on"] = True
        for i in range(5):  # within the debounce: one fit
            post(client, outcome(plain, f"o{i}"))
        assert warming.wait(60)
        assert host.calibration_behind()
        # While the calibrated engine warms up, the one in service answers.
        assert search(client)["calibration"]["used"] is False
        assert client.get("/api/status", headers=AUTH).json()["calibration"]["updating"] is True
        release.set()
        host.wait_idle(120)
        assert len(fits) == 1
        assert search(client)["calibration"] == {"used": True, "outcomes": 5}
        # A change while a fit runs is learned from afterwards.
        blocking["on"] = False


def test_a_fit_that_changes_nothing_keeps_the_engine(data_dir: Path) -> None:
    with app(data_dir) as (client, host):
        plain = search(client)
        post(client, outcome(plain, "a"))
        host.wait_idle(120)
        loaded = host.loaded()
        assert loaded is not None
        engine = loaded.engine
        client.put(
            "/api/calibration/settings", json={"enabled": True, "learnFrom": None}, headers=AUTH
        )
        host.wait_idle(120)
        again = host.loaded()
        assert again is not None and again.engine is engine and again is not loaded


def test_official_times_and_platform_changes_are_read_with_the_model(
    data_dir: Path, fixture_snapshot: Path
) -> None:
    snap = load_snapshot(fixture_snapshot)
    with app(data_dir) as (client, host):
        plain = search(client)
        leg, _ = first_bet(plain)
        to_code = plain["lookup"]["platforms"][str(leg["to"]["plannedIdx"])]["code"]
        other = next(
            p
            for p in snap.platforms
            if p.complex_idx == leg["complexIdx"]
            and p.mode == "rail"
            and p.code is not None
            and p.code not in ("6", to_code)
        )

        def changed(rid: str, code: str) -> dict[str, Any]:
            body = outcome(plain, rid, spare=30)
            body["record"]["live"].update(platform_code=code, platform_changed=True)
            return body

        def official(rid: str, from_platform: str | None = None) -> dict[str, Any]:
            body = outcome(plain, rid)
            body["record"]["predicted"].update(
                needed_s=180, breakdown={**dict.fromkeys(BREAKDOWN, 0), "reserve": 180}
            )
            if from_platform is not None:
                body["record"]["transfer"]["from_platform_id"] = from_platform
            return body

        for body in (
            changed("moved", str(other.code)),
            changed("lost", "99z"),
            official("official"),
            official("gone", "no-such-platform"),
        ):
            post(client, body)
        host.wait_idle(120)
        view = calibration(client)
        assert view["outcomesUsed"] == 2
        assert view["leftOut"] == [
            {"reason": "no-model", "outcomes": 1},
            {"reason": "platform-unknown", "outcomes": 1},
        ]
        pairs = {
            (p["fromPlatform"]["id"], p["toPlatform"]["code"]): p
            for station in view["stations"]
            for p in station["pairs"]
        }
        moved = next(p for (_, code), p in pairs.items() if code == other.code)
        assert moved["outcomes"] == 1 and moved["timed"] == 1 and moved["corrections"]
        logged = next(
            p for (frm, code), p in pairs.items() if code == to_code and frm != "no-such-platform"
        )
        # The official-time outcome and the one whose new platform is unknown stay on the pair.
        assert logged["outcomes"] == 2 and len(logged["corrections"]) == 1
        assert logged["corrections"][0]["outcomes"] == 1
        unknown = pairs[("no-such-platform", to_code)]
        assert unknown["fromPlatform"] == {"id": "no-such-platform", "code": None, "mode": None}


def test_without_live_data_a_miss_weighs_less(tmp_path: Path, fixture_snapshot: Path) -> None:
    def pair_correction(live: bool) -> float:
        data = tmp_path / ("live" if live else "planned")
        install_snapshot(data, fixture_snapshot, "tt2027_20261214")
        install_delay_model(data)
        with app(data) as (client, host):
            plain = search(client)
            for i in range(10):
                post(client, outcome(plain, f"m{i}", outcome="missed", spare=None, live=live))
            host.wait_idle(120)
            assert not host.calibration_behind()
            view = calibration(client)
            assert view["outcomesUsed"] == 10
            return float(view["stations"][0]["pairs"][0]["corrections"][0]["correctionS"])

    with_live, without = pair_correction(True), pair_correction(False)
    assert with_live > without > 0


def test_an_unreadable_outcome_log_leaves_the_engine_uncalibrated(data_dir: Path) -> None:
    (data_dir / "sprinter.db").mkdir()  # SQLite cannot open a directory
    with app(data_dir) as (client, _):
        view = search(client)
        assert view["calibration"] == {"used": False, "outcomes": 0}
        status = client.get("/api/status", headers=AUTH).json()["calibration"]
        assert status["learning"] == "unavailable" and not status["inUse"]
        r = client.get("/api/calibration", headers=AUTH)
        assert r.status_code == 503 and r.json()["code"] == "failed"
