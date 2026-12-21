"""The engine host with many accounts: fits only in the background worker, one at a time and
once per account; status and the calibration view never fit or build an engine; compact fits;
a bounded number of full fits; only searches keep calibrated engines; deleted accounts stay
deleted; a reload drops calibrated engines first; shared timetables; shutdown order."""

from __future__ import annotations

import os
import threading
import time
import tracemalloc
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api_helpers import (
    AUTH,
    FIXTURE_GTFS,
    account_id,
    install_delay_model,
    install_snapshot,
    make_account,
    services,
    step_up,
    use_session,
)
from sprinter_api import engine_host as eh
from sprinter_api.calibration import compact, fit_records, learn, read_settings, same_state
from sprinter_api.engine_host import MAX_VIEWS, EngineHost, HostOptions
from sprinter_contracts.modes import load_mode_config
from sprinter_contracts.outcome import OutcomeRecord
from sprinter_data.settings import DataPaths
from sprinter_data.snapshot.build import ensure_snapshot
from test_api_calibration import LOGGED, QUICK, REPO, app, calibration, outcome, post, search


@pytest.fixture(scope="module")
def fixture_snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("fixture") / "tt2027_20261214"
    ensure_snapshot(FIXTURE_GTFS, out, load_mode_config(REPO / "config/modes.yaml"))
    return out


@pytest.fixture
def data_dir(tmp_path: Path, fixture_snapshot: Path) -> Path:
    install_snapshot(tmp_path, fixture_snapshot, "tt2027_20261214")
    install_delay_model(tmp_path)
    return tmp_path


def other(client: Any, username: str) -> TestClient:
    _, token = make_account(client, username)
    c = TestClient(client.app, base_url=client.base_url)
    use_session(c, token)
    return c


def restarted(host: EngineHost, client: Any = None) -> None:
    """As after a restart: no fit or calibrated engine in memory. With ``client``, the stored
    fits go too (as before an account's first fit)."""
    with host._lock:
        host._summaries.clear()
        host._views.clear()
        host._engines.clear()
    if client is not None:
        services(client).outcomes.run(lambda db: db.execute("DELETE FROM fits"))


def test_status_and_the_calibration_view_never_fit_in_the_request(data_dir: Path) -> None:
    options = HostOptions(
        calibration_debounce_s=0.0, calibration_min_interval_s=0.0, fit_wait_s=0.2
    )
    with app(data_dir, options=options) as (client, host):
        view = search(client)
        post(client, outcome(view, "a"))
        host.wait_idle(60)
        restarted(host, client)  # nothing kept or stored: the account's first fit
        threads: list[str] = []
        release = threading.Event()
        real = host._learn

        def slow(account: str, loaded: Any) -> Any:
            threads.append(threading.current_thread().name)
            release.wait(30)
            return real(account, loaded)

        host._learn = slow  # type: ignore[method-assign]
        started = time.perf_counter()
        status = client.get("/api/status", headers=AUTH).json()["calibration"]
        assert time.perf_counter() - started < 5  # answered from what is known
        assert (status["updating"], status["inUse"], status["learning"]) == (True, False, "on")
        r = client.get("/api/calibration", headers=AUTH)  # waits 0.2 s for the first fit
        assert (r.status_code, r.json()["code"]) == (503, "calibration-pending")
        assert int(r.headers["Retry-After"]) > 0
        release.set()
        host.wait_idle(60)
        assert threads and set(threads) == {"sprinter-calibration"}
        assert calibration(client)["outcomesUsed"] == 1
        status = client.get("/api/status", headers=AUTH).json()["calibration"]
        assert (status["updating"], status["inUse"]) == (False, True)


def test_fits_are_deduplicated_and_run_one_at_a_time(data_dir: Path) -> None:
    with app(data_dir) as (client, host):
        view = search(client)
        users = [client] + [other(client, f"user{k}") for k in range(2)]
        for k, c in enumerate(users):
            post(c, outcome(view, f"o{k}"))
        host.wait_idle(60)
        restarted(host, client)  # nothing stored: each needs a fit
        calls: list[str] = []
        running = [0, 0]  # now, most at once
        lock = threading.Lock()
        real = host._learn

        def counting(account: str, loaded: Any) -> Any:
            with lock:
                calls.append(account)
                running[0] += 1
                running[1] = max(running[1], running[0])
            time.sleep(0.2)
            try:
                return real(account, loaded)
            finally:
                with lock:
                    running[0] -= 1

        host._learn = counting  # type: ignore[method-assign]
        threads = [
            threading.Thread(target=lambda c=c: c.get("/api/status", headers=AUTH))
            for c in users
            for _ in range(10)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        host.wait_idle(60)
        assert sorted(calls) == sorted(account_id(client, n) for n in ("tester", "user0", "user1"))
        assert running[1] == 1  # one fit at a time on the server


def test_a_search_waits_for_its_first_fit_from_the_worker(data_dir: Path) -> None:
    with app(data_dir) as (client, host):
        view = search(client)
        post(client, outcome(view, "a"))
        host.wait_idle(60)
        restarted(host)
        assert search(client)["calibration"] == {"used": True, "outcomes": 1}
    options = HostOptions(
        calibration_debounce_s=0.0, calibration_min_interval_s=0.0, fit_wait_s=0.1
    )
    with app(data_dir, options=options) as (client, host):
        restarted(host, client)
        release = threading.Event()
        real = host._learn

        def slow(account: str, loaded: Any) -> Any:
            release.wait(30)
            return real(account, loaded)

        host._learn = slow  # type: ignore[method-assign]
        # The fit does not come in time: the search plans without calibration, and says so.
        assert search(client)["calibration"] == {"used": False, "outcomes": 0}
        release.set()
        host.wait_idle(60)
        assert search(client)["calibration"] == {"used": True, "outcomes": 1}


def test_fits_read_compact_records_that_fit_the_same(data_dir: Path) -> None:
    with app(data_dir) as (client, host):
        view = search(client)
        for i in range(40):
            body = outcome(view, f"o{i}", outcome=("room", "just", "missed")[i % 3])
            if i % 4 == 0:
                body["record"]["live"] = None
            if i % 5 == 0:
                del body["record"]["predicted"]["personal"]
            post(client, body)
        store = services(client).outcomes
        aid = account_id(client)
        loaded = host.loaded()
        assert loaded is not None
        interpreter = eh.SnapshotInterpreter(loaded.snapshot, loaded.platform_by_code)
        settings = read_settings(store, aid)
        full = learn(store.records(aid), settings, LOGGED, interpreter)
        light = learn(fit_records(store, aid), settings, LOGGED, interpreter)
        a, b = light.fit.state, full.fit.state
        assert a is not None and b is not None
        for name in ("personal", "pairs"):
            left, right = getattr(a, name), getattr(b, name)
            assert left.keys() == right.keys(), name
            for key in left:
                assert left[key] == right[key], (name, key, left[key], right[key])
        assert same_state(a, b)  # CalibrationState compares by identity
        assert light.fit.observations == full.fit.observations
        assert light.history == full.history
        records = store.records(aid) * 50
        tracemalloc.start()
        before = tracemalloc.get_traced_memory()[0]
        kept: Any = [compact(r) for r in records]
        small = tracemalloc.get_traced_memory()[0] - before
        before = tracemalloc.get_traced_memory()[0]
        kept = [OutcomeRecord.model_validate_json(r.model_dump_json()) for r in records]
        big = tracemalloc.get_traced_memory()[0] - before
        tracemalloc.stop()
        del kept
        assert small < big / 2


def test_views_come_from_the_stored_fit_and_never_queue_a_refit(data_dir: Path) -> None:
    with app(data_dir, options=QUICK) as (client, host):
        view = search(client)
        users = [other(client, f"user{k}") for k in range(MAX_VIEWS + 3)]
        for k, c in enumerate(users):
            post(c, outcome(view, f"o{k}"))
        host.wait_idle(240)
        assert len(host._views) == MAX_VIEWS and len(host._summaries) >= len(users)
        dropped = [c for c in users if account_id_of(c) not in host._views]
        assert dropped
        calls: list[str] = []
        real = host._learn

        def counting(account: str, loaded: Any) -> Any:
            calls.append(account)
            return real(account, loaded)

        host._learn = counting  # type: ignore[method-assign]
        for c in [*dropped, *users[-3:]] * 3:  # views in loops, from memory or the database
            assert calibration(c)["outcomesUsed"] == 1
        host.wait_idle(60)
        assert calls == []  # no view asked for a fit
        # A refit (after a change) refreshes the view.
        post(users[0], outcome(view, "again", spare=20))
        host.wait_idle(60)
        assert calibration(users[0])["outcomesUsed"] == 2


def account_id_of(c: TestClient) -> str:
    found: str = c.get("/api/auth/state").json()["account"]["id"]
    return found


def test_queued_fits_age_and_keep_their_minimum_interval(data_dir: Path) -> None:
    options = HostOptions(calibration_debounce_s=0.0, calibration_min_interval_s=10.0)
    with app(data_dir, options=options) as (client, host):
        post(client, outcome(search(client), "a"))
        host.wait_idle(60)
        host.outcomes_changed(account_id(client))
        with host._lock:  # the worker waits out the account's minimum interval
            due = host._due[account_id(client)]
        assert due >= time.monotonic() + 5
        with host._lock:
            now = time.monotonic()
            host._due.clear()
            host._due["waited-long"] = now - eh.URGENT_LEAD_S - 5  # queued, ordinary, aged
            host._ask("first-fit", urgent=True)  # a request waits for this one
            host._due["queued-now"] = now
            host._last_fit["recent"] = now
            host._ask("recent", urgent=True)  # asked, but within its minimum interval
            first, second = host._next(), host._next()
            assert (first, second) == ("waited-long", "first-fit")
            assert host._due["recent"] >= now + 10
            host._due.clear()


def test_only_searches_keep_calibrated_engines(data_dir: Path) -> None:
    with app(
        data_dir,
        options=HostOptions(
            calibration_debounce_s=0.0, calibration_min_interval_s=0.0, calibrated_engines=4
        ),
    ) as (client, host):
        view = search(client)
        users = [other(client, f"user{k}") for k in range(5)]
        for k, c in enumerate(users):
            post(c, outcome(view, f"o{k}", spare=30 + 10 * k))
        host.wait_idle(60)
        assert host._engines == {}  # background fits keep no engine
        builds = [0]
        real = eh._engine_for

        def counting(*a: Any) -> Any:
            builds[0] += 1
            return real(*a)

        eh._engine_for = counting  # type: ignore[assignment]
        try:
            for _ in range(4):
                for c in users:
                    assert c.get("/api/status", headers=AUTH).status_code == 200
            assert builds[0] == 0  # status builds nothing
            for c in users[:2]:
                assert search(c)["calibration"]["used"]
            assert builds[0] == 2 and len(host._engines) == 2
            # A refit replaces the engine an account keeps, and keeps none for the others.
            post(users[0], outcome(view, "again", spare=10))
            post(users[3], outcome(view, "again", spare=10))
            host.wait_idle(60)
            assert set(host._engines) == {account_id(client, "user0"), account_id(client, "user1")}
        finally:
            eh._engine_for = real  # type: ignore[assignment]
        # Calibrated engines search the timetables of the engine in service.
        loaded = host.loaded()
        assert loaded is not None
        for planner in host._engines.values():
            assert planner.engine.timetables is loaded.timetables is loaded.engine.timetables


def test_a_refit_that_ends_after_deletion_keeps_nothing(data_dir: Path) -> None:
    with app(data_dir) as (client, host):
        view = search(client)
        victim = other(client, "victim")
        vid = account_id(client, "victim")
        post(victim, outcome(view, "v1"))
        host.wait_idle(60)
        assert search(victim)["calibration"]["used"] and vid in host._engines
        entered, release = threading.Event(), threading.Event()
        real = host._learn

        def slow(account: str, loaded: Any) -> Any:
            learned = real(account, loaded)
            if account == vid:
                entered.set()
                release.wait(30)
            return learned

        host._learn = slow  # type: ignore[method-assign]
        post(victim, outcome(view, "v2", spare=20))
        assert entered.wait(30)
        token = victim.cookies.get("__Host-sprinter")
        step_up(victim, token)
        r = victim.post("/api/account/delete", json={"confirmUsername": "victim"}, headers=AUTH)
        assert r.status_code == 204
        release.set()
        host.wait_idle(60)
        for table in (host._summaries, host._views, host._engines, host._generation):
            assert vid not in table
        host.outcomes_changed(vid)  # a write that was in flight
        assert vid not in host._due and vid not in host._generation


def test_a_reload_drops_calibrated_engines_before_building(data_dir: Path) -> None:
    building = threading.Event()
    release = threading.Event()
    with app(data_dir) as (client, host):
        view = search(client)
        post(client, outcome(view, "a"))
        host.wait_idle(60)
        assert search(client)["calibration"]["used"] and host._engines
        real_build = host._build

        def slow_build(sources: Any) -> Any:
            building.set()
            release.wait(30)
            return real_build(sources)

        host._build = slow_build  # type: ignore[method-assign]
        manifest = next((data_dir / "runtime/snapshots").glob("*/manifest.json"))
        manifest.touch()
        stamp = manifest.stat().st_mtime_ns + 1_000_000_000
        os.utime(manifest, ns=(stamp, stamp))
        assert host.check(force=True)
        assert building.wait(30)
        assert host._engines == {}  # gone before the new engine is built
        # A search meanwhile plans with a calibrated engine it does not keep.
        assert search(client)["calibration"]["used"]
        assert host._engines == {}
        release.set()
        host.wait_idle(120)
        assert host._engines == {}  # rebuilt on the next search
        assert search(client)["calibration"]["used"] and host._engines


def test_the_worker_stops_before_the_store_closes(tmp_path: Path) -> None:
    host = EngineHost(DataPaths(tmp_path), HostOptions(calibration_debounce_s=3600))
    host.outcomes_changed("a")
    host.stop()
    assert host._worker is None or not host._worker.is_alive()
    host.outcomes_changed("b")  # after stop, nothing more is queued or started
    assert host._worker is None and not host._due


def test_calibrated_engines_cannot_be_turned_off(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="at least 1"):
        EngineHost(DataPaths(tmp_path), HostOptions(calibrated_engines=0))


def test_an_accounts_fits_keep_a_minimum_interval(data_dir: Path) -> None:
    options = HostOptions(calibration_debounce_s=0.0, calibration_min_interval_s=1.5)
    with app(data_dir, options=options) as (client, host):
        view = search(client)
        starts: list[float] = []
        real = host._learn

        def timed(account: str, loaded: Any) -> Any:
            starts.append(time.monotonic())
            return real(account, loaded)

        host._learn = timed  # type: ignore[method-assign]
        post(client, outcome(view, "a"))
        host.wait_idle(60)
        for i in range(4):  # a burst of changes right after a fit: one more fit, later
            post(client, outcome(view, f"b{i}"))
        host.wait_idle(60)
        assert len(starts) == 2
        assert starts[1] - starts[0] >= 1.4


class _SlowOverlayBuild:
    """A ``Timetables`` stand-in: the planned timetable is built; an overlay's build waits for
    ``gate`` and then fails."""

    def __init__(self) -> None:
        self.planned = object()
        self.builds: list[object] = []
        self.entered = threading.Event()
        self.gate = threading.Event()

    def cached(self, overlay: object = None) -> object:
        return self.planned if overlay is None else None

    def timetable(self, overlay: object = None) -> object:
        self.builds.append(overlay)
        if overlay is None:
            return self.planned
        self.entered.set()
        self.gate.wait(30)
        raise RuntimeError("the overlay does not fit the snapshot")


def test_shared_timetables_never_hold_a_planned_search_and_remember_a_failed_overlay() -> None:
    inner = _SlowOverlayBuild()
    shared = eh.SharedTimetables(inner)  # type: ignore[arg-type]
    first, second = object(), object()
    failures: list[BaseException] = []

    def build() -> None:
        try:
            shared.timetable(first)  # type: ignore[arg-type]
        except BaseException as exc:  # the test inspects it
            failures.append(exc)

    worker = threading.Thread(target=build)
    worker.start()
    assert inner.entered.wait(10)
    started = time.perf_counter()
    assert shared.timetable() is inner.planned  # while the overlay build runs
    assert time.perf_counter() - started < 0.5
    inner.gate.set()
    worker.join(10)
    assert [type(e) for e in failures] == [RuntimeError]
    with pytest.raises(eh.TimetableUnavailable):
        shared.timetable(first)  # type: ignore[arg-type]
    assert inner.builds == [first]  # not built again
    with pytest.raises(RuntimeError):
        shared.timetable(second)  # type: ignore[arg-type]  # another overlay is tried
    assert inner.builds == [first, second]


def _realtime_network() -> Any:
    from sprinter_engine.testing import network

    return (
        network()
        .station("a", "A", ["1"])
        .station("b", "B", ["1", "2"])
        .trip("IC 1", [("a", "1", "08:00"), ("b", "1", "08:10")])
        .trip("IC 2", [("a", "1", "09:00"), ("b", "1", "09:10")])
        .build()
    )


def _overlay_columns(trip_id: str, delay_s: int) -> Any:
    from sprinter_contracts.realtime import RealtimeOverlay
    from sprinter_engine.realtime.overlay import OverlayColumns

    model = RealtimeOverlay.model_validate(
        {
            "as_of": 0,
            "snapshot_id": "dsl",
            "sources": [],
            "trips": [{"trip_id": trip_id, "stops": [{"seq": 1, "departure_delay_s": delay_s}]}],
        }
    )
    return OverlayColumns.of(model)


def test_shared_timetables_hold_only_the_published_realtime_timetable() -> None:
    """Every overlay is published in turn (as the API does about once a minute): only the
    published one's realtime timetable stays, plus those that searches still hold. A search
    never builds one."""
    import gc
    import weakref

    snap = _realtime_network().snapshot
    trip_id = snap.trips[0].id
    shared = eh.SharedTimetables.of(snap)
    built_refs = []
    overlay_refs = []
    for minute in range(8):
        overlay = _overlay_columns(trip_id, 60 + minute)
        built = shared.build(overlay)
        shared.publish(overlay)
        built_refs.append(weakref.ref(built))
        overlay_refs.append(weakref.ref(overlay))
        del built, overlay
    gc.collect()
    assert [r() is not None for r in built_refs] == [False] * 7 + [True]
    assert [r() is not None for r in overlay_refs] == [False] * 7 + [True]
    assert len(shared._realtime) == 1

    # A search keeps the pair it picked: its timetable outlives a newer publish while it runs.
    picked = shared.current()
    assert picked is not None and picked[0] is shared.published
    newer = _overlay_columns(trip_id, 300)
    shared.publish(newer)  # not built yet: nothing changes
    assert shared.published is picked[0]
    built = shared.build(newer)  # the builder holds it until it is published
    assert shared.build(newer) is built  # built once
    shared.publish(newer)
    del built
    gc.collect()
    assert shared.published is newer
    assert shared.timetable(picked[0]) is picked[1]
    gone = weakref.ref(picked[1])
    old = picked[0]
    del picked
    gc.collect()
    assert gone() is None
    with pytest.raises(eh.TimetableUnavailable):
        shared.timetable(old)  # never built for a search

    # A new engine loading: unpublished, nothing built, a search holding one keeps it.
    held = shared.current()
    assert held is not None
    shared.drop_realtime()
    assert shared.published is None and shared.current() is None
    assert shared.timetable(held[0]) is held[1]
    later = _overlay_columns(trip_id, 400)
    with pytest.raises(eh.RealtimeDropped):
        shared.build(later)
    shared.publish(held[0])
    assert shared.published is None  # not while dropped
    shared.resume_realtime()
    built = shared.build(later)
    shared.publish(later)
    del built
    assert shared.published is later
    del held
    gc.collect()
    assert len(shared._realtime) == 1


def _blocked_learn(host: EngineHost) -> tuple[threading.Event, list[str]]:
    """Make the worker's fits wait for the returned event; the list records their accounts."""
    gate, order = threading.Event(), []
    real = host._learn

    def blocked(account: str, loaded: Any) -> Any:
        order.append(account)
        gate.wait(30)
        return real(account, loaded)

    host._learn = blocked  # type: ignore[method-assign]
    return gate, order


def _timed(fn: Any) -> tuple[Any, float]:
    started = time.perf_counter()
    result = fn()
    return result, time.perf_counter() - started


def test_a_restart_plans_calibrated_at_once_from_the_stored_fit(data_dir: Path) -> None:
    with app(data_dir) as (client, host):
        view = search(client)
        post(client, outcome(view, "a"))
        host.wait_idle(60)
        found = services(client).outcomes.stored_fit(account_id(client))
        assert found is not None
        loaded = host.loaded()
        assert loaded is not None and found[0].snapshot_id == loaded.manifest.snapshot_id
        assert found[0].log_version == found[1]  # fitted on the log as it is
    # A restart: a new process on the same data. A search that waited for a fit would take the
    # whole 10 s wait, so a bound well below it holds on a loaded machine too.
    with app(data_dir, options=HostOptions(fit_wait_s=10.0)) as (client, host):
        gate, order = _blocked_learn(host)
        answer, took = _timed(lambda: search(client))
        assert answer["calibration"] == {"used": True, "outcomes": 1}
        assert took < 8.0 and order == []  # did not wait for a fit, and asked for none
        status = client.get("/api/status", headers=AUTH).json()["calibration"]
        assert (status["inUse"], status["updating"], status["outcomesUsed"]) == (True, False, 1)
        assert calibration(client)["outcomesUsed"] == 1  # the stored view
        host.wait_idle(60)
        assert order == []  # the stored fit is current: nothing to fit again
        gate.set()
        # The stored fit goes with its account.
        user = other(client, "leaver")
        post(user, outcome(view, "b"))
        host.wait_idle(60)
        uid = account_id(client, "leaver")
        assert services(client).outcomes.stored_fit(uid) is not None
        step_up(user, user.cookies.get("__Host-sprinter"))
        r = user.post("/api/account/delete", json={"confirmUsername": "leaver"}, headers=AUTH)
        assert r.status_code == 204
        assert services(client).outcomes.stored_fit(uid) is None


def test_a_restart_refits_only_what_changed_since_its_fit(data_dir: Path) -> None:
    with app(data_dir) as (client, host):
        view = search(client)
        post(client, outcome(view, "a"))
        host.wait_idle(60)
        changed = other(client, "changed")
        post(changed, outcome(view, "b"))
        host.wait_idle(60)
        cid = account_id(client, "changed")
        # A change that the fit had not seen when the process stopped (the debounce was cut
        # short): the log's version moved past the stored fit's.
        services(client).outcomes.run(
            lambda db: db.execute(
                "UPDATE accounts SET log_version = log_version + 1 WHERE id = ?", (cid,)
            )
        )
    with app(data_dir) as (client, host):
        gate, order = _blocked_learn(host)
        changed = TestClient(client.app, base_url=client.base_url)
        _, token = make_account(client, "changed")
        use_session(changed, token)
        for c in (client, changed):
            assert c.get("/api/status", headers=AUTH).status_code == 200
        status = changed.get("/api/status", headers=AUTH).json()["calibration"]
        assert (status["inUse"], status["updating"]) == (True, True)  # provisional meanwhile
        gate.set()
        host.wait_idle(60)
        assert order == [account_id(client, "changed")]  # the current one was not refitted


def test_a_stored_fit_that_cannot_be_used_plans_without_calibration(data_dir: Path) -> None:
    options = HostOptions(
        calibration_debounce_s=0.0, calibration_min_interval_s=0.0, fit_wait_s=0.2
    )
    with app(data_dir) as (client, host):
        post(client, outcome(search(client), "a"))
        host.wait_idle(60)
    store_path = data_dir / "sprinter.db"
    import json
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(store_path)) as db:
        (summary,) = db.execute("SELECT summary FROM fits").fetchone()
        value = json.loads(summary)
        for entry in value["state"]["personal"].values():
            entry["alpha"] = 50.0  # beyond the caps
        db.execute("UPDATE fits SET summary = ?", (json.dumps(value),))
        db.commit()
    with app(data_dir, options=options) as (client, host):
        gate, _ = _blocked_learn(host)
        answer, took = _timed(lambda: search(client))
        # Planned without calibration; it never waits for the fit held by the 30 s gate.
        assert answer["calibration"]["used"] is False and took < 10.0
        gate.set()
        host.wait_idle(60)
        assert search(client)["calibration"]["used"] is True  # the new fit
    with closing(sqlite3.connect(store_path)) as db:
        db.execute("UPDATE fits SET summary = 'not json'")
        db.commit()
    with app(data_dir, options=options) as (client, host):
        gate, _ = _blocked_learn(host)
        assert search(client)["calibration"]["used"] is False  # waited 0.2 s, then planned
        gate.set()


def test_waiting_for_a_first_fit_holds_no_threadpool_thread(data_dir: Path) -> None:
    """With one threadpool thread, another account's request answers while a search waits
    for its account's first fit. The wait is long (6 s) so the bounds hold on a loaded machine."""
    import anyio

    options = HostOptions(
        calibration_debounce_s=0.0, calibration_min_interval_s=0.0, fit_wait_s=6.0
    )
    with app(data_dir, options=options) as (client, host):
        post(client, outcome(search(client), "a"))
        host.wait_idle(60)
        observer = other(client, "observer")
        observer.portal = client.portal  # the same event loop and threadpool

        async def one_thread() -> None:
            anyio.to_thread.current_default_thread_limiter().total_tokens = 1

        assert client.portal is not None
        client.portal.call(one_thread)
        restarted(host, client)
        gate, order = _blocked_learn(host)
        waited: list[float] = []
        searching = threading.Thread(
            target=lambda: waited.append(_timed(lambda: search(client))[1])
        )
        searching.start()
        deadline = time.monotonic() + 10
        while not order and time.monotonic() < deadline:  # the fit runs: the search waits
            time.sleep(0.01)
        time.sleep(0.1)
        r, took = _timed(lambda: observer.get("/api/profiles", headers=AUTH))
        assert r.status_code == 200 and took < 4.0  # not held behind the 6 s wait
        searching.join(30)
        assert waited and waited[0] >= 5.9  # it did wait, on the event loop
        gate.set()


def test_one_request_per_account_waits_for_its_first_fit(data_dir: Path) -> None:
    # A long wait (5 s) keeps the bounds below apart on a loaded machine.
    options = HostOptions(
        calibration_debounce_s=0.0, calibration_min_interval_s=0.0, fit_wait_s=5.0
    )
    with app(data_dir, options=options) as (client, host):
        post(client, outcome(search(client), "a"))
        host.wait_idle(60)
        restarted(host, client)
        gate, _ = _blocked_learn(host)
        results: list[tuple[bool, float]] = []
        lock = threading.Lock()

        def one() -> None:
            answer, took = _timed(lambda: search(client))
            with lock:
                results.append((answer["calibration"]["used"], took))

        threads = [threading.Thread(target=one) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        gate.set()
        times = sorted(took for _, took in results)
        assert [used for used, _ in results] == [False] * 3
        assert times[-1] >= 4.9 and times[1] < 4.0  # one waited, the others did not


def test_a_waiting_request_puts_its_fit_ahead_of_the_queue(data_dir: Path) -> None:
    options = HostOptions(
        calibration_debounce_s=0.0, calibration_min_interval_s=0.0, fit_wait_s=10.0
    )
    with app(data_dir, options=options) as (client, host):
        view = search(client)
        users = [other(client, f"user{k}") for k in range(4)]
        for k, c in enumerate([*users, client]):
            post(c, outcome(view, f"o{k}"))
        host.wait_idle(60)
        restarted(host, client)
        gate, order = _blocked_learn(host)
        for c in users:  # each queues its fit; the first one runs and waits for the gate
            assert c.get("/api/status", headers=AUTH).status_code == 200
        searching = threading.Thread(target=lambda: search(client))
        searching.start()
        deadline = time.monotonic() + 10
        while not host._waiters and time.monotonic() < deadline:
            time.sleep(0.01)
        gate.set()
        searching.join(30)
        host.wait_idle(60)
        ids = [account_id(client, f"user{k}") for k in range(4)]
        assert order[:2] == [ids[0], account_id(client)]  # the waiting search's fit came next
        assert order[2:] == ids[1:]


def test_a_new_timetable_refits_the_most_recently_active_first(data_dir: Path) -> None:
    with app(data_dir) as (client, host):
        view = search(client)
        users = {name: other(client, name) for name in ("pia", "quin", "rosa")}
        for k, c in enumerate(users.values()):
            post(c, outcome(view, f"o{k}"))
        host.wait_idle(60)
        for name in ("rosa", "pia", "quin"):  # quin is the most recent
            assert users[name].get("/api/status", headers=AUTH).status_code == 200
        gate, order = _blocked_learn(host)
        manifest = next((data_dir / "runtime/snapshots").glob("*/manifest.json"))
        stamp = manifest.stat().st_mtime_ns + 1_000_000_000
        os.utime(manifest, ns=(stamp, stamp))
        assert host.check(force=True)
        deadline = time.monotonic() + 60
        while not order and time.monotonic() < deadline:
            time.sleep(0.01)
        # Meanwhile each plans with what it learned on the previous timetable.
        status = users["pia"].get("/api/status", headers=AUTH).json()["calibration"]
        assert (status["inUse"], status["updating"]) == (True, True)
        gate.set()
        host.wait_idle(120)
        mine = [a for a in order if a in {account_id(client, n) for n in users}]
        assert mine == [account_id(client, n) for n in ("quin", "pia", "rosa")]
