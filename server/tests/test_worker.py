"""Worker: scheduling arithmetic, nightly snapshot job, housekeeping, refit, realtime wiring."""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import os
import shutil
from datetime import date, datetime
from datetime import time as dtime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import polars as pl
import pytest
from pydantic import SecretStr

from change_time_files import write_change_times
from feeds import NETWORK, write_feed
from sprinter_data.ns.change_times import load_change_times
from sprinter_data.realtime.overlay_file import read_overlay_model
from sprinter_data.realtime.poller import FeedPoller
from sprinter_data.settings import DataPaths, Settings
from sprinter_data.snapshot.arrow_io import read_snapshot
from sprinter_data.snapshot.build import CHANGE_TIMES_ATTRIBUTION
from sprinter_worker import jobs
from sprinter_worker import main as worker_main

AMS = ZoneInfo("Europe/Amsterdam")
REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "data/fixtures/snapshots/contract-sample"


def test_seconds_until() -> None:
    at = dtime(4, 30)
    assert worker_main.seconds_until(at, datetime(2026, 12, 11, 3, 0, tzinfo=AMS)) == 5400
    assert worker_main.seconds_until(at, datetime(2026, 12, 11, 4, 30, tzinfo=AMS)) == 86400
    monthly = worker_main.seconds_until(
        dtime(5, 30), datetime(2026, 12, 11, 6, 0, tzinfo=AMS), day_of_month=5
    )
    target = datetime(2027, 1, 5, 5, 30, tzinfo=AMS)
    assert monthly == (target - datetime(2026, 12, 11, 6, 0, tzinfo=AMS)).total_seconds()


def test_download_feed_is_conditional(tmp_path: Path) -> None:
    paths = DataPaths(tmp_path)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.headers.get("If-Modified-Since") == "Fri, 11 Dec 2026 03:00:00 GMT":
            return httpx.Response(304)
        return httpx.Response(
            200,
            content=b"zipbytes",
            headers={"Last-Modified": "Fri, 11 Dec 2026 03:00:00 GMT", "ETag": '"v1"'},
        )

    transport = httpx.MockTransport(handler)
    first = jobs.download_feed(paths, "ops@example.org", transport=transport)
    assert first.read_bytes() == b"zipbytes"
    second = jobs.download_feed(paths, "ops@example.org", transport=transport)
    assert second == first
    assert seen[1].headers["If-None-Match"] == '"v1"'
    assert "ops@example.org" in seen[0].headers["User-Agent"]
    with pytest.raises(httpx.HTTPStatusError):
        jobs.download_feed(
            DataPaths(tmp_path / "b"),
            "c",
            transport=httpx.MockTransport(lambda _: httpx.Response(500)),
        )


def test_build_daily_snapshot_and_prune(tmp_path: Path) -> None:
    paths = DataPaths(tmp_path)
    feed = write_feed(tmp_path / "feed.zip", NETWORK)
    paths.snapshots.mkdir(parents=True)
    for old in ("nl-old-1", "nl-old-2"):
        (paths.snapshots / old).mkdir()
    os.utime(paths.snapshots / "nl-old-1", (1, 1))
    snapshot_id = jobs.build_daily_snapshot(paths, feed, date(2026, 12, 14))
    assert snapshot_id.startswith("nl-20261214-")
    current = jobs.current_snapshot_dir(paths)
    assert current is not None and current.name == snapshot_id
    manifest = json.loads((current / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["service_dates"] == [
        "20261214",
        "20261215",
        "20261216",
        "20261217",
        "20261218",
    ]  # five days by default
    remaining = sorted(p.name for p in paths.snapshots.iterdir() if p.is_dir())
    assert remaining == sorted([snapshot_id, "nl-old-2"])
    # Re-running the same day reuses the built snapshot.
    assert jobs.build_daily_snapshot(paths, feed, date(2026, 12, 14)) == snapshot_id


def test_snapshot_days_setting_builds_its_own_snapshot(tmp_path: Path) -> None:
    paths = DataPaths(tmp_path)
    feed = write_feed(tmp_path / "feed.zip", NETWORK)
    five = jobs.build_daily_snapshot(paths, feed, date(2026, 12, 14))
    two = jobs.build_daily_snapshot(paths, feed, date(2026, 12, 14), days=2)
    assert "-5d-" in five and "-2d-" in two
    current = jobs.current_snapshot_dir(paths)
    assert current is not None and current.name == two
    manifest = json.loads((current / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["service_dates"] == ["20261214", "20261215"]


def _station_times(paths: DataPaths, snapshot_id: str) -> dict[str, int]:
    _, tables = read_snapshot(paths.snapshots / snapshot_id)
    rows = tables.tables["complexes"].to_pylist()
    return {r["complex_id"]: r["standard_change_s"] for r in rows}


def test_snapshot_id_names_the_change_times_file(tmp_path: Path) -> None:
    """Decision D28: the committed file is a build input, so a new file builds a new snapshot,
    and the worker's start notices a snapshot built with another file."""
    paths = DataPaths(tmp_path)
    paths.change_times = write_change_times(tmp_path / "official" / "ct.csv")
    feed = write_feed(tmp_path / "feed.zip", NETWORK)
    first = jobs.build_daily_snapshot(paths, feed, date(2026, 12, 14))
    sha = load_change_times(paths.change_times).sha256
    assert first.endswith(f"-ct{sha[:8]}")
    assert _station_times(paths, first)["stoparea:rtd"] == 300
    manifest = json.loads((paths.snapshots / first / "manifest.json").read_text(encoding="utf-8"))
    assert CHANGE_TIMES_ATTRIBUTION in manifest["attribution"]
    assert not jobs.needs_snapshot(paths)
    write_change_times(paths.change_times, {"rtd": 240, "sdm": 300, "ut": 300})
    assert jobs.needs_snapshot(paths)
    second = jobs.build_daily_snapshot(paths, feed, date(2026, 12, 14))
    assert second != first and second.rsplit("-", 1)[0] == first.rsplit("-", 1)[0]
    assert _station_times(paths, second)["stoparea:rtd"] == 240
    assert not jobs.needs_snapshot(paths)


@pytest.mark.parametrize("broken", ["missing", "invalid"])
def test_a_broken_change_times_file_never_stops_the_timetable(
    tmp_path: Path, broken: str, caplog: pytest.LogCaptureFixture
) -> None:
    paths = DataPaths(tmp_path)
    paths.change_times = tmp_path / "ct.csv"
    if broken == "invalid":
        paths.change_times.write_text("code,name,change_s\n", encoding="utf-8")
    feed = write_feed(tmp_path / "feed.zip", NETWORK)
    with caplog.at_level(logging.WARNING, logger="sprinter.worker"):
        snapshot_id = jobs.build_daily_snapshot(paths, feed, date(2026, 12, 14))
    assert snapshot_id.endswith("-ctnone")
    assert "official change times not used; pass 1 uses the mode defaults" in caplog.text
    assert set(_station_times(paths, snapshot_id).values()) == {-1}
    assert not jobs.needs_snapshot(paths)  # no rebuild at every start


@pytest.mark.parametrize(("value", "ok"), [("1", True), ("14", True), ("0", False), ("15", False)])
def test_snapshot_days_setting_is_bounded(
    monkeypatch: pytest.MonkeyPatch, value: str, ok: bool
) -> None:
    monkeypatch.setenv("SPRINTER_SNAPSHOT_DAYS", value)
    if ok:
        assert Settings(_env_file=None).sprinter_snapshot_days == int(value)
    else:
        with pytest.raises(ValueError):
            Settings(_env_file=None)


def test_current_snapshot_dir_handles_garbage(tmp_path: Path) -> None:
    paths = DataPaths(tmp_path)
    assert jobs.current_snapshot_dir(paths) is None
    paths.snapshots.mkdir(parents=True)
    paths.current_snapshot.write_text("not json", encoding="utf-8")
    assert jobs.current_snapshot_dir(paths) is None


def test_archive_housekeeping_compacts_past_days(tmp_path: Path) -> None:
    paths = DataPaths(tmp_path)
    day = paths.archive / "date=2026-12-10"
    day.mkdir(parents=True)
    frame = pl.DataFrame(
        {"fetched_at": [1], "feed": ["f"], "realtime_trip_id": ["r"], "stop_index": [0]}
    )
    frame.write_parquet(day / "a.parquet")
    frame.write_parquet(day / "b.parquet")
    jobs.archive_housekeeping(paths, date(2026, 12, 11))
    assert [p.name for p in day.iterdir()] == ["part-0.parquet"]


def test_archive_housekeeping_writes_the_line_delay_summaries(tmp_path: Path) -> None:
    from test_line_delays import event, feed_zip, local, write_day

    paths = DataPaths(tmp_path)
    today = date(2026, 12, 22)
    days = [date(2026, 12, 21), date(2026, 11, 10), date(2026, 10, 20)]  # the last: too old
    for day in days:
        write_day(paths.archive, day, [event(day, local(day, "08:00"), "GVB:6:1", "s1", 10)])
    jobs.archive_housekeeping(paths, today)  # without the feed: compaction only
    assert not list(paths.archive.glob("*/line-delays*"))
    jobs.archive_housekeeping(paths, today, feed=feed_zip(tmp_path / "feed.zip"))
    written = sorted(p.parent.name for p in paths.archive.glob("*/line-delays-v2.parquet"))
    assert written == ["date=2026-11-10", "date=2026-12-21"]
    # An unreadable feed is logged; compaction is done and the job ends normally.
    (tmp_path / "broken.zip").write_bytes(b"not a zip")
    jobs.archive_housekeeping(paths, today, feed=tmp_path / "broken.zip")


def test_refit_line_delay_model_replaces_the_file_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sprinter_data.delays.line_file import read_line_model
    from test_line_delays import event, feed_zip, local, with_first_stops, write_day

    paths = DataPaths(tmp_path)
    today = date(2026, 12, 22)
    for back in range(1, 31):
        day = date.fromordinal(today.toordinal() - back)
        rows = [event(day, local(day, "12:00") + k, f"GVB:6:{k}", "s1", 10 * k) for k in range(3)]
        write_day(paths.archive, day, with_first_stops(rows))
    paths.feeds.mkdir(parents=True)
    feed_zip(paths.feeds / jobs.FEED_NAME)
    replaced: list[tuple[str, str]] = []
    real_replace = os.replace

    def replace(src: Any, dst: Any) -> None:
        replaced.append((Path(src).name, Path(dst).name))
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    jobs.refit_line_delay_model(paths, today)
    # The 30 day summaries are written first (back-fill), then the model, each by a rename of a
    # uniquely named file in the same directory.
    assert len(replaced) == 31
    tmp_name, target = replaced[-1]
    assert target == "line-delay-model.arrow"
    assert tmp_name.startswith(".line-delay-model.arrow-") and tmp_name.endswith(".tmp")
    assert sorted(p.name for p in paths.line_delay_model.parent.iterdir()) == [target]
    assert paths.line_delay_model.stat().st_mode & 0o777 == 0o644
    header, cols = read_line_model(paths.line_delay_model)
    assert (header.days, header.first_service_date, header.last_service_date) == (
        30,
        "20261122",
        "20261221",
    )
    assert len(cols) > 0  # 90 arrivals of tram GVB:6 at s1 over 30 days


def test_two_writers_of_the_line_model_never_share_a_temporary_file(tmp_path: Path) -> None:
    import threading

    from sprinter_data.delays.line_file import read_line_model, write_line_model
    from test_line_delays import small_model

    header, entries = small_model()
    target = tmp_path / "models" / "line-delay-model.arrow"
    errors: list[BaseException] = []

    def write() -> None:
        try:
            for _ in range(20):
                write_line_model(target, header, entries)
        except BaseException as exc:  # reported below
            errors.append(exc)

    threads = [threading.Thread(target=write) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert read_line_model(target)[0] == header
    assert [p.name for p in target.parent.iterdir()] == [target.name]


def test_a_summary_stays_current_when_a_part_disappears_meanwhile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sprinter_data.delays import line_fit
    from test_line_delays import event, feed_zip, local, with_first_stops, write_day

    day = date(2026, 12, 21)
    rows = with_first_stops([event(day, local(day, "08:00"), "GVB:6:1", "s1", 10)])
    gone = write_day(tmp_path, day, rows, "tripUpdates-080000-1")
    feed = line_fit.read_feed_lines(feed_zip(tmp_path / "feed.zip"))
    assert line_fit.ensure_summaries(tmp_path, [day], feed) == [day]
    folder = gone.parent
    listed = line_fit.day_parts(folder)
    gone.unlink()  # compaction removed it between the listing and the check
    monkeypatch.setattr(line_fit, "day_parts", lambda f: listed)
    assert line_fit.summary_is_current(folder)


def test_refit_delay_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = DataPaths(tmp_path)
    paths.rdt.mkdir(parents=True)
    header = (
        "Service:Train number,Stop:Station code,Stop:Arrival time,Stop:Arrival delay,"
        "Stop:Arrival cancelled,Stop:Platform change"
    )
    csv = f"{header}\n3567,UT,2026-11-02T08:00:00+01:00,1,false,false\n"
    (paths.rdt / "services-2026-11.csv.gz").write_bytes(gzip.compress(csv.encode()))
    monkeypatch.setattr(jobs, "ensure_recent_months", lambda *a, **k: ["2026-11"])
    jobs.refit_delay_model(paths, date(2026, 12, 11), months=1)
    model = json.loads(paths.delay_model.read_text(encoding="utf-8"))
    assert model["months"] == ["2026-11"]


# ---- Worker wiring ------------------------------------------------------------------------------


def make_worker(tmp_path: Path, handler: Any) -> worker_main.Worker:
    settings = Settings(
        _env_file=None,
        sprinter_data_dir=tmp_path,
        ovapi_user_agent_contact="ops@example.org",
        ns_api_key=SecretStr("unused"),
    )
    poller = FeedPoller("ops@example.org", transport=httpx.MockTransport(handler))
    # A fixed clock on the contract sample's evening (see test_realtime.Clock): the overlay
    # keeps only trips running near 'now', so the wall clock would make this date-dependent.
    return worker_main.Worker(settings, poller=poller, clock=lambda: 1_797_029_000.0)


def install_sample_snapshot(paths: DataPaths) -> None:
    paths.snapshots.mkdir(parents=True, exist_ok=True)
    shutil.copytree(SAMPLE, paths.snapshots / "contract-sample-v1")
    jobs.write_current_pointer(paths, "contract-sample-v1")


def test_worker_realtime_tick_publishes_overlay(tmp_path: Path) -> None:
    from test_realtime import train_feed, trip_feed

    bodies = {"trainUpdates.pb": train_feed(), "tripUpdates.pb": trip_feed()}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=bodies[request.url.path.rsplit("/", 1)[-1]])

    worker = make_worker(tmp_path, handler)
    install_sample_snapshot(worker.paths)

    async def go() -> None:
        await worker.realtime_tick()
        worker.refresh_index()  # unchanged pointer: no reload
        worker.realtime.close()
        await worker.poller.aclose()

    asyncio.run(go())
    overlay = read_overlay_model(worker.paths.overlay)
    assert overlay.snapshot_id == "contract-sample-v1"
    # The cancelled 14:34 train ran ~9 h before the test clock: outside the overlay horizon.
    assert len(overlay.trips) == 2


def test_worker_run_bootstraps_and_stops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    worker = make_worker(tmp_path, lambda _: httpx.Response(304))
    calls: list[str] = []

    def nightly() -> None:
        calls.append("nightly")
        raise RuntimeError("feed down")

    monkeypatch.setattr(worker, "nightly", nightly)

    def monthly() -> None:
        calls.append("monthly")
        raise RuntimeError("archive down")

    monkeypatch.setattr(worker, "monthly", monthly)

    def line_model() -> None:
        calls.append("line model")
        raise RuntimeError("archive down")

    monkeypatch.setattr(worker, "line_model", line_model)
    monkeypatch.setattr(worker_main, "POLL_EVERY_S", 0.01)

    async def tick() -> None:
        calls.append("tick")
        if calls.count("tick") >= 2:
            worker.stop.set()
        raise RuntimeError("cycle failed")  # must not kill the loop

    monkeypatch.setattr(worker, "realtime_tick", tick)
    asyncio.run(asyncio.wait_for(worker.run(), timeout=5))
    assert calls[:2] == ["nightly", "monthly"]
    assert calls.count("tick") >= 2
    # Without a line delay model it is fitted in the background, while polling goes on.
    assert calls.count("line model") == 1


def test_worker_start_skips_the_build_for_a_current_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = make_worker(tmp_path, lambda _: httpx.Response(304))
    worker.paths.change_times = write_change_times(tmp_path / "ct.csv")
    tag = jobs.build_tag(load_change_times(worker.paths.change_times), worker.paths.modes)
    worker.paths.snapshots.mkdir(parents=True)
    shutil.copytree(SAMPLE, worker.paths.snapshots / f"nl-20261214-5d-0-{tag}")
    jobs.write_current_pointer(worker.paths, f"nl-20261214-5d-0-{tag}")
    calls: list[str] = []
    monkeypatch.setattr(worker, "nightly", lambda: calls.append("nightly"))
    monkeypatch.setattr(worker, "monthly", lambda: calls.append("monthly"))
    worker.paths.line_delay_model.parent.mkdir(parents=True, exist_ok=True)
    worker.paths.line_delay_model.write_bytes(b"")  # a line model exists: not fitted at start
    monkeypatch.setattr(worker, "line_model", lambda: calls.append("line model"))

    async def tick() -> None:
        worker.stop.set()

    monkeypatch.setattr(worker, "realtime_tick", tick)
    asyncio.run(asyncio.wait_for(worker.run(), timeout=5))
    assert calls == ["monthly"]  # no delay model yet; the snapshot is current


def test_worker_daily_loop_runs_job(tmp_path: Path) -> None:
    worker = make_worker(tmp_path, lambda _: httpx.Response(304))
    ran: list[int] = []

    def job() -> None:
        ran.append(1)
        if len(ran) == 2:
            worker.stop.set()
        raise RuntimeError("job failed")  # logged, loop continues

    asyncio.run(asyncio.wait_for(worker._daily("t", job, lambda: 0.0), timeout=5))
    assert len(ran) == 2


def test_worker_nightly_and_monthly_call_jobs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = make_worker(tmp_path, lambda _: httpx.Response(304))
    calls: list[str] = []
    monkeypatch.setattr(
        jobs, "download_feed", lambda paths, contact: calls.append("dl") or Path("f")
    )
    monkeypatch.setattr(
        jobs, "build_daily_snapshot", lambda *a, **k: calls.append(f"build {k}") or "id"
    )
    monkeypatch.setattr(
        jobs, "archive_housekeeping", lambda *a, **k: calls.append(f"housekeeping {k}")
    )
    monkeypatch.setattr(jobs, "refit_delay_model", lambda *a, **k: calls.append("refit"))
    monkeypatch.setattr(jobs, "refit_line_delay_model", lambda *a: calls.append("line refit"))
    worker.nightly()
    worker.monthly()
    assert calls == [
        "dl",
        "build {'days': 5}",
        "housekeeping {'feed': PosixPath('f')}",
        "refit",
        "line refit",
    ]

    # A failed rail refit still refits the lines (and the failure is raised for the log).
    def rail_down(*a: Any, **k: Any) -> None:
        raise RuntimeError("rdt down")

    monkeypatch.setattr(jobs, "refit_delay_model", rail_down)
    with pytest.raises(RuntimeError, match="rdt down"):
        worker.monthly()
    assert calls[-1] == "line refit" and calls.count("line refit") == 2


def test_the_heavy_jobs_never_run_at_the_same_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The heavy parts of nightly, monthly and the line delay fit hold one lock: the background
    line fit started while the nightly snapshot builds waits for it, and so does the monthly
    rail fit; the monthly job's own line fit takes the lock again without a deadlock."""
    import threading

    worker = make_worker(tmp_path, lambda _: httpx.Response(304))
    events: list[str] = []
    building = threading.Event()
    release = threading.Event()

    def build(*args: Any, **kwargs: Any) -> str:
        events.append("nightly start")
        building.set()
        assert release.wait(5)
        return "id"

    def rail(paths: Any, today: Any, *, heavy: Any) -> None:
        with heavy:
            events.append("rail fit")

    monkeypatch.setattr(jobs, "download_feed", lambda paths, contact: Path("f"))
    monkeypatch.setattr(jobs, "build_daily_snapshot", build)
    monkeypatch.setattr(jobs, "archive_housekeeping", lambda *a, **k: events.append("nightly end"))
    monkeypatch.setattr(jobs, "refit_delay_model", rail)
    monkeypatch.setattr(jobs, "refit_line_delay_model", lambda *a: events.append("line fit"))

    nightly = threading.Thread(target=worker.nightly)
    nightly.start()
    assert building.wait(5)
    line = threading.Thread(target=worker.line_model)
    monthly = threading.Thread(target=worker.monthly)
    line.start()
    monthly.start()
    line.join(0.3)
    assert line.is_alive() and monthly.is_alive()  # both wait for the nightly job
    assert events == ["nightly start"]
    release.set()
    for t in (nightly, line, monthly):
        t.join(5)
        assert not t.is_alive()
    assert events[:2] == ["nightly start", "nightly end"]
    assert sorted(events[2:]) == ["line fit", "line fit", "rail fit"]


def test_downloads_run_outside_the_heavy_job_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stalled download holds up no other job: the GTFS feed and the Rijden de Treinen months
    are fetched without the lock, which another process (a fit by hand) can see."""
    from sprinter_data.heavy_lock import HeavyJobLock

    worker = make_worker(tmp_path, lambda _: httpx.Response(304))
    other = HeavyJobLock(worker.paths.heavy_lock)  # as a fit in another process holds it
    seen: dict[str, bool] = {}

    def free() -> bool:
        if other.acquire(blocking=False):
            other.release()
            return True
        return False

    def download(paths: Any, contact: str) -> Path:
        seen["feed download"] = free()
        return Path("f")

    def months(*args: Any, **kwargs: Any) -> list[str]:
        seen["rail download"] = free()
        return ["2026-11"]

    def fit(*args: Any, **kwargs: Any) -> Any:
        seen["rail fit"] = free()
        raise RuntimeError("stop here")

    monkeypatch.setattr(jobs, "download_feed", download)
    monkeypatch.setattr(
        jobs, "build_daily_snapshot", lambda *a, **k: seen.setdefault("build", free())
    )
    monkeypatch.setattr(jobs, "archive_housekeeping", lambda *a, **k: None)
    monkeypatch.setattr(jobs, "ensure_recent_months", months)
    monkeypatch.setattr(jobs, "build_model", fit)
    monkeypatch.setattr(
        jobs, "refit_line_delay_model", lambda *a: seen.setdefault("line fit", free())
    )
    worker.nightly()
    with pytest.raises(RuntimeError, match="stop here"):
        worker.monthly()
    assert seen == {
        "feed download": True,
        "build": False,
        "rail download": True,
        "rail fit": False,
        "line fit": False,
    }
    assert worker.paths.heavy_lock == tmp_path / "runtime" / ".heavy-jobs.lock"


def test_a_job_gives_up_when_another_heavy_job_holds_the_lock_too_long(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A fit started by hand and then suspended keeps the lock; the nightly job says it waits,
    gives up after ``HEAVY_WAIT_S`` (``HeavyJobBusy``) and runs again the next night, instead of
    stopping the snapshots for good."""
    from sprinter_data.heavy_lock import HeavyJobBusy, HeavyJobLock

    worker = make_worker(tmp_path, lambda _: httpx.Response(304))
    other = HeavyJobLock(worker.paths.heavy_lock)
    other.acquire()
    built: list[bool] = []
    monkeypatch.setattr(worker_main, "HEAVY_WAIT_S", 0.2)
    monkeypatch.setattr(jobs, "download_feed", lambda *a, **k: Path("f"))
    monkeypatch.setattr(jobs, "build_daily_snapshot", lambda *a, **k: built.append(True))
    try:
        with caplog.at_level(logging.INFO, logger="sprinter.worker"):
            with pytest.raises(HeavyJobBusy):
                worker.nightly()
        assert built == []
        assert "waiting for another heavy job" in caplog.text
    finally:
        other.release()
    monkeypatch.setattr(jobs, "archive_housekeeping", lambda *a, **k: None)
    worker.nightly()  # free again: the job runs
    assert built == [True]


def test_a_snapshot_of_another_builder_version_is_rebuilt(tmp_path: Path) -> None:
    """The builder's version ends the snapshot id with the change-times file, so a new image
    whose builder writes other output builds today's snapshot again when the worker starts."""
    paths = DataPaths(tmp_path)
    paths.change_times = write_change_times(tmp_path / "official" / "ct.csv")
    feed = write_feed(tmp_path / "feed.zip", NETWORK)
    snapshot_id = jobs.build_daily_snapshot(paths, feed, date(2026, 12, 14))
    tag = jobs.build_tag(load_change_times(paths.change_times), paths.modes)
    assert snapshot_id.endswith(f"-{tag}")
    assert f"-b{jobs.BUILDER_VERSION}-m" in snapshot_id
    assert not jobs.needs_snapshot(paths)
    older = snapshot_id.replace(f"-b{jobs.BUILDER_VERSION}-", "-b0-")
    (paths.snapshots / snapshot_id).rename(paths.snapshots / older)
    jobs.write_current_pointer(paths, older)
    assert jobs.needs_snapshot(paths)


def test_a_changed_mode_configuration_rebuilds_the_snapshot(tmp_path: Path) -> None:
    """The mode configuration's sha256 is part of the snapshot id, so enabling or disabling a
    mode in config/modes.yaml builds today's timetable again when the worker starts."""
    paths = DataPaths(tmp_path)
    paths.change_times = write_change_times(tmp_path / "official" / "ct.csv")
    paths.modes = tmp_path / "config" / "modes.yaml"
    paths.modes.parent.mkdir()
    text = (REPO / "config" / "modes.yaml").read_text(encoding="utf-8")
    paths.modes.write_text(text, encoding="utf-8")
    feed = write_feed(tmp_path / "feed.zip", NETWORK)
    first = jobs.build_daily_snapshot(paths, feed, date(2026, 12, 14))
    assert f"-{jobs.modes_tag(paths.modes)}-ct" in first
    assert not jobs.needs_snapshot(paths)
    metro_on = "  - mode: metro\n    enabled: true\n"
    assert metro_on in text
    paths.modes.write_text(text.replace(metro_on, metro_on.replace("true", "false")), "utf-8")
    assert jobs.needs_snapshot(paths)
    second = jobs.build_daily_snapshot(paths, feed, date(2026, 12, 14))
    assert second != first
    assert second.split("-m")[0] == first.split("-m")[0]
    assert second.rsplit("-", 1)[1] == first.rsplit("-", 1)[1]  # the same change-times file
    _, tables = read_snapshot(paths.snapshots / second)
    assert {r["mode"] for r in tables["routes"].to_pylist()} == {"rail", "bus"}  # no metro
    assert not jobs.needs_snapshot(paths)
    paths.modes.unlink()
    assert jobs.needs_snapshot(paths)  # unreadable: the build reports why
