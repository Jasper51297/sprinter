"""Routing on the server: /api/search, /api/reestimate, /api/status, /api/station-options, the
engine host (loading, reload, warm-up, slots), overlay rules, limits and logging."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest

from api_helpers import (
    AUTH,
    FIXTURE_GTFS,
    NOW,
    ORIGIN,
    SAMPLE,
    SAMPLE_ID,
    STATIONS,
    install_delay_model,
    install_snapshot,
    make_account,
    running_app,
    use_session,
    write_overlay,
)
from sprinter_api.codegen import SAMPLE_SEARCH
from sprinter_api.codegen import main as codegen_main
from sprinter_api.engine_host import (
    EngineHost,
    HostOptions,
    Loaded,
    engine_profile,
    warmup_query,
)
from sprinter_api.errors import ApiProblem
from sprinter_api.limits import Limits, LimitSettings, RateLimiter
from sprinter_api.overlay import MAX_AGE_S, OverlayPick, OverlaySource
from sprinter_api.views import collation_key, complex_modes
from sprinter_contracts.modes import load_mode_config
from sprinter_contracts.realtime import (
    OVERLAY_FILE,
    FeedSource,
    RealtimeOverlay,
    StopUpdate,
    TripUpdate,
)
from sprinter_contracts.search import (
    DEFAULT_EARLIER_S,
    SearchView,
    StationOption,
    StatusView,
    TransferEstimate,
)
from sprinter_contracts.search import MobilityProfile as MobilityProfileContract
from sprinter_data.settings import DataPaths
from sprinter_data.snapshot.build import ensure_snapshot
from sprinter_data.verify.load import load_delay_model, load_snapshot, load_station_artefacts
from sprinter_engine import create_risk_model, create_transfer_models
from sprinter_engine.engine import create_engine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.serialize import to_json
from sprinter_engine.types import Query

REPO = Path(__file__).resolve().parents[2]
MONDAY_0800 = 1797231600  # 2026-12-14 08:00 Europe/Amsterdam
SAMPLE_1400 = 1796994000  # 2026-12-11 14:00 Europe/Amsterdam (the contract sample's day)
RUNNING = to_json(DEFAULT_PROFILES["running"])


@pytest.fixture(scope="session")
def fixture_snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The fixture timetable tt2027_20261214 as a snapshot (built in about half a second)."""
    out = tmp_path_factory.mktemp("fixture") / "tt2027_20261214"
    ensure_snapshot(FIXTURE_GTFS, out, load_mode_config(REPO / "config/modes.yaml"))
    return out


@pytest.fixture
def fixture_dir(tmp_path: Path, fixture_snapshot: Path) -> Path:
    """A data dir with the fixture snapshot current and the delay model."""
    install_snapshot(tmp_path, fixture_snapshot, "tt2027_20261214")
    install_delay_model(tmp_path)
    return tmp_path


def ids_by_code(fixture_snapshot: Path) -> dict[str, str]:
    snap = load_snapshot(fixture_snapshot)
    return {c.iff_code.lower(): c.id for c in snap.complexes if c.iff_code}


def search_body(frm: str, to: str, depart: int = MONDAY_0800, **extra: Any) -> dict[str, Any]:
    return {"from": frm, "to": to, "departAfter": depart, "profileId": "running", **extra}


# ---- search equals the engine -------------------------------------------------------------------


def test_search_equals_a_direct_engine_call(fixture_dir: Path, fixture_snapshot: Path) -> None:
    ids = ids_by_code(fixture_snapshot)
    with running_app(fixture_dir, sprinter_stations_dir=STATIONS) as (client, host):
        r = client.post("/api/search", json=search_body(ids["sdm"], ids["ut"]), headers=AUTH)
        assert r.status_code == 200, r.text
        assert r.headers["Cache-Control"] == "no-store"
        view = r.json()
        SearchView.model_validate_json(r.content)  # the contract describes the answer

        snap = load_snapshot(fixture_snapshot)
        models = create_transfer_models(snap, load_station_artefacts(STATIONS))
        risk = create_risk_model(snap, load_delay_model(fixture_dir / "models/delay-model.json"))
        query = Query(
            ids["sdm"], ids["ut"], MONDAY_0800, 3600, DEFAULT_PROFILES["running"], 3,
            earlier_s=DEFAULT_EARLIER_S,
        )  # fmt: skip
        direct = to_json(create_engine(snap, models, risk).search(query, None, NOW))
        assert view["result"] == direct
        assert view["query"] == to_json(query)
        assert view["realtime"] == {"kind": "planned", "reason": "unavailable"}
        assert direct["aggressive"], "the fixture search should hold bets"

        # The lookup names every index the itineraries use, and nothing else.
        lookup = view["lookup"]
        for it in view["result"]["baseline"] + view["result"]["aggressive"]:
            for leg in it["legs"]:
                assert str(leg["from"]["plannedIdx"]) in lookup["platforms"]
                trip = leg["tripIdx"] if leg["kind"] == "ride" else leg["onwardTripIdx"]
                assert lookup["trips"][str(trip)]["id"]
        names = {c["name"] for c in lookup["complexes"].values()}
        assert {"Schiedam Centrum", "Utrecht Centraal"} <= names
        assert host.state == "ready"


def test_sample_search_and_profiles_are_up_to_date() -> None:
    """The recorded sample is today's answer for its query (``make codegen`` rewrites it)."""
    assert codegen_main(["--check"]) == 0
    SearchView.model_validate_json(SAMPLE_SEARCH.read_bytes())


def put_profile(client: Any, **changes: Any) -> Any:
    """``PUT /api/profiles`` with the defaults and the Running profile changed."""
    profiles = [{**to_json(DEFAULT_PROFILES[p])} for p in ("relaxed", "brisk", "running", "sprint")]
    profiles[2] = {**profiles[2], **changes}
    return client.put("/api/profiles", json={"profiles": profiles}, headers=AUTH)


def test_search_requests_are_validated(fixture_dir: Path, fixture_snapshot: Path) -> None:
    ids = ids_by_code(fixture_snapshot)
    with running_app(fixture_dir) as (client, _):
        # Every profile number has a physically sensible range: out of it is a 422 naming the
        # field (an extreme value never reaches the engine, where it could overflow).
        for pace in (0, 5e-324, 0.49, 8.01, 1e6):
            r = put_profile(client, flatPaceMps=pace)
            assert r.status_code == 422, pace
            assert r.json()["fields"] == ["body.profiles.2.flatPaceMps"]
        nan = json.dumps({"profiles": [RUNNING] * 4}).replace(
            '"flatPaceMps": 3.2', '"flatPaceMps": NaN', 1
        )
        r = client.put("/api/profiles", content=nan, headers=AUTH)
        assert r.status_code == 422
        edges = {
            "flatPaceMps": 8, "stairUpMps": 0.1, "stairDownMps": 2, "alightS": 120,
            "personalReserveS": 0, "escalator": {"mode": "run", "addedSpeedMps": 3},
            "confidenceFloor": 1,
        }  # fmt: skip
        assert put_profile(client, **edges).status_code == 200
        r = client.post("/api/search", json=search_body(ids["sdm"], ids["ut"]), headers=AUTH)
        assert r.status_code == 200
        assert r.json()["query"]["profile"]["flatPaceMps"] == 8  # the stored profile is used

        r = put_profile(client, flatPaceMps="3")
        assert r.status_code == 422
        assert r.json() == {
            "detail": "invalid request",
            "code": "invalid-request",
            "fields": ["body.profiles.2.flatPaceMps"],
        }
        missing = {k: v for k, v in RUNNING.items() if k != "respectDoorCloseLead"}
        r = client.put("/api/profiles", json={"profiles": [missing] * 4}, headers=AUTH)
        assert r.status_code == 422
        assert "body.profiles.0.respectDoorCloseLead" in r.json()["fields"]

        for extra in (
            {"windowS": 99_999}, {"maxTransfers": 9}, {"departAfter": -1}, {"x": 1},
            {"earlierS": 7201}, {"earlierS": -1}, {"earlierS": 60.5},
            {"profileId": "ninja"}, {"profile": RUNNING},
            # At most 4 h of departures: the earlier ones and the window together.
            {"windowS": 4 * 3600}, {"windowS": 3 * 3600, "earlierS": 3601},
        ):  # fmt: skip
            r = client.post(
                "/api/search", json={**search_body(ids["sdm"], ids["ut"]), **extra}, headers=AUTH
            )
            assert r.status_code == 422, extra
        for fits in ({"windowS": 4 * 3600, "earlierS": 0}, {"windowS": 3 * 3600, "earlierS": 3600}):
            r = client.post(
                "/api/search", json={**search_body(ids["sdm"], ids["ut"]), **fits}, headers=AUTH
            )
            assert r.status_code == 200, fits
        arrive = {"arriveBy": MONDAY_0800 + 4 * 3600, "windowS": 4 * 3600, "earlierS": 3600}
        body = {k: v for k, v in search_body(ids["sdm"], ids["ut"]).items() if k != "departAfter"}
        r = client.post("/api/search", json={**body, **arrive}, headers=AUTH)
        assert r.status_code == 200  # arriving by: earlierS is ignored

        r = client.post(
            "/api/search", json=search_body("stoparea:nope-secret", ids["ut"]), headers=AUTH
        )
        assert r.status_code == 422
        assert r.json()["code"] == "unknown-station"
        assert "nope-secret" not in r.text


# ---- reestimate ---------------------------------------------------------------------------------


def test_reestimate_matches_the_search_and_checks_its_input(
    fixture_dir: Path, fixture_snapshot: Path
) -> None:
    ids = ids_by_code(fixture_snapshot)
    with running_app(fixture_dir, sprinter_stations_dir=STATIONS) as (client, _):
        view = client.post(
            "/api/search", json=search_body(ids["sdm"], ids["ut"]), headers=AUTH
        ).json()
        leg = next(
            leg
            for it in view["result"]["aggressive"]
            for leg in it["legs"]
            if leg["kind"] == "transfer"
        )
        to_platform = view["lookup"]["platforms"][str(leg["to"]["plannedIdx"])]
        inbound = next(
            ride
            for it in view["result"]["aggressive"]
            for ride in it["legs"]
            if ride["kind"] == "ride" and ride["tripIdx"] == leg["inboundTripIdx"]
        )
        body = {
            "complexIdx": leg["complexIdx"],
            "fromPlatformIdx": leg["from"]["plannedIdx"],
            "toPlatformCode": to_platform["code"].upper(),
            "inboundTripIdx": leg["inboundTripIdx"],
            "onwardTripIdx": leg["onwardTripIdx"],
            "at": inbound["arrival"],
            "profileId": "running",
            "snapshotId": view["snapshotId"],  # the search's own snapshot, never /api/status
        }
        r = client.post("/api/reestimate", json=body, headers=AUTH)
        assert r.status_code == 200, r.text
        assert r.json() == leg["personalNeeded"]
        TransferEstimate.model_validate_json(r.content)

        assert (
            client.post(
                "/api/reestimate", json={**body, "toPlatformCode": "99z"}, headers=AUTH
            ).json()
            is None
        )  # no such platform: null, never a guess
        changed = client.post(
            "/api/reestimate", json={**body, "snapshotId": "older-snapshot"}, headers=AUTH
        )
        assert changed.status_code == 409
        assert changed.json()["code"] == "snapshot-changed"
        without = {k: v for k, v in body.items() if k != "snapshotId"}
        r = client.post("/api/reestimate", json=without, headers=AUTH)
        assert (r.status_code, r.json()["fields"]) == (422, ["body.snapshotId"])
        for bad in ({"complexIdx": 10**6}, {"onwardTripIdx": 10**7}, {"fromPlatformIdx": 0}):
            r = client.post("/api/reestimate", json={**body, **bad}, headers=AUTH)
            assert r.status_code == 422, bad
        r = client.post("/api/reestimate", json={**body, "profileId": "ninja"}, headers=AUTH)
        assert (r.status_code, r.json()["fields"]) == (422, ["body.profileId"])
        # The account's stored profile is the one estimated with.
        assert put_profile(client, alightS=60).status_code == 200
        slower = client.post("/api/reestimate", json=body, headers=AUTH).json()
        assert slower["breakdown"]["alight"] == 60


# ---- status and station options -----------------------------------------------------------------


def test_status_and_station_options(fixture_dir: Path, fixture_snapshot: Path) -> None:
    with running_app(fixture_dir, sprinter_stations_dir=STATIONS) as (client, _):
        r = client.get("/api/status", headers=AUTH)
        assert r.status_code == 200
        assert r.headers["Cache-Control"] == "no-store"
        status = StatusView.model_validate_json(r.content)
        assert status.engine_ready is True
        assert status.engine_state == "ready"
        assert status.snapshot_id == "9760-20261214-20261215"
        assert status.timetable.service_dates == ["20261214", "20261215"]
        assert status.timetable.source == "network"
        assert status.timetable.built_at is not None
        assert status.timetable.age_s == max(0, NOW - status.timetable.built_at)
        assert status.delays.source == "network"
        assert status.stations.source == "network"
        assert status.door_close_lead_s == {"rail": 20, "metro": 20, "tram": 10, "bus": 10}
        assert any("OpenStreetMap" in a for a in status.attribution)
        # The app's Settings screen lists these; the change times are CC0 (decision D28).
        assert "Change times: NS IFF via NDOV Loket, CC0 1.0." in status.attribution
        assert status.server_time == NOW
        assert status.realtime.kind == "planned"
        assert status.timetable.modes == ["metro", "rail"]  # what a search may choose from

        options = client.get("/api/station-options", headers=AUTH)
        assert options.status_code == 200
        assert options.headers["Cache-Control"] == "no-store"
        listed = [StationOption.model_validate(o) for o in options.json()]
        # Every complex where a trip lets passengers board or alight: the fixture's 38 stations
        # abroad, where its trips call with pickup and drop-off types 1 and 2, are left out.
        usable = [m for m in complex_modes(load_snapshot(fixture_snapshot)) if m]
        assert len(listed) == len(usable) == len(load_snapshot(fixture_snapshot).complexes) - 38
        keys = [collation_key(o.name) for o in listed]
        assert keys == sorted(keys)
        assert collation_key("Bönen") < collation_key("Bonn Hbf")  # accents do not count
        assert any(o.code == "ut" and o.name == "Utrecht Centraal" for o in listed)


# ---- no data, warm-up, slots, reload ----------------------------------------------------------


def test_no_snapshot_yet(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, host):
        r = client.post("/api/search", json=search_body("a", "b"), headers=AUTH)
        assert r.status_code == 503
        assert r.json()["code"] == "no-data"
        assert r.headers["Retry-After"] == "60"
        status = client.get("/api/status", headers=AUTH).json()
        assert status["engineState"] == "no-data"
        assert status["engineReady"] is False
        assert status["snapshotId"] == ""
        assert status["timetable"]["source"] == "missing"
        StatusView.model_validate(status)
        assert client.get("/api/station-options", headers=AUTH).status_code == 503
        body = {
            "complexIdx": 0, "fromPlatformIdx": 0, "toPlatformCode": "1", "inboundTripIdx": 0,
            "onwardTripIdx": 0, "at": NOW, "profileId": "running", "snapshotId": "any",
        }  # fmt: skip
        assert client.post("/api/reestimate", json=body, headers=AUTH).status_code == 503

        # The worker publishes a snapshot: the next check loads it.
        install_snapshot(tmp_path, SAMPLE, SAMPLE_ID)
        assert host.check(force=True)
        host.wait_idle(60)
        assert client.get("/api/status", headers=AUTH).json()["snapshotId"] == SAMPLE_ID


def test_searches_wait_for_the_warm_up_then_get_503(tmp_path: Path) -> None:
    install_snapshot(tmp_path, SAMPLE, SAMPLE_ID)
    release = threading.Event()
    calls: list[str] = []

    def slow_warmup(loaded: Loaded) -> None:
        calls.append(loaded.manifest.snapshot_id)
        release.wait(30)

    options = HostOptions(warmup_wait_s=0.2)
    with running_app(tmp_path, options=options, warmup=slow_warmup, wait=False) as (client, host):
        deadline = time.monotonic() + 30
        while host.state != "warming-up" and time.monotonic() < deadline:
            time.sleep(0.01)
        status = client.get("/api/status", headers=AUTH).json()
        assert status["engineState"] == "warming-up"
        assert status["engineReady"] is False
        assert status["snapshotId"] == SAMPLE_ID  # names are available while warming up
        assert client.get("/api/station-options", headers=AUTH).status_code == 200

        body = search_body("stoparea:ut", "stoparea:asd", depart=SAMPLE_1400)
        r = client.post("/api/search", json=body, headers=AUTH)
        assert r.status_code == 503
        assert r.json()["code"] == "warming-up"
        assert r.headers["Retry-After"] == "5"

        # A request that arrives meanwhile waits (bounded) and gets its answer.
        host.options = HostOptions(warmup_wait_s=30)
        threading.Timer(0.3, release.set).start()
        r = client.post("/api/search", json=body, headers=AUTH)
        assert r.status_code == 200, r.text
        assert calls == [SAMPLE_ID]


def test_engine_reloads_when_pointer_or_delay_model_changes(tmp_path: Path) -> None:
    install_snapshot(tmp_path, SAMPLE, "a", snapshot_id="sample-a")
    install_snapshot(tmp_path, SAMPLE, "b", snapshot_id="sample-b")
    install_snapshot(tmp_path, SAMPLE, "a", snapshot_id="sample-a")
    body = search_body("stoparea:ut", "stoparea:asd", depart=SAMPLE_1400)
    with running_app(tmp_path) as (client, host):
        assert client.get("/api/status", headers=AUTH).json()["snapshotId"] == "sample-a"
        assert host.check() is False  # checked at most every 30 s
        assert host.check(force=True) is False  # nothing changed
        view = client.post("/api/search", json=body, headers=AUTH).json()
        assert view["snapshotId"] == "sample-a"
        leg = view["result"]["baseline"][0]["legs"][0]
        estimate = {
            "complexIdx": 2, "fromPlatformIdx": leg["from"]["plannedIdx"], "toPlatformCode": "5a",
            "inboundTripIdx": leg["tripIdx"], "onwardTripIdx": leg["tripIdx"], "at": SAMPLE_1400,
            "profileId": "running", "snapshotId": view["snapshotId"],
        }  # fmt: skip
        assert client.post("/api/reestimate", json=estimate, headers=AUTH).status_code == 200

        install_snapshot(tmp_path, SAMPLE, "b", snapshot_id="sample-b")
        assert host.check(force=True) is True
        host.wait_idle(60)
        status = client.get("/api/status", headers=AUTH).json()
        assert status["snapshotId"] == "sample-b"
        assert status["delays"]["source"] == "missing"
        # The indices of the earlier result belong to sample-a: refused, never re-read.
        r = client.post("/api/reestimate", json=estimate, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (409, "snapshot-changed")
        again = client.post("/api/search", json=body, headers=AUTH).json()
        assert again["snapshotId"] == "sample-b"

        install_delay_model(tmp_path)
        assert host.check(force=True) is True
        host.wait_idle(60)
        assert client.get("/api/status", headers=AUTH).json()["delays"]["source"] == "network"

        # A broken snapshot leaves the engine in service, and is not retried until it changes.
        broken = install_snapshot(tmp_path, SAMPLE, "c", snapshot_id="sample-c")
        (broken / "trips.arrow").write_bytes(b"not arrow")
        assert host.check(force=True) is True
        host.wait_idle(60)
        status = client.get("/api/status", headers=AUTH).json()
        assert (status["snapshotId"], status["engineState"]) == ("sample-b", "ready")
        assert host.check(force=True) is False


def test_a_broken_first_snapshot_is_reported(tmp_path: Path) -> None:
    broken = install_snapshot(tmp_path, SAMPLE, SAMPLE_ID)
    (broken / "trips.arrow").write_bytes(b"not arrow")
    with running_app(tmp_path) as (client, _):
        assert client.get("/api/status", headers=AUTH).json()["engineState"] == "failed"
        r = client.post("/api/search", json=search_body("a", "b"), headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (503, "failed")
        r = client.get("/api/station-options", headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (503, "failed")


def test_slots_bound_concurrency_and_answer_busy(tmp_path: Path) -> None:
    host = EngineHost(DataPaths(tmp_path), HostOptions(slots=1, slot_wait_s=0.1))
    started = threading.Event()
    release = threading.Event()

    def blocking() -> str:
        started.set()
        release.wait(10)
        return "done"

    async def scenario() -> tuple[str, int]:
        first = asyncio.create_task(host.run(blocking))
        await asyncio.to_thread(started.wait, 10)
        try:
            await host.run(lambda: "never")
        except ApiProblem as problem:
            code = problem.status
        release.set()
        return await first, code

    assert asyncio.run(scenario()) == ("done", 503)


class _Probe:
    """Records how many calls run at once, in total and per account."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.running: dict[str, int] = {}
        self.most: dict[str, int] = {}
        self.most_total = 0
        self.release = threading.Event()
        self.started = threading.Semaphore(0)

    def call(self, account: str) -> str:
        with self.lock:
            self.running[account] = self.running.get(account, 0) + 1
            self.most[account] = max(self.most.get(account, 0), self.running[account])
            self.most_total = max(self.most_total, sum(self.running.values()))
        self.started.release()
        self.release.wait(10)
        with self.lock:
            self.running[account] -= 1
        return account


def test_one_account_holds_at_most_one_slot(tmp_path: Path) -> None:
    """Two concurrent requests of one account never run at once, even with a slot free; the
    second waits its turn and runs after the first, and never holds a slot while waiting."""
    host = EngineHost(DataPaths(tmp_path), HostOptions(slots=2, slot_wait_s=5))
    probe = _Probe()

    async def scenario() -> list[str]:
        first = asyncio.create_task(host.run(probe.call, "a", account="a"))
        second = asyncio.create_task(host.run(probe.call, "a", account="a"))
        await asyncio.to_thread(probe.started.acquire, True, 10)
        # The second request of "a" waits for its turn; another account still gets a slot.
        other = asyncio.create_task(host.run(probe.call, "b", account="b"))
        await asyncio.to_thread(probe.started.acquire, True, 10)
        assert probe.running == {"a": 1, "b": 1}
        probe.release.set()
        return list(await asyncio.gather(first, second, other))

    assert asyncio.run(scenario()) == ["a", "a", "b"]
    assert probe.most == {"a": 1, "b": 1}
    assert probe.most_total == 2
    assert host._turns == {}  # every turn is dropped once its requests have ended


def test_two_accounts_run_at_once(tmp_path: Path) -> None:
    host = EngineHost(DataPaths(tmp_path), HostOptions(slots=2, slot_wait_s=5))
    probe = _Probe()

    async def scenario() -> list[str]:
        tasks = [asyncio.create_task(host.run(probe.call, n, account=n)) for n in ("a", "b")]
        for _ in tasks:
            await asyncio.to_thread(probe.started.acquire, True, 10)
        assert probe.running == {"a": 1, "b": 1}
        probe.release.set()
        return list(await asyncio.gather(*tasks))

    assert asyncio.run(scenario()) == ["a", "b"]
    assert probe.most_total == 2


def test_an_accounts_second_request_gets_busy_after_the_wait(tmp_path: Path) -> None:
    """The account's turn and the slot share one wait: a request of an account whose other
    request holds a slot gets 503 ``busy`` after ``slot_wait_s``, though a slot is free, and
    its turn is not left held."""
    host = EngineHost(DataPaths(tmp_path), HostOptions(slots=2, slot_wait_s=0.1))
    probe = _Probe()

    async def scenario() -> tuple[int, str, str]:
        first = asyncio.create_task(host.run(probe.call, "a", account="a"))
        await asyncio.to_thread(probe.started.acquire, True, 10)
        with pytest.raises(ApiProblem) as caught:
            await host.run(probe.call, "a", account="a")
        probe.release.set()
        done = await first
        again = await host.run(lambda: "again", account="a")
        return caught.value.status, caught.value.code, done + again

    assert asyncio.run(scenario()) == (503, "busy", "aagain")
    assert probe.most == {"a": 1}
    assert host._turns == {}


def test_a_request_waiting_for_a_slot_gives_its_turn_back(tmp_path: Path) -> None:
    """A request that has its account's turn but finds no slot answers busy and frees the
    turn for the account's next request."""
    host = EngineHost(DataPaths(tmp_path), HostOptions(slots=1, slot_wait_s=0.1))
    probe = _Probe()

    async def scenario() -> tuple[int, str]:
        held = asyncio.create_task(host.run(probe.call, "b", account="b"))
        await asyncio.to_thread(probe.started.acquire, True, 10)
        with pytest.raises(ApiProblem) as caught:
            await host.run(probe.call, "a", account="a")
        assert "a" not in host._turns
        probe.release.set()
        await held
        return caught.value.status, await host.run(lambda: "a ran", account="a")

    assert asyncio.run(scenario()) == (503, "a ran")
    assert host._turns == {}


def test_engine_profile_check_answers_422() -> None:
    """The contract's ranges come first; the engine's own check still guards the engine."""
    profile = MobilityProfileContract.model_construct(
        **{
            **MobilityProfileContract.model_validate(RUNNING).__dict__,
            "flat_pace_mps": -1.0,
        }
    )
    with pytest.raises(ApiProblem) as caught:
        engine_profile(profile)
    assert (caught.value.status, caught.value.code) == (422, "invalid-profile")
    assert "flatPaceMps must be a positive number" in caught.value.detail


def test_warmup_query_falls_back_to_a_trip(fixture_snapshot: Path) -> None:
    snap = load_snapshot(fixture_snapshot)
    query = warmup_query(snap)
    assert query is not None
    assert (query.from_, query.depart_after) == (
        next(c.id for c in snap.complexes if c.iff_code == "sdm"),
        MONDAY_0800,
    )
    sample = load_snapshot(SAMPLE)
    q = warmup_query(sample)
    assert q is not None and q.from_ == "stoparea:ut"
    without_codes = replace(
        sample, complexes=tuple(replace(c, iff_code=None) for c in sample.complexes)
    )
    q = warmup_query(without_codes)
    assert q is not None and q.from_ != q.to


# ---- overlay rules ------------------------------------------------------------------------------


def overlay(as_of: int, snapshot_id: str = SAMPLE_ID, delay_s: int = 120) -> dict[str, Any]:
    value = RealtimeOverlay(
        as_of=as_of,
        snapshot_id=snapshot_id,
        sources=[FeedSource(name="KV7", feed_timestamp=as_of - 5, fetched_at=as_of - 2)],
        trips=[
            TripUpdate(
                trip_id="T_IC3570@20261211",
                stops=[StopUpdate(seq=1, departure_delay_s=delay_s, arrival_delay_s=delay_s)],
            )
        ],
    )
    return value.model_dump(mode="json")


def test_overlay_rules(tmp_path: Path) -> None:
    """The rules for the overlay published on the engine in service (here: the newest one
    read, as when every timetable was built)."""
    source = OverlaySource(tmp_path / "runtime" / OVERLAY_FILE)
    now = 1_797_000_000

    def pick(snapshot_id: str = SAMPLE_ID, at: int = now) -> OverlayPick:
        source.refresh()
        return source.pick(source.latest(), snapshot_id, at)

    def status() -> dict[str, Any]:
        return pick().status

    assert status() == {"kind": "planned", "reason": "unavailable"}  # file missing
    write_overlay(tmp_path, b"not an arrow file")
    assert status() == {"kind": "planned", "reason": "unavailable"}  # invalid, nothing held

    write_overlay(tmp_path, overlay(now - 30))
    assert status() == {"kind": "live", "asOf": now - 30, "ageS": 30, "notRefreshed": None}
    first = pick().overlay
    assert first is not None and pick().overlay is first  # read once

    assert pick("other-snapshot").status == {"kind": "planned", "reason": "mismatch"}
    assert pick(at=now + 31 + MAX_AGE_S - 30).status["reason"] == "stale"
    assert pick(at=now - 30 + MAX_AGE_S).status["kind"] == "live"
    # Nothing published yet: planned times.
    assert source.pick(None, SAMPLE_ID, now).status == {"kind": "planned", "reason": "unavailable"}

    # A newer file that cannot be read: the held overlay, marked as not refreshed.
    write_overlay(tmp_path, b"ARROW1")
    assert status() == {"kind": "live", "asOf": now - 30, "ageS": 30, "notRefreshed": "unavailable"}
    (tmp_path / "runtime" / OVERLAY_FILE).unlink()
    assert status()["notRefreshed"] == "unavailable"
    assert pick(at=now + MAX_AGE_S).status == {"kind": "planned", "reason": "unavailable"}
    # An overlay whose timetable could not be built counts as a failure too.
    write_overlay(tmp_path, overlay(now - 20))
    newer = source.refresh()
    assert newer is not None and newer is not first
    source.failed(newer)
    assert source.pick(first, SAMPLE_ID, now).status["notRefreshed"] == "unavailable"

    # Any error of the reader (pyarrow's own, MemoryError) is a failed read, and the same file
    # is not read again until it changes.
    for error in (pa.ArrowNotImplementedError("codec"), pa.ArrowKeyError("x"), MemoryError()):
        write_overlay(tmp_path, overlay(now - 10))
        source.refresh()
        assert source.pick(first, SAMPLE_ID, now).status["notRefreshed"] is None
        calls: list[Path] = []

        def fails(path: Path, error: BaseException = error, calls: list[Path] = calls) -> Any:
            calls.append(path)
            raise error

        write_overlay(tmp_path, overlay(now - 5))
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("sprinter_api.overlay.read_overlay", fails)
            held = source.latest()
            assert source.refresh() is held
            assert source.refresh() is held
        assert len(calls) == 1
        assert source.pick(first, SAMPLE_ID, now).status["notRefreshed"] == "unavailable"

    write_overlay(tmp_path, overlay(now - MAX_AGE_S - 1))
    assert status() == {"kind": "planned", "reason": "stale"}
    write_overlay(tmp_path, overlay(now + 60))
    assert status() == {"kind": "live", "asOf": now + 60, "ageS": 0, "notRefreshed": None}
    write_overlay(tmp_path, overlay(now + MAX_AGE_S + 1))
    assert status() == {"kind": "planned", "reason": "unavailable"}  # in the future
    write_overlay(tmp_path, overlay(now, snapshot_id="other"))
    assert status() == {"kind": "planned", "reason": "mismatch"}
    assert source.latest() is not None


def test_an_overlay_path_that_is_not_a_regular_file_is_a_failed_read(tmp_path: Path) -> None:
    """A FIFO (which would block a reader until something writes to it) or a directory at the
    overlay's path is refused at once, and the overlay read before stays in use."""
    import os

    from sprinter_data.realtime.overlay_file import OverlayFileError, read_overlay

    source = OverlaySource(tmp_path / "runtime" / OVERLAY_FILE)
    now = 1_797_000_000
    path = write_overlay(tmp_path, overlay(now - 30))
    held = source.refresh()
    assert held is not None

    def in_thread(fn: Any) -> Any:
        """``fn()``'s result or exception, from a thread that must end within 10 s."""
        out: list[Any] = []

        def run() -> None:
            try:
                out.append(fn())
            except Exception as exc:  # the test looks at it
                out.append(exc)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(10)
        assert not thread.is_alive(), "the reader blocked"
        return out[0]

    path.unlink()
    os.mkfifo(path)
    error = in_thread(lambda: read_overlay(path))
    assert isinstance(error, OverlayFileError) and "not a regular file" in str(error)
    assert in_thread(source.refresh) is held
    assert source.pick(held, SAMPLE_ID, now).status["notRefreshed"] == "unavailable"
    # A directory cannot even be opened as a file (OSError, a failed read as well).
    path.unlink()
    path.mkdir()
    assert isinstance(in_thread(lambda: read_overlay(path)), OSError | OverlayFileError)
    assert in_thread(source.refresh) is held


@pytest.mark.allows_server_errors
def test_search_applies_the_overlay_and_never_fails_because_of_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_snapshot(tmp_path, SAMPLE, SAMPLE_ID)
    body = {  # 2026-12-11 14:00; only departures from then on (decision M17)
        **search_body("stoparea:ut", "stoparea:asd", depart=SAMPLE_1400),
        "earlierS": 0,
    }
    with running_app(tmp_path) as (client, host):
        planned = client.post("/api/search", json=body, headers=AUTH).json()
        assert planned["realtime"] == {"kind": "planned", "reason": "unavailable"}
        ride = planned["result"]["baseline"][0]["legs"][0]

        write_overlay(tmp_path, overlay(NOW - 40, delay_s=120))
        # A search never builds the realtime timetable: until it is built, planned times.
        before = client.post("/api/search", json=body, headers=AUTH).json()
        assert before["realtime"] == {"kind": "planned", "reason": "unavailable"}
        assert host.check_overlay()
        host.wait_idle()
        live = client.post("/api/search", json=body, headers=AUTH).json()
        assert live["realtime"] == {
            "kind": "live",
            "asOf": NOW - 40,
            "ageS": 40,
            "notRefreshed": None,
        }
        assert live["result"]["baseline"][0]["legs"][0]["departure"] == ride["departure"] + 120
        status = client.get("/api/status", headers=AUTH).json()
        assert status["realtime"]["kind"] == "live"
        assert status["overlayAsOf"] == NOW - 40

        loaded = host.loaded()
        assert loaded is not None
        original = loaded.engine.search

        def fails_with_overlay(
            query: Query, overlay: RealtimeOverlay | None = None, now: int | None = None
        ) -> Any:
            if overlay is not None:
                raise RuntimeError("bad live data")
            return original(query, None, now)

        monkeypatch.setattr(loaded.engine, "search", fails_with_overlay)
        r = client.post("/api/search", json=body, headers=AUTH)
        assert r.status_code == 200
        assert r.json()["realtime"] == {"kind": "planned", "reason": "unavailable"}
        assert r.json()["result"] == planned["result"]

        def always_fails(
            query: Query, overlay: RealtimeOverlay | None = None, now: int | None = None
        ) -> Any:
            raise KeyError("stoparea:secret-station")

        monkeypatch.setattr(loaded.engine, "search", always_fails)
        r = client.post("/api/search", json=body, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (500, "failed")
        assert "secret-station" not in r.text


def test_realtime_timetables_are_built_in_the_background_and_follow_the_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_snapshot(tmp_path, SAMPLE, "a", snapshot_id="sample-a")
    body = {**search_body("stoparea:ut", "stoparea:asd", depart=SAMPLE_1400), "earlierS": 0}

    def realtime() -> dict[str, Any]:
        return dict(client.post("/api/search", json=body, headers=AUTH).json()["realtime"])

    with running_app(tmp_path) as (client, host):
        a = host.loaded()
        assert a is not None and a.timetables is not None
        assert host.check_overlay()  # no file yet: nothing published
        host.wait_idle(60)
        assert realtime() == {"kind": "planned", "reason": "unavailable"}

        write_overlay(tmp_path, overlay(NOW - 40, snapshot_id="sample-a"))
        assert host.check_overlay()
        assert not host.check_overlay()  # one refresh at a time
        host.wait_idle(60)
        published = a.timetables.published
        assert published is not None and realtime()["kind"] == "live"
        assert host.check_overlay()
        host.wait_idle(60)
        assert a.timetables.published is published  # the same file: nothing built again

        # A new snapshot: the old engine drops its realtime timetable; the overlay belongs to
        # the old snapshot.
        install_snapshot(tmp_path, SAMPLE, "b", snapshot_id="sample-b")
        assert host.check(force=True)
        assert not host.check_overlay()  # never while a snapshot loads
        host.wait_idle(60)
        assert a.timetables.published is None
        b = host.loaded()
        assert b is not None and b is not a and b.timetables is not None
        assert realtime() == {"kind": "planned", "reason": "mismatch"}
        write_overlay(tmp_path, overlay(NOW - 30, snapshot_id="sample-b"))
        assert host.check_overlay()
        host.wait_idle(60)
        assert realtime()["asOf"] == NOW - 30

        # A timetable that cannot be built: the previous overlay, not refreshed; never retried.
        calls: list[int] = []

        def broken(*args: Any, **kwargs: Any) -> Any:
            calls.append(1)
            raise RuntimeError("bad overlay")

        monkeypatch.setattr("sprinter_api.engine_host.build_timetable", broken)
        write_overlay(tmp_path, overlay(NOW - 20, snapshot_id="sample-b"))
        for _ in range(2):
            assert host.check_overlay()
            host.wait_idle(60)
        assert calls == [1]
        assert realtime() == {
            "kind": "live", "asOf": NOW - 30, "ageS": 30, "notRefreshed": "unavailable",
        }  # fmt: skip
        monkeypatch.undo()

        # A snapshot that fails to load gives the engine in service its realtime back.
        broken_dir = install_snapshot(tmp_path, SAMPLE, "c", snapshot_id="sample-c")
        (broken_dir / "trips.arrow").write_bytes(b"not arrow")
        assert host.check(force=True)
        host.wait_idle(60)
        assert host.loaded() is b
        write_overlay(tmp_path, overlay(NOW - 10, snapshot_id="sample-b"))
        assert host.check_overlay()
        host.wait_idle(60)
        assert realtime()["asOf"] == NOW - 10


def test_an_overlay_read_while_a_snapshot_loads_is_not_a_failed_one(tmp_path: Path) -> None:
    """A refresh that finds realtime timetables dropped (a new engine is loading) builds
    nothing and leaves the overlay unmarked: the status does not say "not refreshed", and the
    overlay is built once realtime timetables are back."""
    install_snapshot(tmp_path, SAMPLE, "a", snapshot_id="sample-a")
    with running_app(tmp_path) as (_client, host):
        a = host.loaded()
        assert a is not None and a.timetables is not None
        write_overlay(tmp_path, overlay(NOW - 40, snapshot_id="sample-a"))
        assert host.check_overlay()
        host.wait_idle(60)
        published = a.timetables.published
        assert published is not None

        a.timetables.drop_realtime()  # as ``_load`` does first
        write_overlay(tmp_path, overlay(NOW - 30, snapshot_id="sample-a"))
        host._refresh_overlay(a)
        assert a.timetables.published is None
        assert host.overlay.pick(published, "sample-a", NOW).status["notRefreshed"] is None

        a.timetables.resume_realtime()  # the load failed: the engine keeps serving
        assert host.check_overlay()
        host.wait_idle(60)
        newer = a.timetables.published
        assert newer is not None and newer.as_of == NOW - 30


def test_no_overlay_refresh_without_an_engine(tmp_path: Path) -> None:
    host = EngineHost(DataPaths(tmp_path), HostOptions())
    assert not host.check_overlay()


# ---- security: auth, origin, limits, logging --------------------------------------------------


def test_routing_routes_need_a_session_and_same_origin(tmp_path: Path) -> None:
    with running_app(tmp_path) as (client, _):
        for method, url in (
            ("POST", "/api/search"),
            ("POST", "/api/reestimate"),
            ("GET", "/api/status"),
            ("GET", "/api/station-options"),
        ):
            kwargs: dict[str, Any] = {"json": {}} if method == "POST" else {}
            r = client.request(
                method, url, headers={**AUTH, "Origin": "https://evil.example"}, **kwargs
            )
            assert r.status_code == 403, url
            token = client.cookies.get("__Host-sprinter")
            use_session(client, None)
            r = client.request(method, url, **kwargs)
            assert r.status_code == 401, url
            assert r.headers["Cache-Control"] == "no-store"
            use_session(client, token)
        ok = client.get("/api/status", headers={**AUTH, "Origin": ORIGIN})
        assert ok.status_code == 200


def test_rate_limit_on_search_and_reestimate(tmp_path: Path) -> None:
    install_snapshot(tmp_path, SAMPLE, SAMPLE_ID)
    body = search_body("stoparea:ut", "stoparea:asd", depart=SAMPLE_1400)
    limits = Limits.build(LimitSettings(search_per_account_minute=3, search_per_address_minute=4))
    with running_app(tmp_path, limits=limits) as (client, _):
        for _ in range(2):
            assert client.post("/api/search", json=body, headers=AUTH).status_code == 200
        estimate = {
            "complexIdx": 2, "fromPlatformIdx": 3, "toPlatformCode": "5a", "inboundTripIdx": 1,
            "onwardTripIdx": 0, "at": SAMPLE_1400, "profileId": "running", "snapshotId": SAMPLE_ID,
        }  # fmt: skip
        assert client.post("/api/reestimate", json=estimate, headers=AUTH).status_code == 200
        r = client.post("/api/search", json=body, headers=AUTH)
        assert r.status_code == 429
        assert r.json()["code"] == "rate-limited"
        assert 1 <= int(r.headers["Retry-After"]) <= 60
        assert client.post("/api/reestimate", json=estimate, headers=AUTH).status_code == 429
        # Status is not a search: it has its own (larger) per-account read limit.
        assert client.get("/api/status", headers=AUTH).status_code == 200
        # Another account has a limit of its own, but shares the address's (4 per minute; the
        # searches the account limit refused do not count).
        _, other = make_account(client, "other")
        use_session(client, other)
        assert client.post("/api/search", json=body, headers=AUTH).status_code == 200
        r = client.post("/api/search", json=body, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (429, "rate-limited")


def test_status_has_a_read_limit_of_its_own(tmp_path: Path) -> None:
    limits = Limits.build(LimitSettings(reads_per_account_minute=2))
    with running_app(tmp_path, limits=limits) as (client, _):
        for _ in range(2):
            assert client.get("/api/status", headers=AUTH).status_code == 200
        r = client.get("/api/status", headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (429, "rate-limited")


def test_rate_limiter_window() -> None:
    now = [0.0]
    limiter = RateLimiter(limit=2, window_s=60, clock=lambda: now[0])
    assert limiter.hit("a") is None
    now[0] = 10
    assert limiter.hit("a") is None
    assert limiter.hit("a") == 50
    assert limiter.hit("b") is None  # per client
    now[0] = 60
    assert limiter.hit("a") is None  # the first one left the window
    with pytest.raises(ValueError, match="positive"):
        RateLimiter(limit=0)


def test_logs_never_hold_journey_content(
    fixture_dir: Path, fixture_snapshot: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    ids = ids_by_code(fixture_snapshot)
    with running_app(fixture_dir) as (client, _):
        caplog.clear()
        view = client.post(
            "/api/search", json=search_body(ids["sdm"], ids["ut"]), headers=AUTH
        ).json()
        client.post(
            "/api/search", json=search_body("stoparea:private-origin", ids["ut"]), headers=AUTH
        )
        put_profile(client, label="Secret Pace")
        client.post("/api/search", json=search_body(ids["sdm"], ids["ut"]), headers=AUTH)
        leg = view["result"]["baseline"][0]["legs"][0]
        record = {
            "id": "outcome-id-private",
            "at": NOW,
            "transfer": {
                "complex_id": ids["rtd"], "from_platform_id": "p-from", "to_platform_id": "p-to",
                "inbound_trip_id": leg["tripId"], "onward_trip_id": "onward-trip",
                "service_date": "20261214",
            },
            "profile_id": "running",
            "predicted": {"needed_s": 50, "available_s": 60, "breakdown": {"alight": 8}},
            "outcome": "just",
        }  # fmt: skip
        client.post("/api/outcomes", json={"record": record, "display": None}, headers=AUTH)
        client.patch("/api/outcomes/outcome-id-private", json={"spare_s": 4}, headers=AUTH)
        client.delete("/api/outcomes/outcome-id-private", headers=AUTH)
        client.get("/api/status?from=query-secret", headers=AUTH)
    text = caplog.text
    assert "POST /api/search 200" in text
    assert "PATCH /api/outcomes/{outcome_id} 200" in text
    for secret in (
        ids["sdm"], ids["ut"], ids["rtd"], "Schiedam", "Utrecht", "private-origin",
        "Secret Pace", "outcome-id-private", leg["tripId"], "query-secret", "p-from",
    ):  # fmt: skip
        assert secret not in text, secret


REMOVED_ROUTES = (
    "/api/snapshot/manifest",
    "/api/snapshot/tt2027_20261214/trips.arrow",
    "/api/stations",
    "/api/stations/stoparea:17894",
    "/api/delay-model",
    "/api/overlay",
)
"""Routes that served the phone's own search; the app plans on the server and never asks."""


@pytest.mark.parametrize("static", [False, True], ids=["api-only", "with-static-app"])
def test_routes_of_the_phone_search_are_gone(
    fixture_dir: Path, tmp_path_factory: pytest.TempPathFactory, static: bool
) -> None:
    """With the snapshot, station maps, delay model and an overlay all on disk, the old data
    routes answer 404 to a valid token (401 without one); the routes the app uses still answer."""
    write_overlay(fixture_dir, overlay(NOW - 10, snapshot_id="9760-20261214-20261215"))
    extra: dict[str, Any] = {}
    if static:
        dist = tmp_path_factory.mktemp("dist")
        (dist / "index.html").write_text("<!doctype html><title>Sprinter</title>", encoding="utf-8")
        extra["sprinter_static_dir"] = dist
    with running_app(fixture_dir, sprinter_stations_dir=STATIONS, **extra) as (client, _):
        token = client.cookies.get("__Host-sprinter")
        for path in REMOVED_ROUTES:
            assert client.get(path, headers=AUTH).status_code == 404, path
            use_session(client, None)
            assert client.get(path).status_code == 401, path
            use_session(client, token)
        assert client.get("/api/status", headers=AUTH).status_code == 200
        assert client.get("/api/station-options", headers=AUTH).status_code == 200
        assert client.get("/healthz").status_code == 200
        live = client.post(
            "/api/live", json={"service_date": "20261214", "train_numbers": ["1"]}, headers=AUTH
        )
        assert live.status_code == 503  # no NS key in these settings
