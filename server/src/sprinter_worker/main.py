"""Worker entry point: an asyncio scheduler for the realtime poller and the nightly jobs.

- every minute: poll the OVapi feeds, publish ``overlay.arrow``, archive changes;
- nightly (04:30 Europe/Amsterdam): download GTFS-NL if changed, build the snapshot of
  ``SPRINTER_SNAPSHOT_DAYS`` service days from today and make it current; compact the realtime
  archive partitions of the two days before today and write the missing line delay summaries;
- monthly (the 5th, 05:30): refit the rail delay model from the three latest published Rijden de
  Treinen months, then the metro, tram and bus model from the archive (also when the rail refit
  fails).

On start, the nightly job runs at once when there is no current snapshot or the current one was
built by another snapshot builder version, or with another mode configuration
(``config/modes.yaml``) or official change-times file than the image holds
(``jobs.needs_snapshot``), and the monthly job when there is no delay model. When there is no
line delay model, it is fitted in the background while polling runs. Blocking jobs run in a
thread so polling never stalls. The memory-heavy parts of the jobs (the snapshot build, archive
compaction and line delay summaries, the delay-model fits) hold one lock
(``sprinter_data.heavy_lock``: re-entrant in the worker, exclusive against a fit started by
hand in another process), so they never run at the same time: their peaks (the snapshot build
and compaction up to about 2.8 GiB, a day's line summary about 1.1 GiB) never add up in the
worker's 4 GB. A job that finds another running waits for it. The downloads (GTFS-NL and the
Rijden de Treinen months) run outside the lock, so a slow download holds up no other job.
Run: ``python -m sprinter_worker.main``.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import time
from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager
from datetime import date, datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from zoneinfo import ZoneInfo

from sprinter_data.heavy_lock import HeavyJobLock
from sprinter_data.logsetup import configure_logging
from sprinter_data.realtime.archive import RealtimeArchive
from sprinter_data.realtime.overlay import SnapshotIndex
from sprinter_data.realtime.poller import FeedPoller
from sprinter_data.realtime.service import RealtimeService
from sprinter_data.settings import DataPaths, Settings, load_settings
from sprinter_data.snapshot.arrow_io import read_snapshot, release_arrow_memory

from . import jobs

AMS = ZoneInfo("Europe/Amsterdam")
POLL_EVERY_S = 60.0
NIGHTLY_AT = dtime(4, 30)
MONTHLY_DAY, MONTHLY_AT = 5, dtime(5, 30)
HEAVY_WAIT_S = 2 * 3600.0
"""How long a job waits for the heavy-job lock before it gives up until its next time."""

log = logging.getLogger("sprinter.worker")


def seconds_until(at: dtime, now: datetime, *, day_of_month: int | None = None) -> float:
    """Seconds from ``now`` (aware) to the next local ``at`` (optionally on a day of month)."""
    local = now.astimezone(AMS)
    candidate = datetime.combine(local.date(), at, tzinfo=AMS)
    while candidate <= local or (day_of_month is not None and candidate.day != day_of_month):
        candidate = datetime.combine(candidate.date() + timedelta(days=1), at, tzinfo=AMS)
    return (candidate - local).total_seconds()


class Worker:
    def __init__(
        self,
        settings: Settings,
        *,
        poller: FeedPoller | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings
        self.paths: DataPaths = settings.paths
        self.poller = poller or FeedPoller(settings.require_ovapi_contact())
        self.realtime = RealtimeService(
            self.poller, RealtimeArchive(self.paths.archive), self.paths.overlay, clock=clock
        )
        self._index_dir: Path | None = None
        self._background: list[asyncio.Task[None]] = []
        self._heavy = HeavyJobLock(self.paths.heavy_lock)
        """Held by every memory-heavy part of a job, so only one runs (downloads run outside)."""
        self.stop = asyncio.Event()

    def refresh_index(self) -> None:
        folder = jobs.current_snapshot_dir(self.paths)
        if folder is None or folder == self._index_dir:
            return
        manifest, tables = read_snapshot(folder)
        self.realtime.set_index(SnapshotIndex(manifest.snapshot_id, tables))
        del tables  # the index holds copies of what it needs
        release_arrow_memory()
        self._index_dir = folder
        log.info("realtime now maps onto snapshot %s", manifest.snapshot_id)

    async def realtime_tick(self) -> None:
        await asyncio.to_thread(self.refresh_index)
        await self.realtime.poll_once()

    def nightly(self) -> None:
        today = datetime.now(AMS).date()
        feed = jobs.download_feed(self.paths, self.settings.require_ovapi_contact())
        with self._heavy_section():
            jobs.build_daily_snapshot(
                self.paths, feed, today, days=self.settings.sprinter_snapshot_days
            )
            jobs.archive_housekeeping(self.paths, today, feed=feed)
            self.realtime.archive.forget_before((today - timedelta(days=1)).strftime("%Y%m%d"))

    def monthly(self) -> None:
        today = datetime.now(AMS).date()
        try:
            jobs.refit_delay_model(self.paths, today, heavy=self._heavy_section())
        finally:
            self.line_model(today)

    def _heavy_section(self) -> AbstractContextManager[None]:
        """The heavy-job lock for one memory-heavy part of a job. It logs when another job holds
        it, and gives up after ``HEAVY_WAIT_S`` (``HeavyJobBusy``: the job fails and runs again
        at its next time), so a fit started by hand and then suspended cannot stop the nightly
        snapshots for good."""
        return self._heavy.held(
            lambda: log.info("waiting for another heavy job to end (%s)", self.paths.heavy_lock),
            timeout=HEAVY_WAIT_S,
        )

    def line_model(self, today: date | None = None) -> None:
        with self._heavy_section():
            jobs.refit_line_delay_model(self.paths, today or datetime.now(AMS).date())

    async def _line_model_once(self) -> None:
        try:
            await asyncio.to_thread(self.line_model)
        except Exception:
            log.exception("initial line delay model fit failed; retrying on the 5th")

    async def _every(self, seconds: float, tick: Callable[[], Awaitable[None]]) -> None:
        while not self.stop.is_set():
            try:
                await tick()
            except Exception:  # a failed cycle must not kill the worker
                log.exception("realtime cycle failed")
            await self._sleep(seconds)

    async def _daily(
        self, name: str, job: Callable[[], None], next_in: Callable[[], float]
    ) -> None:
        while not self.stop.is_set():
            await self._sleep(next_in())
            if self.stop.is_set():
                break
            try:
                await asyncio.to_thread(job)
            except Exception:
                log.exception("%s job failed", name)

    async def _sleep(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self.stop.wait(), timeout=max(seconds, 0.0))
        except TimeoutError:
            pass

    async def run(self, *, bootstrap: bool = True) -> None:
        if bootstrap and await asyncio.to_thread(jobs.needs_snapshot, self.paths):
            try:
                await asyncio.to_thread(self.nightly)  # first start or new inputs: build now
            except Exception:
                log.exception("initial snapshot build failed; retrying tonight")
        if bootstrap and not self.paths.delay_model.is_file():
            try:
                await asyncio.to_thread(self.monthly)  # first start: fit a delay model now
            except Exception:
                log.exception("initial delay-model fit failed; retrying on the 5th")
        if bootstrap and not self.paths.line_delay_model.is_file():
            # May summarise up to 56 archive days first: in the background, polling goes on.
            self._background.append(asyncio.create_task(self._line_model_once()))
        tasks = [
            asyncio.create_task(self._every(POLL_EVERY_S, self.realtime_tick)),
            asyncio.create_task(
                self._daily(
                    "nightly", self.nightly, lambda: seconds_until(NIGHTLY_AT, datetime.now(AMS))
                )
            ),
            asyncio.create_task(
                self._daily(
                    "monthly",
                    self.monthly,
                    lambda: seconds_until(MONTHLY_AT, datetime.now(AMS), day_of_month=MONTHLY_DAY),
                )
            ),
        ]
        tasks += self._background
        try:
            await self.stop.wait()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.realtime.close()
            await self.poller.aclose()


def main() -> int:  # pragma: no cover - process wiring, exercised in the container
    configure_logging()
    worker = Worker(load_settings())

    async def _run() -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, worker.stop.set)
        await worker.run()

    asyncio.run(_run())
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
