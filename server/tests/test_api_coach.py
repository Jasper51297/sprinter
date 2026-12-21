"""Coach advice (decision D30): ``POST /api/coach``, the compositions' cache and NS budget, and
``POST /api/reestimate`` with train numbers. NS is a mocked transport with synthetic answers."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from api_helpers import (
    AUTH,
    FIXTURE_GTFS,
    GENEROUS,
    STATIONS,
    install_delay_model,
    install_snapshot,
    make_account,
    running_app,
    use_session,
)
from ns_samples import virtual_train
from sprinter_api.coach import (
    COMPOSITION_TTL_S,
    REFUSAL_TTL_S,
    CoachBudgetSpent,
    CoachService,
    TrainKey,
)
from sprinter_api.limits import Limits
from sprinter_contracts.coach import CoachView
from sprinter_contracts.modes import load_mode_config
from sprinter_contracts.search import TransferEstimate
from sprinter_data.ns.client import NsClient
from sprinter_data.snapshot.build import ensure_snapshot
from sprinter_data.verify.load import load_snapshot

REPO = Path(__file__).resolve().parents[2]
MONDAY_0800 = 1797231600  # 2026-12-14 08:00 Europe/Amsterdam
MONDAY_0700 = MONDAY_0800 - 3600  # the server's clock: the fixture's first day is today
ROTTERDAM = "stoparea_17894.json"
KEY = SecretStr("test-key-not-real")


class FakeVirtualTrain:
    """NS: answers every Virtual Train call with a 6-coach train without a published position."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.status = 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url.path)
        if self.status != 200:
            return httpx.Response(self.status, json={"code": "x"})
        return httpx.Response(200, json=virtual_train(rijrichting=None, items=(), track=None))


@pytest.fixture(scope="session")
def fixture_snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("fixture") / "tt2027_20261214"
    ensure_snapshot(FIXTURE_GTFS, out, load_mode_config(REPO / "config/modes.yaml"))
    return out


def rotterdam_with_positions(target: Path) -> None:
    """Rotterdam Centraal's map with what the coach advice needs (synthetic): each rail
    platform's axis through its first and last access point, stop boards for both directions in
    the middle, and every path's positions at its platforms' first access points."""
    artefact = json.loads((STATIONS / ROTTERDAM).read_text(encoding="utf-8"))
    first: dict[str, float] = {}
    for p in artefact["platforms"]:
        aps = sorted(p["access_points"], key=lambda a: a["position_m"])
        if p["mode"] != "rail" or len(aps) < 2:
            continue
        p["axis_start"] = {"lat": aps[0]["lat"], "lon": aps[0]["lon"]}
        p["axis_end"] = {"lat": aps[-1]["lat"], "lon": aps[-1]["lon"]}
        middle = (aps[0]["position_m"] + aps[-1]["position_m"]) / 2
        p["stop_boards"] = [
            {"position_m": middle + 60, "carriages": [4, 6, 8, 12], "direction": "increasing"},
            {"position_m": middle - 60, "carriages": [4, 6, 8, 12], "direction": "decreasing"},
        ]
        first[p["platform_id"]] = aps[0]["position_m"]
    for pair in artefact["pairs"]:
        for path in pair["paths"]:
            if path["geometry"] != "heuristic":
                path["from_position_m"] = first.get(pair["from_platform_id"])
                path["to_position_m"] = first.get(pair["to_platform_id"])
    (target / ROTTERDAM).write_text(json.dumps(artefact), encoding="utf-8")


@pytest.fixture(scope="session")
def stations_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The committed station maps with Rotterdam Centraal's made ready for coach advice, copied
    once per test session (the tests only read it)."""
    stations = tmp_path_factory.mktemp("coach") / "stations"
    shutil.copytree(STATIONS, stations, ignore=shutil.ignore_patterns("*.csv", "*.md"))
    rotterdam_with_positions(stations)
    return stations


@pytest.fixture
def data_dir(tmp_path: Path, fixture_snapshot: Path, stations_dir: Path) -> Path:
    install_snapshot(tmp_path, fixture_snapshot, "tt2027_20261214")
    install_delay_model(tmp_path)
    (tmp_path / "stations").symlink_to(stations_dir, target_is_directory=True)
    return tmp_path


@pytest.fixture
def ns() -> FakeVirtualTrain:
    return FakeVirtualTrain()


@pytest.fixture
def app(data_dir: Path, ns: FakeVirtualTrain) -> Iterator[TestClient]:
    with running_app(
        data_dir,
        clock=lambda: MONDAY_0700,
        sprinter_stations_dir=data_dir / "stations",
        ns_api_key=KEY,
        ns_transport=httpx.MockTransport(ns),
    ) as (client, _):
        yield client


def ids_by_code(snapshot_dir: Path) -> dict[str, str]:
    snap = load_snapshot(snapshot_dir)
    return {c.iff_code.lower(): c.id for c in snap.complexes if c.iff_code}


def search(client: TestClient, ids: dict[str, str]) -> dict[str, Any]:
    body = {"from": ids["sdm"], "to": ids["ut"], "departAfter": MONDAY_0800, "profileId": "running"}
    r = client.post("/api/search", json=body, headers=AUTH)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def coach_body(view: dict[str, Any], it: dict[str, Any], **over: Any) -> dict[str, Any]:
    body = {
        "snapshotId": view["snapshotId"],
        "profileId": "running",
        "itinerary": it,
        "deadline": view["deadline"],
        "askedAt": view["result"]["askedAt"],
    }
    body.update(over)
    return body


def rotterdam_bet(view: dict[str, Any]) -> dict[str, Any]:
    lookup = view["lookup"]
    for it in view["result"]["aggressive"]:
        for leg in it["legs"]:
            if (
                leg["kind"] == "transfer"
                and lookup["complexes"][str(leg["complexIdx"])]["name"] == "Rotterdam Centraal"
            ):
                return it  # type: ignore[no-any-return]
    raise AssertionError("no bet changing at Rotterdam")


def test_coach_advice_for_a_bet(
    app: TestClient,
    ns: FakeVirtualTrain,
    fixture_snapshot: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    view = search(app, ids_by_code(fixture_snapshot))
    it = rotterdam_bet(view)
    # Decision D34: the modes must be modes of the timetable, as in a search.
    for bad in (["ferry"], ["rail", "bus"]):
        r = app.post("/api/coach", json=coach_body(view, it, modes=bad), headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (422, "invalid-request"), bad
        assert r.json()["fields"] == ["body.modes"]
    r = app.post("/api/coach", json=coach_body(view, it), headers=AUTH)
    assert r.status_code == 200, r.text
    coach = CoachView.model_validate_json(r.content)  # the contract describes the answer
    answer = r.json()
    assert answer["updated"] is True
    change = answer["changes"][0]
    assert change["leg"] == 1 and change["unavailable"] is None
    advice = change["advice"]
    assert advice["source"] == "stop-board"
    assert (advice["coaches"], advice["units"]) == (5, 1)
    assert 1 <= advice["coach"] <= 5 and advice["unit"] == 1
    leg = answer["itinerary"]["legs"][1]
    codes = [a["code"] for a in leg["personalNeeded"]["assumptions"]]
    assert "coach" in codes and "best-door" not in codes
    assert leg["slackS"] == pytest.approx(leg["availableS"] - leg["needed"]["seconds"])
    assert coach.itinerary.kind == "aggressive"
    assert answer["itinerary"]["bet"]["pMake"] == leg["risk"]["pMake"]
    # Two trains asked for, once each; train numbers never reach the logs.
    assert len(ns.calls) == 2
    assert all("/virtual-train-api/api/v1/trein/" in c and c.endswith("/RTD") for c in ns.calls)
    numbers = [
        view["lookup"]["trips"][str(leg["tripIdx"])]["trainNumber"]
        for leg in it["legs"]
        if leg["kind"] == "ride"
    ]
    for number in filter(None, numbers):
        assert number not in caplog.text
    # Asking again is answered from the cache.
    again = app.post("/api/coach", json=coach_body(view, it), headers=AUTH)
    assert again.json() == answer and len(ns.calls) == 2

    # The re-estimate with train numbers uses the held compositions (no call to NS).
    transfer = it["legs"][1]
    lookup = view["lookup"]
    platform = lookup["platforms"][str(transfer["to"]["plannedIdx"])]["code"]
    re_body = {
        "complexIdx": transfer["complexIdx"],
        "fromPlatformIdx": transfer["from"]["plannedIdx"],
        "toPlatformCode": platform,
        "inboundTripIdx": transfer["inboundTripIdx"],
        "onwardTripIdx": transfer["onwardTripIdx"],
        "at": it["legs"][0]["arrival"],
        "profileId": "running",
        "snapshotId": view["snapshotId"],
    }
    trains = [
        lookup["trips"][str(transfer[k])]["trainNumber"]
        for k in ("inboundTripIdx", "onwardTripIdx")
    ]
    plain = app.post("/api/reestimate", json=re_body, headers=AUTH)
    with_trains = app.post(
        "/api/reestimate",
        json={**re_body, "trainNumbers": trains, "serviceDate": "20261214"},
        headers=AUTH,
    )
    assert plain.status_code == with_trains.status_code == 200, with_trains.text
    estimate = TransferEstimate.model_validate_json(with_trains.content)
    assert estimate.assumptions[0].root.code == "coach"  # type: ignore[attr-defined]
    assert plain.json()["assumptions"][0]["code"] == "best-door"
    assert len(ns.calls) == 2
    wrong = app.post(
        "/api/reestimate",
        json={**re_body, "trainNumbers": ["1", "2"], "serviceDate": "20261214"},
        headers=AUTH,
    )
    assert (wrong.status_code, wrong.json()["code"]) == (422, "invalid-request")
    half = app.post("/api/reestimate", json={**re_body, "trainNumbers": trains}, headers=AUTH)
    assert half.status_code == 422


def test_coach_for_an_official_option_changes_only_your_estimate(
    app: TestClient, fixture_snapshot: Path
) -> None:
    view = search(app, ids_by_code(fixture_snapshot))
    official = next(it for it in view["result"]["baseline"] if it["transfers"] == 1)
    r = app.post("/api/coach", json=coach_body(view, official), headers=AUTH)
    assert r.status_code == 200, r.text
    answer = r.json()
    assert answer["updated"] is True
    before, after = official["legs"][1], answer["itinerary"]["legs"][1]
    # Your estimate and what depends on it: the pace you would need, the official-only check.
    mine = ("personalNeeded", "requiredPaceMps", "risk")
    assert {k: v for k, v in before.items() if k not in mine} == {
        k: v for k, v in after.items() if k not in mine
    }
    assert after["personalNeeded"]["assumptions"][0]["code"] == "coach"
    # A direct train has no change, so no advice and no change at all.
    direct = next(it for it in view["result"]["baseline"] if it["transfers"] == 0)
    r = app.post("/api/coach", json=coach_body(view, direct), headers=AUTH)
    assert r.json() == {"itinerary": direct, "changes": [], "updated": False}


def test_routing_routes_run_in_their_accounts_turn(
    data_dir: Path, ns: FakeVirtualTrain, fixture_snapshot: Path
) -> None:
    """Search, re-estimate and both steps of coach advice name their account to the slots, so
    one account holds at most one slot (``EngineHost.run``), and each builds the account's
    planner (which may build its engine) in the threadpool, in the account's turn."""
    with running_app(
        data_dir,
        clock=lambda: MONDAY_0700,
        sprinter_stations_dir=data_dir / "stations",
        ns_api_key=KEY,
        ns_transport=httpx.MockTransport(ns),
    ) as (client, host):
        accounts: list[str | None] = []
        run = host.run

        async def spy(fn: Any, *args: Any, account: str | None = None) -> Any:
            accounts.append(account)
            return await run(fn, *args, account=account)

        host.run = spy  # type: ignore[method-assign]
        built: list[tuple[bool, bool]] = []
        planner = host.planner

        def planner_spy(account_id: str, loaded: Any) -> Any:
            try:
                asyncio.get_running_loop()
                on_loop = True
            except RuntimeError:
                on_loop = False
            turn = host._turns.get(account_id)
            built.append((on_loop, turn is not None and turn.lock.locked()))
            return planner(account_id, loaded)

        host.planner = planner_spy  # type: ignore[method-assign]
        view = search(client, ids_by_code(fixture_snapshot))
        it = rotterdam_bet(view)
        assert client.post("/api/coach", json=coach_body(view, it), headers=AUTH).status_code == 200
        transfer = it["legs"][1]
        platform = view["lookup"]["platforms"][str(transfer["to"]["plannedIdx"])]["code"]
        re_body = {
            "complexIdx": transfer["complexIdx"],
            "fromPlatformIdx": transfer["from"]["plannedIdx"],
            "toPlatformCode": platform,
            "inboundTripIdx": transfer["inboundTripIdx"],
            "onwardTripIdx": transfer["onwardTripIdx"],
            "at": it["legs"][0]["arrival"],
            "profileId": "running",
            "snapshotId": view["snapshotId"],
        }
        assert client.post("/api/reestimate", json=re_body, headers=AUTH).status_code == 200
        me = client.get("/api/auth/state").json()["account"]["id"]
    assert accounts == [me] * 4  # the search, coach advice's two steps, the re-estimate
    # The search, coach advice's first step and the re-estimate: off the loop, in the turn.
    assert built == [(False, True)] * 3


def test_coach_without_positions_answers_the_itinerary_as_sent(
    app: TestClient, ns: FakeVirtualTrain, fixture_snapshot: Path
) -> None:
    view = search(app, ids_by_code(fixture_snapshot))
    it = rotterdam_bet(view)
    ns.status = 404  # NS does not know the trains
    r = app.post("/api/coach", json=coach_body(view, it), headers=AUTH)
    assert r.status_code == 200
    answer = r.json()
    assert answer["itinerary"] == it and answer["updated"] is False
    assert answer["changes"][0] == {"leg": 1, "advice": None, "unavailable": "no-composition"}
    calls = len(ns.calls)
    app.post("/api/coach", json=coach_body(view, it), headers=AUTH)
    assert len(ns.calls) == calls  # NS's refusal is kept too


def test_coach_only_for_todays_trains(
    data_dir: Path, ns: FakeVirtualTrain, fixture_snapshot: Path
) -> None:
    with running_app(
        data_dir,
        clock=lambda: MONDAY_0700 - 86400,  # the day before the trains run
        sprinter_stations_dir=data_dir / "stations",
        ns_api_key=KEY,
        ns_transport=httpx.MockTransport(ns),
    ) as (client, _):
        view = search(client, ids_by_code(fixture_snapshot))
        r = client.post("/api/coach", json=coach_body(view, rotterdam_bet(view)), headers=AUTH)
        assert r.status_code == 200
        assert r.json()["changes"][0]["unavailable"] == "not-today"
        assert ns.calls == []


def test_coach_refuses(app: TestClient, fixture_snapshot: Path) -> None:
    view = search(app, ids_by_code(fixture_snapshot))
    it = rotterdam_bet(view)

    def post(body: Any) -> httpx.Response:
        return app.post("/api/coach", json=body, headers=AUTH)

    r = post(coach_body(view, it, snapshotId="another"))
    assert (r.status_code, r.json()["code"]) == (409, "snapshot-changed")
    # Numbers as text, and an itinerary that is not one.
    r = post(coach_body(view, it, askedAt=str(view["result"]["askedAt"])))
    assert (r.status_code, r.json()["fields"]) == (422, ["body.askedAt"])
    r = post(coach_body(view, {**it, "legs": it["legs"][:2]}))
    assert r.status_code == 422
    r = post(coach_body(view, {**it, "savingS": None, "legs": [it["legs"][1]] * 3}))
    assert r.status_code == 422
    # Indices that do not belong to the timetable or to each other.
    bad_trip = json.loads(json.dumps(it))
    bad_trip["legs"][0]["tripIdx"] = 10**9
    r = post(coach_body(view, bad_trip))
    assert (r.status_code, r.json()["code"]) == (422, "invalid-request")
    swapped = json.loads(json.dumps(it))
    swapped["legs"][1]["onwardTripIdx"] = swapped["legs"][0]["tripIdx"]
    assert post(coach_body(view, swapped)).status_code == 422
    platform = json.loads(json.dumps(it))
    platform["legs"][0]["to"]["plannedIdx"] = platform["legs"][0]["from"]["plannedIdx"]
    assert post(coach_body(view, platform)).status_code == 422


def test_coach_needs_the_ns_key(data_dir: Path) -> None:
    with running_app(data_dir, clock=lambda: MONDAY_0700) as (client, _):
        r = client.post("/api/coach", json={}, headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (503, "not-configured")


def test_coach_has_its_own_ns_budget(
    data_dir: Path, ns: FakeVirtualTrain, fixture_snapshot: Path
) -> None:
    from dataclasses import replace

    sizes = replace(GENEROUS, coach_ns_calls_per_account_minute=1)
    with running_app(
        data_dir,
        clock=lambda: MONDAY_0700,
        sprinter_stations_dir=data_dir / "stations",
        ns_api_key=KEY,
        ns_transport=httpx.MockTransport(ns),
        limits=Limits.build(sizes),
    ) as (client, _):
        view = search(client, ids_by_code(fixture_snapshot))
        r = client.post("/api/coach", json=coach_body(view, rotterdam_bet(view)), headers=AUTH)
        assert (r.status_code, r.json()["code"]) == (429, "rate-limited")
        assert int(r.headers["Retry-After"]) >= 1
        assert len(ns.calls) == 1  # the call it could make is kept for next time


# -- the compositions' cache ----------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _service(handler: Any, clock: Clock, **kw: Any) -> CoachService:
    ns = NsClient(KEY, transport=httpx.MockTransport(handler))
    return CoachService(ns, monotonic=clock, **kw)


KEY_UT = TrainKey("20261215", "9876", "ut")
KEY_ASD = TrainKey("20261215", "9876", "asd")


def test_cache_keeps_answers_and_refusals_for_their_time() -> None:
    calls: list[str] = []
    status = {"code": 200}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if status["code"] != 200:
            return httpx.Response(status["code"])
        return httpx.Response(200, json=virtual_train())

    clock = Clock()
    service = _service(handler, clock)

    async def go() -> None:
        found = await service.trains([KEY_UT, KEY_UT], "a")
        assert found[KEY_UT] is not None and len(calls) == 1
        assert service.cached(KEY_UT, "a") is not None
        clock.t += COMPOSITION_TTL_S - 1
        await service.trains([KEY_UT], "a")
        assert len(calls) == 1
        clock.t += 2
        assert service.cached(KEY_UT, "a") is None
        status["code"] = 500
        assert (await service.trains([KEY_UT], "a"))[KEY_UT] is None
        assert service.cached(KEY_UT, "a") is None
        clock.t += REFUSAL_TTL_S - 1
        await service.trains([KEY_UT], "a")
        assert len(calls) == 2  # the refusal was kept
        clock.t += 2
        status["code"] = 200
        await service.trains([KEY_UT], "a")
        assert len(calls) == 3
        assert await service.trains([], "a") == {}

    asyncio.run(go())


def test_one_call_per_train_and_station_at_a_time() -> None:
    calls: list[str] = []

    async def slow(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        await asyncio.sleep(0.01)
        return httpx.Response(200, json=virtual_train())

    clock = Clock()
    ns = NsClient(KEY, transport=httpx.MockTransport(slow))
    service = CoachService(ns, monotonic=clock)

    async def go() -> None:
        a, b = await asyncio.gather(
            service.trains([KEY_UT], "a"), service.trains([KEY_UT, KEY_ASD], "b")
        )
        assert a[KEY_UT] is not None and b[KEY_ASD] is not None

    asyncio.run(go())
    assert len(calls) == 2


def test_network_failures_and_slow_answers_give_no_composition() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    clock = Clock()
    service = _service(broken, clock)
    assert asyncio.run(service.trains([KEY_UT], "a")) == {KEY_UT: None}

    async def never(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(10)
        raise AssertionError("not reached")  # pragma: no cover

    ns = NsClient(KEY, transport=httpx.MockTransport(never))
    late = CoachService(ns, monotonic=clock, deadline_s=0.01)
    assert asyncio.run(late.trains([KEY_UT], "a")) == {KEY_UT: None}

    def boom(request: httpx.Request) -> httpx.Response:
        raise RuntimeError("bug")

    with pytest.raises(RuntimeError):
        asyncio.run(_service(boom, clock).trains([KEY_UT], "a"))


def test_budget_refusal_and_cache_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    def ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=virtual_train())

    clock = Clock()
    spent = _service(ok, clock, budget=lambda account: 7)
    with pytest.raises(CoachBudgetSpent) as err:
        asyncio.run(spent.trains([KEY_UT, KEY_ASD], "a"))
    assert err.value.retry_after_s == 7

    import sprinter_api.coach as coach_module

    monkeypatch.setattr(coach_module, "MAX_CACHED", 2)
    service = _service(ok, clock)
    keys = [TrainKey("20261215", str(n), "ut") for n in range(4)]
    for key in keys:
        clock.t += 1
        asyncio.run(service.trains([key], "a"))
    assert [service.cached(k, "a") is not None for k in keys] == [False, False, True, True]


def test_cached_entries_are_seen_only_by_who_asked() -> None:
    calls: list[str] = []

    def ok(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, json=virtual_train())

    clock = Clock()
    charged: list[str] = []
    budgets = {"a": None, "b": None, "c": 9}

    def budget(account: str) -> int | None:
        charged.append(account)
        return budgets[account]

    service = _service(ok, clock, budget=budget)

    async def go() -> None:
        await service.trains([KEY_UT], "a")
        assert service.cached(KEY_UT, "a") is not None
        # Another account sees nothing of what "a" asked (the re-estimate reads this).
        assert service.cached(KEY_UT, "b") is None
        # Its first use of that entry costs it a call from its budget, like an NS call would;
        # after that it is free for it too.
        assert (await service.trains([KEY_UT], "b"))[KEY_UT] is not None
        assert charged == ["a", "b"] and len(calls) == 1
        assert service.cached(KEY_UT, "b") is not None
        await service.trains([KEY_UT], "b")
        assert charged == ["a", "b"]
        # An account whose budget is spent gets 429 for a cached entry as for an uncached one.
        with pytest.raises(CoachBudgetSpent):
            await service.trains([KEY_UT], "c")
        with pytest.raises(CoachBudgetSpent):
            await service.trains([KEY_ASD], "c")
        # What an account asked for is forgotten with the entry.
        clock.t += COMPOSITION_TTL_S + 1
        assert service.cached(KEY_UT, "a") is None

    asyncio.run(go())


def test_a_reestimate_never_sees_another_accounts_trains(
    app: TestClient, ns: FakeVirtualTrain, fixture_snapshot: Path
) -> None:
    view = search(app, ids_by_code(fixture_snapshot))
    it = rotterdam_bet(view)
    assert app.post("/api/coach", json=coach_body(view, it), headers=AUTH).status_code == 200
    transfer = it["legs"][1]
    lookup = view["lookup"]
    body = {
        "complexIdx": transfer["complexIdx"],
        "fromPlatformIdx": transfer["from"]["plannedIdx"],
        "toPlatformCode": lookup["platforms"][str(transfer["to"]["plannedIdx"])]["code"],
        "inboundTripIdx": transfer["inboundTripIdx"],
        "onwardTripIdx": transfer["onwardTripIdx"],
        "at": it["legs"][0]["arrival"],
        "profileId": "running",
        "snapshotId": view["snapshotId"],
        "trainNumbers": [
            lookup["trips"][str(transfer[k])]["trainNumber"]
            for k in ("inboundTripIdx", "onwardTripIdx")
        ],
        "serviceDate": "20261214",
    }
    mine = app.post("/api/reestimate", json=body, headers=AUTH).json()
    assert mine["assumptions"][0]["code"] == "coach"
    _, token = make_account(app, "someone-else")
    use_session(app, token)
    theirs = app.post("/api/reestimate", json=body, headers=AUTH).json()
    assert theirs["assumptions"][0]["code"] == "best-door"


@pytest.mark.parametrize(
    "raw",
    [
        '"savingS": NaN',
        '"savingS": Infinity',
        '"savingS": 1e400',
        '"savingS": 9007199254740993',
        '"savingS": 700000',
    ],
)
def test_coach_refuses_numbers_that_are_not_finite_or_too_large(
    app: TestClient, fixture_snapshot: Path, raw: str
) -> None:
    view = search(app, ids_by_code(fixture_snapshot))
    it = {**rotterdam_bet(view), "savingS": 123456789}
    text = json.dumps(coach_body(view, it)).replace('"savingS": 123456789', raw)
    r = app.post("/api/coach", content=text.encode(), headers=AUTH)
    assert (r.status_code, r.json()["code"]) == (422, "invalid-request")
