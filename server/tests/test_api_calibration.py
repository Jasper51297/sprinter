"""The learning loop on the server, per account: the setting, the fit after outcome changes, the
engine it builds, /api/calibration, and the calibration parts of /api/status and /api/search."""

from __future__ import annotations

import dataclasses
import os
import sqlite3
import stat
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api_helpers import (
    AUTH,
    FIXTURE_GTFS,
    ORIGIN,
    STATIONS,
    account_id,
    bare_account,
    install_delay_model,
    install_snapshot,
    make_account,
    running_app,
    use_session,
)
from sprinter_api import calibration as calibration_module
from sprinter_api import engine_host
from sprinter_api import outcomes as outcomes_module
from sprinter_api.calibration import DEFAULT_SETTINGS, acceptable, read_settings
from sprinter_api.engine_host import HostOptions, Loaded, default_warmup
from sprinter_api.outcomes import SCHEMA_VERSION, UNCLAIMED, OutcomeStore, StoreError
from sprinter_contracts.calibration import CalibrationSettings, CalibrationView
from sprinter_contracts.modes import load_mode_config
from sprinter_contracts.outcome import BREAKDOWN_TERMS as BREAKDOWN
from sprinter_contracts.search import SearchView, StatusView
from sprinter_data.snapshot.build import ensure_snapshot
from sprinter_data.verify.load import load_snapshot
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.serialize import to_json
from sprinter_engine.time_ams import time_bucket
from sprinter_engine.transfer import TransferInputError
from sprinter_engine.types import CalibrationState, PairCalibrationEntry, PersonalCalibration

REPO = Path(__file__).resolve().parents[2]
MONDAY_0800 = 1797231600  # 2026-12-14 08:00 Europe/Amsterdam
LOGGED = MONDAY_0800 + 1800
RUNNING = to_json(DEFAULT_PROFILES["running"])
QUICK = HostOptions(calibration_debounce_s=0.0, calibration_min_interval_s=0.0)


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
    kw.setdefault("clock", lambda: LOGGED)
    return running_app(data_dir, sprinter_stations_dir=STATIONS, **kw)


def search(client: Any) -> dict[str, Any]:
    stations = {o["code"]: o["id"] for o in client.get("/api/station-options", headers=AUTH).json()}
    body = {
        "from": stations["sdm"],
        "to": stations["ut"],
        "departAfter": MONDAY_0800,
        "profileId": "running",
    }
    r = client.post("/api/search", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    SearchView.model_validate_json(r.content)
    return r.json()  # type: ignore[no-any-return]


def first_bet(view: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The tight transfer of the bet with the best chance (Rotterdam Centraal 6 -> 14 at 09:03 in
    the fixture search) and the ride that arrives there. Bets come in departure order (decision
    M17), so the best chance picks the same bet whatever the order."""
    bets = sorted(
        view["result"]["aggressive"], key=lambda it: -((it["bet"] or {}).get("pMake") or -1)
    )
    for it in bets:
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
    own = leg["personalNeeded"]["breakdown"]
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
                "personal": {
                    "movement_s": own["onPlatform"] + own["horizontal"] + own["vertical"],
                    "fixed_s": own["alight"] + own["gates"],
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
    bare_account(store, "acc")
    assert store.list_outcomes("acc") == []
    assert read_settings(store, "acc") == DEFAULT_SETTINGS
    store.put_setting("acc", "calibration", '{"enabled": false, "learnFrom": 5}')
    assert read_settings(store, "acc") == CalibrationSettings(enabled=False, learn_from=5)
    assert read_settings(store, "other") == DEFAULT_SETTINGS  # per account
    store.put_setting("acc", "calibration", '{"enabled": "maybe"}')
    assert read_settings(store, "acc") == DEFAULT_SETTINGS  # a broken value counts as the default
    store.close()
    check = sqlite3.connect(path)
    assert check.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 4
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
        assert not host.calibration_behind(account_id(client))

        status = StatusView.model_validate_json(client.get("/api/status", headers=AUTH).content)
        assert status.calibration.in_use and status.calibration.outcomes_used == 12
        assert status.calibration.learning == "on" and not status.calibration.updating

        view = calibration(client)
        assert view["inUse"] and view["outcomes"] == view["outcomesUsed"] == 12
        # One pair says nothing about your pace in general: the pair's correction carries it.
        assert view["overall"]["factor"] == 1
        running = next(p for p in view["profiles"] if p["profileId"] == "running")
        assert running["outcomes"] == 12 and running["factor"] == 1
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
        learned_line = next(
            a for a in after["needed"]["assumptions"] if a["code"].startswith("learned.")
        )
        assert learned_line["text"].startswith(
            "includes a correction learned from your logged outcomes: speed ×"
        )
        assert learned_line["params"]["pairOutcomes"] == 12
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

    options = HostOptions(calibration_debounce_s=1.0, calibration_min_interval_s=0.0)
    with app(data_dir, options=options, warmup=warmup) as (client, host):
        plain = search(client)
        post(client, outcome(plain, "first"))
        host.wait_idle(120)
        # The search builds the account's engine and keeps it.
        assert search(client)["calibration"] == {"used": True, "outcomes": 1}
        assert account_id(client) in host._engines
        fits = []
        learn = host._learn

        def counting(*args: Any) -> Any:
            fits.append(1)
            return learn(*args)

        host._learn = counting  # type: ignore[method-assign]
        blocking["on"] = True
        for i in range(5):  # within the debounce: one fit
            post(client, outcome(plain, f"o{i}"))
        assert warming.wait(60)  # the refit replaces the kept engine, warmed up first
        assert host.calibration_behind(account_id(client))
        # While the new engine warms up, the account's engine in use answers.
        assert search(client)["calibration"] == {"used": True, "outcomes": 1}
        assert client.get("/api/status", headers=AUTH).json()["calibration"]["updating"] is True
        release.set()
        host.wait_idle(120)
        assert len(fits) == 1
        assert search(client)["calibration"] == {"used": True, "outcomes": 6}
        blocking["on"] = False


def test_a_fit_that_changes_nothing_keeps_the_engine(data_dir: Path) -> None:
    with app(data_dir) as (client, host):
        aid = account_id(client)
        plain = search(client)
        post(client, outcome(plain, "a"))
        host.wait_idle(120)
        loaded = host.loaded()
        assert loaded is not None
        first = host.planner(aid, loaded)
        assert first.calibration is not None and first.engine is not loaded.engine
        client.put(
            "/api/calibration/settings", json={"enabled": True, "learnFrom": None}, headers=AUTH
        )
        host.wait_idle(120)
        again = host.planner(aid, loaded)
        assert again.engine is first.engine and again.summary is not first.summary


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

        def changed(rid: str, code: str, movement: float | None) -> dict[str, Any]:
            body = outcome(plain, rid, spare=30)
            body["record"]["live"].update(
                platform_code=code, platform_changed=True, movement_s=movement
            )
            return body

        def official(rid: str, personal: bool) -> dict[str, Any]:
            body = outcome(plain, rid)
            predicted = body["record"]["predicted"]
            predicted.update(
                needed_s=180, breakdown={**dict.fromkeys(BREAKDOWN, 0), "reserve": 180}
            )
            if not personal:
                del predicted["personal"]
            return body

        for body in (
            changed("moved", str(other.code), 95.0),
            changed("no-estimate", str(other.code), None),
            changed("lost", "99z", 95.0),
            official("official", personal=True),
            official("guessed", personal=False),
        ):
            post(client, body)
        host.wait_idle(120)
        view = calibration(client)
        assert view["outcomesUsed"] == 2
        assert view["leftOut"] == [
            {"reason": "no-estimate-for-new-platform", "outcomes": 1},
            {"reason": "no-profile-estimate", "outcomes": 1},
            {"reason": "platform-unknown", "outcomes": 1},
        ]
        pairs = {
            p["toPlatform"]["code"]: p for station in view["stations"] for p in station["pairs"]
        }
        moved = pairs[other.code]
        assert moved["outcomes"] == 1 and moved["timed"] == 1 and moved["corrections"]
        # The official-time outcome with your estimate counts; the ones left out stay in the
        # history on the logged pair.
        logged = pairs[to_code]
        assert logged["outcomes"] == 4 and len(logged["corrections"]) == 1
        assert logged["corrections"][0]["outcomes"] == 1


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
            assert not host.calibration_behind(account_id(client))
            view = calibration(client)
            assert view["outcomesUsed"] == 10
            return float(view["stations"][0]["pairs"][0]["corrections"][0]["correctionS"])

    with_live, without = pair_correction(True), pair_correction(False)
    assert with_live > without > 0


def test_an_unreadable_outcome_log_leaves_the_engine_uncalibrated(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with app(data_dir) as (client, _):

        def unreadable(self: OutcomeStore, account: str, **kw: Any) -> Any:
            raise StoreError("outcome database cannot be read (DatabaseError)")

        monkeypatch.setattr(OutcomeStore, "record_pages", unreadable)
        view = search(client)
        assert view["calibration"] == {"used": False, "outcomes": 0}
        status = client.get("/api/status", headers=AUTH).json()["calibration"]
        assert status["learning"] == "unavailable" and not status["inUse"]
        r = client.get("/api/calibration", headers=AUTH)
        assert r.status_code == 503 and r.json()["code"] == "failed"


def test_an_unreadable_database_answers_503_and_keeps_the_service_up(data_dir: Path) -> None:
    (data_dir / "sprinter.db").mkdir()  # SQLite cannot open a directory
    with app(data_dir, signed_in=False) as (client, host):
        assert host.state == "ready"
        use_session(client, "x" * 43)
        r = client.post("/api/search", json={}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (503, "failed")
        assert client.get("/healthz").status_code == 200


# ---- robustness -------------------------------------------------------------------------------


def test_a_refused_calibration_leaves_searches_working(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The engine refuses the state (as it would a value that is not finite): searches go on
    without calibration, after a fit and after a restart, and the view says so."""
    real = engine_host.create_transfer_models

    def refusing(snapshot: Any, stations: Any = None, calibration: Any = None) -> Any:
        if calibration is not None:
            raise TransferInputError("calibration for profile 'running' is invalid")
        return real(snapshot, stations)

    monkeypatch.setattr(engine_host, "create_transfer_models", refusing)
    with app(data_dir) as (client, host):
        plain = search(client)
        post(client, outcome(plain, "a"))
        host.wait_idle(120)
        assert not host.calibration_behind(account_id(client))
        view = calibration(client)
        assert view["refused"] and not view["inUse"] and view["outcomesUsed"] == 1
        assert search(client)["calibration"] == {"used": False, "outcomes": 0}
    # A restart (or a new timetable) with the same log: the engine is built without it.
    with app(data_dir) as (client, host):
        assert host.state == "ready"
        assert search(client)["result"] == plain["result"]
        assert client.get("/api/status", headers=AUTH).json()["calibration"]["inUse"] is False


@pytest.mark.filterwarnings("ignore:invalid value encountered:RuntimeWarning")
def test_a_fit_that_is_not_finite_is_refused(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sprinter_data.calibration import normal

    with app(data_dir) as (client, host):
        plain = search(client)
        monkeypatch.setattr(
            normal,
            "mean_below",
            lambda z: [float("nan")] * len(z),  # type: ignore[misc]
        )
        post(client, outcome(plain, "a", spare=None))  # room without seconds: uses mean_below
        host.wait_idle(120)
        view = calibration(client)  # never a 500: the refused fit shows the model as it is
        assert view["refused"] and view["overall"]["factor"] == 1
        assert all(not p["corrections"] for s in view["stations"] for p in s["pairs"])
        assert search(client)["calibration"]["used"] is False


@pytest.mark.allows_server_errors
def test_a_failing_fit_is_retried_with_back_off_not_in_a_loop(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    options = HostOptions(
        calibration_debounce_s=0.0,
        calibration_min_interval_s=0.0,
        calibration_retry_s=0.4,
        calibration_retry_max_s=0.8,
    )
    with app(data_dir, options=options) as (client, host):
        plain = search(client)
        fits: list[int] = []
        learn_ = host._learn

        def counting(*args: Any) -> Any:
            fits.append(1)
            return learn_(*args)

        def failing(*args: Any) -> Any:
            raise RuntimeError("the fit failed")

        host._learn = counting  # type: ignore[method-assign]
        monkeypatch.setattr(engine_host, "learn", failing)
        post(client, outcome(plain, "a"))
        host.wait_idle(120)
        assert len(fits) == 1  # no immediate retry
        assert not host.calibration_behind(account_id(client))  # handled: it waits for its retry
        assert search(client)["calibration"]["used"] is False  # the engine in service answers
        time.sleep(2.0)
        assert 2 <= len(fits) <= 5  # retries after 0.4 s, then every 0.8 s
        # Once building works again, the retry succeeds and calibration is in use.
        monkeypatch.undo()
        time.sleep(1.2)
        host.wait_idle(120)
        assert search(client)["calibration"] == {"used": True, "outcomes": 1}


def test_an_unchanged_log_keeps_its_engine_as_time_passes(data_dir: Path) -> None:
    now = [LOGGED]
    with app(data_dir, clock=lambda: now[0]) as (client, host):
        aid = account_id(client)
        plain = search(client)
        for i in range(5):
            post(client, outcome(plain, f"o{i}"))
        host.wait_idle(120)
        loaded = host.loaded()
        assert loaded is not None
        first = host.planner(aid, loaded)
        assert first.calibration is not None
        now[0] += 3600  # an hour later every weight is a little smaller
        settings = {"enabled": True, "learnFrom": None}
        client.put("/api/calibration/settings", json=settings, headers=AUTH)
        host.wait_idle(120)
        again = host.planner(aid, loaded)
        assert again.summary is not first.summary
        assert again.engine is first.engine


def test_outcome_numbers_have_physical_bounds(tmp_path: Path, fixture_snapshot: Path) -> None:
    with running_app(tmp_path) as (client, _):
        for path, value in (
            (("predicted", "available_s"), 1e300),
            (("predicted", "available_s"), -86_401),
            (("predicted", "needed_s"), 86_401),
            (("predicted", "breakdown", "horizontal"), 1e30),
            (("live", "available_s"), 1e300),
            (("live", "movement_s"), -1),
            (("predicted", "personal", "movement_s"), 86_401),
        ):
            body: dict[str, Any] = {
                "record": {
                    "id": "b",
                    "at": LOGGED,
                    "transfer": {
                        "complex_id": "stoparea:1",
                        "from_platform_id": "a",
                        "to_platform_id": "b",
                        "inbound_trip_id": "x@20261214",
                        "onward_trip_id": "y@20261214",
                        "service_date": "20261214",
                    },
                    "profile_id": "running",
                    "predicted": {
                        "needed_s": 60,
                        "available_s": 120,
                        "breakdown": {"alight": 8},
                        "personal": {"movement_s": 40, "fixed_s": 8},
                    },
                    "outcome": "room",
                    "live": {
                        "platform_code": None,
                        "platform_changed": False,
                        "available_s": 120,
                        "needed_s": None,
                        "movement_s": None,
                    },
                },
                "display": None,
            }
            target = body["record"]
            for part in path[:-1]:
                target = target[part]
            target[path[-1]] = value
            r = client.post("/api/outcomes", json=body, headers=AUTH)
            assert r.status_code == 422, path


def _older_database(path: Path, version: int, rows: int = 2) -> None:
    """A database at schema ``version`` with an outcomes table holding ``rows`` rows."""
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE outcomes (id TEXT PRIMARY KEY NOT NULL, at INTEGER NOT NULL,"
                 " record TEXT NOT NULL, display TEXT)")  # fmt: skip
    conn.executemany(
        "INSERT INTO outcomes VALUES (?, ?, '{}', NULL)", [(f"r{i}", i) for i in range(rows)]
    )
    conn.execute(f"PRAGMA user_version = {version:d}")
    conn.commit()
    conn.close()


def _rows(path: Path) -> list[tuple[str]]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT id FROM outcomes ORDER BY id").fetchall()
    finally:
        conn.close()


def _version(path: Path) -> int:
    conn = sqlite3.connect(path)
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


@pytest.mark.parametrize("old", [1, 2, 7])
def test_the_backup_is_a_checked_copy_for_any_older_version(tmp_path: Path, old: int) -> None:
    path = tmp_path / "sprinter.db"
    _older_database(path, old)
    conn = sqlite3.connect(path)
    target = outcomes_module.backup_before_migration(conn, path, old)
    assert target == outcomes_module.backup_path(path, old) == tmp_path / f"sprinter.schema{old}.db"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert (_version(target), _rows(target)) == (old, [("r0",), ("r1",)])
    assert sorted(p.name for p in tmp_path.iterdir()) == ["sprinter.db", target.name]
    # A valid copy is kept as it is ...
    inode = target.stat().st_ino
    outcomes_module.backup_before_migration(conn, path, old)
    assert target.stat().st_ino == inode
    # ... an empty or cut-short one counts as missing and is written again.
    for broken in (b"", target.read_bytes()[:1000]):
        target.write_bytes(broken)
        outcomes_module.backup_before_migration(conn, path, old)
        assert (_version(target), _rows(target)) == (old, [("r0",), ("r1",)])
    # A copy of another state of the log (fewer rows) is written again too.
    conn.execute("INSERT INTO outcomes VALUES ('r9', 9, '{}', NULL)")
    conn.commit()
    outcomes_module.backup_before_migration(conn, path, old)
    assert len(_rows(target)) == 3
    conn.close()


def test_migrating_the_database_keeps_a_copy_of_the_old_one(tmp_path: Path) -> None:
    old = SCHEMA_VERSION - 1
    path = tmp_path / "sprinter.db"
    _older_database(path, old)
    store = OutcomeStore(path)
    bare_account(store, "acc")
    store.put_setting("acc", "x", "1")
    assert _version(path) == SCHEMA_VERSION
    backup = outcomes_module.backup_path(path, old)
    assert (_version(backup), len(_rows(backup))) == (old, 2)
    # The backup holds the log as it was before the migration, deleted outcomes included.
    assert store.delete(UNCLAIMED, "r0")
    store.close()
    assert len(_rows(backup)) == 2


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to a read-only directory")
def test_without_a_copy_the_database_is_not_migrated_and_the_store_backs_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = SCHEMA_VERSION - 1
    folder = tmp_path / "data"
    folder.mkdir()
    path = folder / "sprinter.db"
    _older_database(path, old)
    attempts: list[int] = []
    real = outcomes_module.backup_before_migration

    def counting(conn: sqlite3.Connection, where: Path, version: int) -> Path:
        attempts.append(version)
        return real(conn, where, version)

    monkeypatch.setattr(outcomes_module, "backup_before_migration", counting)
    now = [1000.0]
    store = OutcomeStore(path, clock=lambda: now[0])
    folder.chmod(0o555)  # a read-only volume: the database opens, no copy can be written
    try:
        with pytest.raises(StoreError, match="no backup"):
            store.list_outcomes(UNCLAIMED)
        assert _version(path) == old  # not migrated without a copy
        assert not any(p.name.startswith("sprinter.schema") for p in folder.iterdir())
        # Within the back-off the background fit gets an answer at once, without a new copy.
        now[0] += 30
        with pytest.raises(StoreError, match="next attempt in 30 s"):
            store.records(UNCLAIMED, background=True)
        assert attempts == [old]
        # A request may try once early, then not again for 10 s.
        with pytest.raises(StoreError, match="no backup"):
            store.list_outcomes(UNCLAIMED)
        assert len(attempts) == 2
        now[0] += 5
        with pytest.raises(StoreError, match="next attempt"):
            store.list_outcomes(UNCLAIMED)
        assert len(attempts) == 2
        # Each failure doubles the wait (60 s, then 120 s after the second).
        with pytest.raises(StoreError, match="next attempt in 115 s"):
            store.records(UNCLAIMED, background=True)
        now[0] += 115
        with pytest.raises(StoreError, match="no backup"):
            store.records(UNCLAIMED, background=True)
        assert len(attempts) == 3
    finally:
        folder.chmod(0o755)
    now[0] += 10
    assert [o.record.id for o in store.list_outcomes(UNCLAIMED)] == []  # rows are not valid records
    store.close()
    assert len(attempts) == 4 and _version(path) == SCHEMA_VERSION


def test_a_state_outside_its_bounds_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    def state(alpha: float = 0.9, beta: float = -10, n: float = 2) -> CalibrationState:
        return CalibrationState(
            personal={"running": PersonalCalibration(alpha, 3)},
            pairs={"stoparea:1|a|b|weekend": PairCalibrationEntry(beta, 5, n)},
        )

    assert acceptable(state())
    for bad in (
        state(alpha=float("nan")),
        state(alpha=1.5),
        state(alpha=0.69),
        state(beta=180.1),
        state(beta=-30.1),
        state(n=float("inf")),
        state(n=-1),  # within the caps, but the engine's own checks refuse it
    ):
        assert not acceptable(bad)
    good = calibration_module.fit_calibration([], LOGGED, None)  # type: ignore[arg-type]
    monkeypatch.setattr(
        calibration_module,
        "fit_calibration",
        lambda *a, **k: dataclasses.replace(good, state=state(beta=500)),
    )
    learned = calibration_module.learn([], DEFAULT_SETTINGS, LOGGED, None)  # type: ignore[arg-type]
    assert learned.refused and learned.state is None


def test_a_stale_backup_with_the_same_row_count_is_written_again(tmp_path: Path) -> None:
    old = SCHEMA_VERSION - 1
    path = tmp_path / "sprinter.db"
    _older_database(path, old, rows=1)
    target = outcomes_module.backup_path(path, old)
    _older_database(target, old, rows=1)
    stale = sqlite3.connect(target)
    stale.execute("UPDATE outcomes SET record = ?", ('{"edited": true}',))
    stale.commit()
    stale.close()
    conn = sqlite3.connect(path)
    outcomes_module.backup_before_migration(conn, path, old)
    conn.close()
    check = sqlite3.connect(target)
    assert check.execute("SELECT record FROM outcomes").fetchall() == [("{}",)]
    check.close()


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to a read-only directory")
def test_a_request_retries_early_once_the_volume_is_back(tmp_path: Path) -> None:
    folder = tmp_path / "data"
    folder.mkdir()
    path = folder / "sprinter.db"
    _older_database(path, SCHEMA_VERSION - 1)
    now = [0.0]
    recovered: list[int] = []
    store = OutcomeStore(path, clock=lambda: now[0])
    store.on_recover = lambda: recovered.append(1)
    folder.chmod(0o555)
    try:
        with pytest.raises(StoreError, match="no backup"):
            store.list_outcomes(UNCLAIMED)
        now[0] = 5  # within 10 s of the last attempt: no new attempt yet
        with pytest.raises(StoreError, match="next attempt in 55 s"):
            store.list_outcomes(UNCLAIMED)
    finally:
        folder.chmod(0o755)
    now[0] = 9
    with pytest.raises(StoreError, match="next attempt"):
        store.list_outcomes(UNCLAIMED)  # still within 10 s
    now[0] = 10
    # The background fit keeps to the back-off; a request tries early and the log is back.
    with pytest.raises(StoreError, match="next attempt in 50 s"):
        store.records(UNCLAIMED, background=True)
    store.list_outcomes(UNCLAIMED)  # rows are not valid records, but the log answers again
    assert recovered == [1]
    assert _version(path) == SCHEMA_VERSION
    store.close()


def test_calibration_is_retried_when_the_outcome_log_comes_back(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The log cannot be read when the server starts: the engine plans without calibration, and
    the fit is tried again later instead of waiting for the next change."""
    real = OutcomeStore.record_pages
    calls: list[int] = []

    def flaky(self: OutcomeStore, account: str, **kw: Any) -> Any:
        calls.append(1)
        if len(calls) == 1:
            raise StoreError("outcome database unavailable")
        return real(self, account, **kw)

    monkeypatch.setattr(OutcomeStore, "record_pages", flaky)
    options = HostOptions(
        calibration_debounce_s=0.0,
        calibration_min_interval_s=0.0,
        calibration_retry_s=0.3,
        calibration_retry_max_s=0.3,
    )
    with app(data_dir, options=options) as (client, host):
        assert search(client)["calibration"]["used"] is False
        assert client.get("/api/status", headers=AUTH).json()["calibration"]["learning"] in (
            "unavailable",
            "on",
        )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            status = client.get("/api/status", headers=AUTH).json()["calibration"]
            if status["learning"] == "on":
                break
            time.sleep(0.1)
        assert status["learning"] == "on"
        assert len(calls) >= 2
        # The store tells the host when it recovers.
        assert host._outcomes is not None
        assert host._outcomes.on_recover == host._store_recovered


# ---- per account -----------------------------------------------------------------------------


def second_account(client: Any, username: str = "bob") -> TestClient:
    _, token = make_account(client, username)
    other = TestClient(client.app, base_url=ORIGIN)
    use_session(other, token)
    return other


def test_one_accounts_outcomes_do_not_change_anothers_plans(data_dir: Path) -> None:
    with app(data_dir) as (alice, host):
        plain = search(alice)
        bob = second_account(alice)
        for i in range(12):
            post(alice, outcome(plain, f"o{i}"))
        host.wait_idle(120)
        assert search(alice)["calibration"] == {"used": True, "outcomes": 12}
        theirs = search(bob)
        assert theirs["calibration"] == {"used": False, "outcomes": 0}
        assert theirs["result"] == plain["result"]
        assert calibration(bob)["outcomes"] == 0
        status = bob.get("/api/status", headers=AUTH).json()["calibration"]
        assert (status["inUse"], status["outcomesUsed"]) == (False, 0)
        # Bob's own outcomes are learned from separately; Alice's plans do not move.
        before = search(alice)
        for i in range(3):
            post(bob, outcome(plain, f"b{i}", outcome="missed", spare=None))
        host.wait_idle(120)
        assert search(bob)["calibration"] == {"used": True, "outcomes": 3}
        assert search(alice) == before


def test_calibrated_engines_are_kept_in_a_bounded_lru(data_dir: Path) -> None:
    with app(
        data_dir,
        options=HostOptions(
            calibration_debounce_s=0.0, calibration_min_interval_s=0.0, calibrated_engines=1
        ),
    ) as (
        alice,
        host,
    ):
        plain = search(alice)
        bob = second_account(alice)
        post(alice, outcome(plain, "a"))
        post(bob, outcome(plain, "b", outcome="missed", spare=None))
        host.wait_idle(120)
        loaded = host.loaded()
        assert loaded is not None
        for _ in range(2):  # each search finds its own calibration, rebuilt when evicted
            a, b = search(alice), search(bob)
            assert a["calibration"]["used"] and b["calibration"]["used"]
            assert a["result"] != b["result"]
            assert len(host._engines) == 1
        # An account without calibration shares the engine in service.
        carol = second_account(alice, "carol")
        assert search(carol)["result"] == plain["result"]
        assert host.planner(account_id(alice, "carol"), loaded).engine is loaded.engine


def test_a_log_that_cannot_be_read_keeps_the_accounts_calibrated_engine(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    options = HostOptions(
        calibration_debounce_s=0.0,
        calibration_min_interval_s=0.0,
        calibration_retry_s=0.3,
        calibration_retry_max_s=0.3,
    )
    with app(data_dir, options=options) as (client, host):
        plain = search(client)
        for i in range(3):
            post(client, outcome(plain, f"o{i}"))
        host.wait_idle(120)
        assert search(client)["calibration"] == {"used": True, "outcomes": 3}
        real = OutcomeStore.record_pages

        def unreadable(self: OutcomeStore, account: str, **kw: Any) -> Any:
            raise StoreError("outcome database unavailable")

        monkeypatch.setattr(OutcomeStore, "record_pages", unreadable)
        post(client, outcome(plain, "o3"))
        host.wait_idle(120)
        assert not host.calibration_behind(account_id(client))  # waiting for its retry
        assert search(client)["calibration"] == {"used": True, "outcomes": 3}  # kept
        monkeypatch.setattr(OutcomeStore, "record_pages", real)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if search(client)["calibration"]["outcomes"] == 4:
                break
            time.sleep(0.1)
        assert search(client)["calibration"] == {"used": True, "outcomes": 4}
