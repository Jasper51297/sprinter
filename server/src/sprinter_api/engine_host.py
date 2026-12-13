"""One routing engine for the API process: loading, reloading, warm-up, overlay, limits.

**What it loads.** The current timetable snapshot (the directory named by
``runtime/snapshots/current.json``, written by the worker), the station maps
(``SPRINTER_STATIONS_DIR``) and the delay model (``models/delay-model.json``), and builds the
engine with ``sprinter_engine``'s public API. Station maps or a delay model that cannot be read
are left out (heuristic geometry, unknown risk; the status shows them as missing); a snapshot
that cannot be read leaves the previous engine in service.

**Calibration.** With an outcome log attached (``use_outcomes``), every engine is built with
what the server learned from your outcomes (``calibration.py``): the fit runs over the stored
outcomes and the setting, against the new timetable's uncalibrated transfer models, and the
engine's transfer and risk models get its ``CalibrationState`` when learning is on. After a
change to the outcomes or the setting (``outcomes_changed``), the fit runs again once no further
change came for ``calibration_debounce_s``, in a background thread; when what the engine plans
with differs, a new engine is built on the same timetable, warmed up and put in service like a
reload. Searches meanwhile use the engine in service. An outcome log that cannot be read leaves
the engine without calibration until the next change.

**Reloads.** ``check`` compares the snapshot pointer, the manifest's modification time and the
delay model's modification time and size with those of the engine in service, at most every
``check_every_s`` seconds (the app calls it from a background task). On a change it builds the
new engine in a background thread, runs the warm-up search on it, and only then puts it in
service; searches meanwhile use the previous engine. Data that failed to load is not retried
until it changes again.

**Warm-up.** numba compiles the search on its first call in a process (about 4 s), and each
engine builds its timetable index on its first search. The warm-up search does both before an
engine serves requests. Until the first engine is in service, a search waits up to
``warmup_wait_s`` for it, then answers 503 (``warming-up``). Without a snapshot it answers 503
(``no-data``) at once.

**Concurrency.** Searches and re-estimates run in the threadpool, at most ``slots`` at a time.
A request that waits longer than ``slot_wait_s`` for a slot answers 503 (``busy``).

**Realtime.** Each search uses the overlay that ``OverlaySource`` picks (sprinter_api/overlay.py);
when a search with the overlay raises, it runs again on planned times and reports
``unavailable``. A search never fails because of live data.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

from starlette.concurrency import run_in_threadpool

from sprinter_contracts.delay_model import DelayModel
from sprinter_contracts.search import EngineState, ReestimateRequest, SearchRequest
from sprinter_contracts.search import MobilityProfile as ProfileContract
from sprinter_contracts.snapshot import SnapshotManifest
from sprinter_contracts.station import StationArtefact
from sprinter_data.settings import DataPaths
from sprinter_data.snapshot.arrow_io import read_snapshot
from sprinter_data.verify.load import load_delay_model, load_station_artefacts
from sprinter_engine import create_risk_model, create_transfer_models
from sprinter_engine.engine import SprinterEngine, create_engine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.serialize import profile_from_json, to_json
from sprinter_engine.snapshot import snapshot_from_tables
from sprinter_engine.transfer import TransferInputError, TransferModels, validate_profile
from sprinter_engine.types import (
    CalibrationState,
    MobilityProfile,
    Query,
    TimetableSnapshot,
    TransferContext,
)

from .calibration import (
    Learned,
    SnapshotInterpreter,
    calibration_view,
    learn,
    read_settings,
    same_state,
)
from .errors import ApiProblem
from .outcomes import OutcomeStore
from .overlay import OverlaySource, planned
from .views import build_lookup, station_options

log = logging.getLogger("sprinter.engine")
AMS = ZoneInfo("Europe/Amsterdam")
SNAPSHOT_DIR = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
STATION_MAPS_ATTRIBUTION = "Station maps: © OpenStreetMap contributors, ODbL."
WARMUP_PAIRS = (("sdm", "ut"), ("rtd", "asd"), ("ut", "asd"))
"""Warm-up query: the first of these station pairs (NS codes) the snapshot has, Running profile,
08:00 on its first service day. Without any, a trip's first stop to its last stop."""

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class HostOptions:
    """The engine host's limits (docs/deploy.md lists them)."""

    check_every_s: float = 30.0
    """How often the snapshot pointer and the delay model are compared."""
    warmup_wait_s: float = 20.0
    """How long a search waits for the first engine to be in service."""
    slots: int = 2
    """Searches and re-estimates running at the same time."""
    slot_wait_s: float = 5.0
    """How long a request waits for a free slot."""
    calibration_debounce_s: float = 2.0
    """How long after the latest change to the outcomes or the setting the fit runs again."""
    calibration_retry_s: float = 60.0
    calibration_retry_max_s: float = 1800.0
    """After a failed fit: the first retry, doubling up to the maximum, until a fit works or the
    outcomes or setting change again."""


def current_snapshot_dir(paths: DataPaths) -> Path | None:
    """The directory the snapshot pointer names, when it is a valid name with a manifest."""
    try:
        pointer = json.loads(paths.current_snapshot.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    name = pointer.get("dir") if isinstance(pointer, dict) else None
    if not isinstance(name, str) or not SNAPSHOT_DIR.match(name):
        return None
    folder = paths.snapshots / name
    return folder if (folder / "manifest.json").is_file() else None


def dumps(value: Any) -> bytes:
    """Compact JSON; non-finite numbers are an error (the engine's JSON has none)."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


@dataclass(frozen=True, slots=True)
class Sources:
    """What an engine was built from, for change detection."""

    snapshot_dir: Path
    manifest_mtime_ns: int
    delay_model: tuple[int, int] | None
    """(mtime_ns, size) of the delay model file; None when there is none."""


@dataclass(frozen=True, slots=True, eq=False)
class Loaded:
    """An engine and everything the API serves from the data it was built with."""

    sources: Sources
    manifest: SnapshotManifest
    snapshot: TimetableSnapshot
    engine: SprinterEngine
    models: TransferModels
    has_station_maps: bool
    delay_model: DelayModel | None
    station_options: bytes
    platform_by_code: dict[tuple[int, str], int] = field(repr=False)
    """(complex index, lower-case platform code) → the first such platform."""
    stations: Mapping[str, StationArtefact] = field(repr=False)
    base_models: TransferModels = field(repr=False)
    """The uncalibrated transfer models: what outcomes are interpreted against."""
    learned: Learned | None = None
    """The latest fit over the outcome log; None without an outcome log (or when it failed)."""
    calibration_generation: int = 0
    """The host's count of outcome changes this fit has seen."""

    @property
    def calibration(self) -> CalibrationState | None:
        """What the engine plans with."""
        return None if self.learned is None else self.learned.state


def sources_of(snapshot_dir: Path, delay_model: Path) -> Sources | None:
    """The ``Sources`` of a snapshot directory and delay model file (None without a manifest)."""
    try:
        manifest_mtime = (snapshot_dir / "manifest.json").stat().st_mtime_ns
    except OSError:
        return None
    try:
        st = delay_model.stat()
        delay: tuple[int, int] | None = (st.st_mtime_ns, st.st_size)
    except OSError:
        delay = None
    return Sources(snapshot_dir, manifest_mtime, delay)


def _station_maps(stations_dir: Path) -> dict[str, StationArtefact]:
    try:
        return load_station_artefacts(stations_dir)
    except (OSError, ValueError) as exc:
        log.warning("station maps not loaded (%s): heuristic geometry", type(exc).__name__)
        return {}


def _delay_model(sources: Sources, path: Path) -> DelayModel | None:
    if sources.delay_model is None:
        return None
    try:
        return load_delay_model(path)
    except (OSError, ValueError) as exc:
        log.warning("delay model not loaded (%s): risk unknown", type(exc).__name__)
        return None


Learner = Callable[[TimetableSnapshot, Mapping[tuple[int, str], int]], tuple[Learned | None, int]]
"""Fits the outcome log against a timetable's uncalibrated models: (the fit, the generation of
outcome changes it saw)."""


def _engine_for(
    snapshot: TimetableSnapshot,
    stations: Mapping[str, StationArtefact],
    delay: DelayModel | None,
    base: TransferModels,
    calibration: CalibrationState | None,
) -> tuple[TransferModels, SprinterEngine]:
    models = (
        base if calibration is None else create_transfer_models(snapshot, stations, calibration)
    )
    return models, create_engine(snapshot, models, create_risk_model(snapshot, delay, calibration))


def _calibrated(
    snapshot: TimetableSnapshot,
    stations: Mapping[str, StationArtefact],
    delay: DelayModel | None,
    base: TransferModels,
    learned: Learned | None,
) -> tuple[TransferModels, SprinterEngine, Learned | None]:
    """The engine with ``learned``'s state; without calibration when the engine refuses it
    (``learned`` is then marked refused)."""
    state = None if learned is None else learned.state
    if learned is not None and state is not None:
        try:
            models, engine = _engine_for(snapshot, stations, delay, base, state)
            return models, engine, learned
        except Exception as exc:  # e.g. TransferInputError: plan without calibration
            log.warning(
                "calibration refused by the engine (%s): planning without it", type(exc).__name__
            )
            learned = replace(learned, refused=True)
    models, engine = _engine_for(snapshot, stations, delay, base, None)
    return models, engine, learned


def build_loaded(
    sources: Sources, stations_dir: Path, delay_model: Path, learner: Learner | None = None
) -> Loaded:
    """Read the snapshot, station maps and delay model, fit the outcome log with ``learner``
    (none: no calibration) and build the engine (no warm-up)."""
    manifest, tables = read_snapshot(sources.snapshot_dir)
    snapshot = snapshot_from_tables(manifest, tables)
    stations = _station_maps(stations_dir)
    delay = _delay_model(sources, delay_model)
    base = create_transfer_models(snapshot, stations)
    by_code: dict[tuple[int, str], int] = {}
    for i, p in enumerate(snapshot.platforms):
        if p.code is not None:
            by_code.setdefault((p.complex_idx, p.code.lower()), i)
    learned, generation = (None, 0) if learner is None else learner(snapshot, by_code)
    models, engine, learned = _calibrated(snapshot, stations, delay, base, learned)
    return Loaded(
        sources=sources,
        manifest=manifest,
        snapshot=snapshot,
        engine=engine,
        models=models,
        has_station_maps=bool(stations),
        delay_model=delay,
        station_options=dumps(station_options(snapshot)),
        platform_by_code=by_code,
        stations=stations,
        base_models=base,
        learned=learned,
        calibration_generation=generation,
    )


def with_learned(loaded: Loaded, learned: Learned | None, generation: int) -> Loaded:
    """``loaded`` with a new fit; a new engine only when what it plans with changed."""
    if same_state(loaded.calibration, None if learned is None else learned.state):
        return replace(loaded, learned=learned, calibration_generation=generation)
    models, engine, learned = _calibrated(
        loaded.snapshot, loaded.stations, loaded.delay_model, loaded.base_models, learned
    )
    return replace(
        loaded, engine=engine, models=models, learned=learned, calibration_generation=generation
    )


def warmup_query(snapshot: TimetableSnapshot) -> Query | None:
    profile = DEFAULT_PROFILES["running"]
    by_code = {c.iff_code.lower(): c.id for c in snapshot.complexes if c.iff_code}
    if snapshot.service_dates:
        day = snapshot.service_dates[0]
        for a, b in WARMUP_PAIRS:
            if a in by_code and b in by_code:
                at = datetime(int(day[:4]), int(day[4:6]), int(day[6:8]), 8, tzinfo=AMS)
                return Query(by_code[a], by_code[b], int(at.timestamp()), 3600, profile, 3)
    events = snapshot.events
    for trip in snapshot.trips:
        if trip.event_count < 2:
            continue
        first, last = trip.first_event, trip.first_event + trip.event_count - 1
        origin = snapshot.platforms[int(events.platform_idx[first])].complex_idx
        target = snapshot.platforms[int(events.platform_idx[last])].complex_idx
        if origin != target:
            depart = max(0, int(events.departure[first]) - 60)
            return Query(
                snapshot.complexes[origin].id, snapshot.complexes[target].id, depart, 3600,
                profile, 3,
            )  # fmt: skip
    return None


def default_warmup(loaded: Loaded) -> None:
    query = warmup_query(loaded.snapshot)
    if query is not None:
        loaded.engine.search(query)


def engine_profile(profile: ProfileContract) -> MobilityProfile:
    """The engine's profile for a request's profile, checked by the engine (422 when refused)."""
    value = profile_from_json(profile.model_dump(mode="json", by_alias=True))
    try:
        validate_profile(value)
    except TransferInputError as exc:
        raise ApiProblem(422, "invalid-profile", str(exc)) from None
    return value


class EngineHost:
    def __init__(
        self,
        paths: DataPaths,
        options: HostOptions | None = None,
        *,
        clock: Callable[[], float] = time.time,
        warmup: Callable[[Loaded], None] = default_warmup,
    ) -> None:
        self._paths = paths
        self.options = options or HostOptions()
        self._clock = clock
        self._warmup = warmup
        self.overlay = OverlaySource(paths.overlay)
        self._lock = threading.Lock()
        self._current: Loaded | None = None
        self._warming: Loaded | None = None
        self._state: EngineState = "no-data"
        self._loading = False
        self._last_check = -float("inf")
        self._failed: Sources | None = None
        self._thread: threading.Thread | None = None
        self._slots: asyncio.Semaphore | None = None
        self._slots_loop: asyncio.AbstractEventLoop | None = None
        self._outcomes: OutcomeStore | None = None
        self._cal_generation = 0
        self._cal_timer: threading.Timer | None = None
        self._cal_failed: int | None = None
        """The generation whose fit failed; it waits for ``_cal_retry``."""
        self._cal_redo = False
        """A fit is due although no change came (the last one could not read the log)."""
        self._cal_unavailable = False
        """The latest fit could not read the outcome log."""
        self._cal_retry: threading.Timer | None = None
        self._cal_retry_s = 0.0

    # -- loading ------------------------------------------------------------------------------

    def _sources(self) -> Sources | None:
        folder = current_snapshot_dir(self._paths)
        return None if folder is None else sources_of(folder, self._paths.delay_model)

    def check(self, *, force: bool = False) -> bool:
        """Start loading a new engine when the data changed. True when a load started."""
        now = time.monotonic()
        with self._lock:
            if self._loading or (not force and now - self._last_check < self.options.check_every_s):
                return False
            self._last_check = now
        sources = self._sources()
        with self._lock:
            if self._loading:
                return False
            if sources is None:
                if self._current is None and self._warming is None:
                    self._state = "no-data"
                return False
            if (self._current is not None and self._current.sources == sources) or (
                sources == self._failed
            ):
                return False
            self._loading = True
            if self._current is None:
                self._state = "loading"
            thread = threading.Thread(
                target=self._load, args=(sources,), name="sprinter-engine-load", daemon=True
            )
            self._thread = thread
            thread.start()  # under the lock: ``wait_idle`` never sees an unstarted thread
        return True

    def wait_idle(self, timeout: float | None = None) -> None:
        """Wait for a running load and for a calibration that is due (tests and tools)."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            with self._lock:
                timer, thread = self._cal_timer, self._thread
                busy = self._loading or timer is not None
            remaining = None if deadline is None else deadline - time.monotonic()
            if not busy or (remaining is not None and remaining <= 0):
                return
            if timer is not None:
                timer.join(remaining)
            elif thread is not None:
                thread.join(remaining)

    def _build(self, sources: Sources) -> Loaded:
        return build_loaded(sources, self._paths.stations, self._paths.delay_model, self._learn)

    # -- calibration --------------------------------------------------------------------------

    def use_outcomes(self, store: OutcomeStore) -> None:
        """Learn from this outcome log (``create_app`` attaches its store); learn again when it
        recovers from a failure."""
        self._outcomes = store
        store.on_recover = self.outcomes_changed

    def _learn(
        self, snapshot: TimetableSnapshot, by_code: Mapping[tuple[int, str], int]
    ) -> tuple[Learned | None, int]:
        with self._lock:
            generation = self._cal_generation
        store = self._outcomes
        if store is None:
            return None, generation
        try:
            records = store.records(background=True)
            settings = read_settings(store, background=True)
            learned = learn(
                records, settings, int(self._clock()), SnapshotInterpreter(snapshot, by_code)
            )
        except Exception as exc:  # never let the outcome log stop the engine
            log.warning("calibration not updated (%s): planning without it", type(exc).__name__)
            with self._lock:
                self._cal_unavailable = True
            return None, generation
        with self._lock:
            self._cal_unavailable = False
        log.info(
            "calibration fitted: %d of %d outcomes used, learning %s%s",
            learned.fit.used,
            learned.outcomes,
            "on" if settings.enabled else "off",
            ", refused" if learned.refused else "",
        )
        return learned, generation

    def outcomes_changed(self) -> None:
        """The outcomes or the setting changed: fit again after ``calibration_debounce_s``."""
        with self._lock:
            self._cal_generation += 1
            if self._cal_retry is not None:
                self._cal_retry.cancel()
                self._cal_retry = None
        self._schedule_calibration(self.options.calibration_debounce_s)

    def calibration_behind(self) -> bool:
        """True while a change has not been learned from yet."""
        with self._lock:
            return self._behind()

    def _behind(self) -> bool:
        """A change, or a fit that could not read the outcome log, waits for a fit; a generation
        whose fit failed waits for its retry."""
        current = self._current
        if self._outcomes is None or current is None or self._cal_generation == self._cal_failed:
            return False
        return current.calibration_generation != self._cal_generation or self._cal_redo

    def _retry_later(self, generation: int) -> float:
        """Mark ``generation``'s fit as failed and schedule its retry with back-off; returns the
        delay. The caller holds no lock."""
        with self._lock:
            self._cal_failed = generation
            self._cal_redo = True
            self._cal_retry_s = min(
                self.options.calibration_retry_max_s,
                max(self.options.calibration_retry_s, 2 * self._cal_retry_s),
            )
            delay_s = self._cal_retry_s
        self._schedule_retry(delay_s, generation)
        return delay_s

    def _schedule_calibration(self, delay_s: float) -> None:
        timer = threading.Timer(delay_s, self._recalibrate)
        timer.name = "sprinter-calibration-timer"
        timer.daemon = True
        with self._lock:
            if self._cal_timer is not None:
                self._cal_timer.cancel()
            self._cal_timer = timer
            timer.start()

    def _recalibrate(self) -> None:
        with self._lock:
            if self._cal_timer is threading.current_thread():
                self._cal_timer = None
            current = self._current
            # A load in progress checks again when it ends (``_finish_load``).
            if self._loading or current is None or not self._behind():
                return
            self._loading = True
            thread = threading.Thread(
                target=self._load_calibration,
                args=(current,),
                name="sprinter-calibration",
                daemon=True,
            )
            self._thread = thread
            thread.start()

    def _load_calibration(self, current: Loaded) -> None:
        started = time.perf_counter()
        with self._lock:
            attempted = self._cal_generation
        try:
            learned, generation = self._learn(current.snapshot, current.platform_by_code)
            if self._cal_unavailable:
                # The outcome log could not be read: keep what is in service, try again later.
                delay_s = self._retry_later(attempted)
                log.warning("outcome log unavailable: calibration retried in %.0f s", delay_s)
                return
            loaded = with_learned(current, learned, generation)
            if loaded.engine is not current.engine:
                try:
                    self._warmup(loaded)
                except Exception as exc:  # the engine may still answer other queries
                    log.warning("warm-up search failed (%s)", type(exc).__name__)
            with self._lock:
                self._current = loaded
                self._cal_failed = None
                self._cal_redo = False
                self._cal_retry_s = 0.0
            if loaded.engine is not current.engine:
                log.info(
                    "engine in service with new calibration (%.0f ms)",
                    (time.perf_counter() - started) * 1000,
                )
        except Exception as exc:
            # Handled: this generation waits for a retry with back-off, never a loop.
            delay_s = self._retry_later(attempted)
            log.error(
                "calibration failed (%s); the engine in service stays, retry in %.0f s",
                type(exc).__name__,
                delay_s,
            )
        finally:
            self._finish_load()

    def _schedule_retry(self, delay_s: float, generation: int) -> None:
        def retry() -> None:
            with self._lock:
                if self._cal_retry is not threading.current_thread():
                    return
                self._cal_retry = None
                if self._cal_failed != generation:
                    return
                self._cal_failed = None
            self._recalibrate()

        timer = threading.Timer(delay_s, retry)
        timer.name = "sprinter-calibration-retry"
        timer.daemon = True
        with self._lock:
            if self._cal_retry is not None:
                self._cal_retry.cancel()
            self._cal_retry = timer
            timer.start()

    def _finish_load(self) -> None:
        with self._lock:
            self._loading = False
            again = self._behind() and self._cal_timer is None
        if again:
            self._schedule_calibration(0)

    def calibration_view(self, loaded: Loaded) -> dict[str, Any] | None:
        """A ``CalibrationView``, or None when nothing was fitted (no outcome log, or it could
        not be read)."""
        store = self._outcomes
        if loaded.learned is None or store is None:
            return None
        return calibration_view(
            loaded.learned, loaded.snapshot, read_settings(store), self.calibration_behind()
        )

    def _calibration_status(self, loaded: Loaded | None) -> dict[str, Any]:
        learned = None if loaded is None else loaded.learned
        return {
            "learning": "unavailable"
            if learned is None
            else ("on" if learned.settings.enabled else "off"),
            "inUse": learned is not None and learned.state is not None,
            "outcomesUsed": 0 if learned is None else learned.fit.used,
            "effectiveOutcomes": 0 if learned is None else learned.fit.effective,
            "updating": self.calibration_behind(),
        }

    # -- loading (continued) ------------------------------------------------------------------

    def _load(self, sources: Sources) -> None:
        started = time.perf_counter()
        try:
            loaded = self._build(sources)
            built = time.perf_counter()
            with self._lock:
                self._warming = loaded
                if self._current is None:
                    self._state = "warming-up"
            try:
                self._warmup(loaded)
            except Exception as exc:  # the engine may still answer other queries
                log.warning("warm-up search failed (%s)", type(exc).__name__)
            warmed = time.perf_counter()
            with self._lock:
                self._current = loaded
                self._warming = None
                self._state = "ready"
                self._failed = None
                unavailable = self._cal_unavailable and self._outcomes is not None
                if not unavailable:
                    self._cal_redo = False
            if unavailable:  # planning without calibration until the outcome log can be read
                self._retry_later(loaded.calibration_generation)
            log.info(
                "engine in service: snapshot %s (load %.0f ms, warm-up %.0f ms)",
                loaded.manifest.snapshot_id,
                (built - started) * 1000,
                (warmed - built) * 1000,
            )
        except Exception:
            log.exception("engine not loaded; the previous one stays in service")
            with self._lock:
                self._failed = sources
                self._warming = None
                if self._current is None:
                    self._state = "failed"
        finally:
            self._finish_load()

    # -- serving ------------------------------------------------------------------------------

    @property
    def state(self) -> EngineState:
        return self._state

    def loaded(self) -> Loaded | None:
        """The engine in service, else one warming up (enough for names and status)."""
        return self._current or self._warming

    def unavailable(self) -> ApiProblem:
        """The 503 for a request that needs an engine while none is in service."""
        if self._state == "no-data":
            return ApiProblem(
                503, "no-data", "no timetable yet: the worker has not built a snapshot",
                retry_after_s=60,
            )  # fmt: skip
        if self._state == "failed":
            return ApiProblem(503, "failed", "the timetable could not be loaded", retry_after_s=60)
        return ApiProblem(
            503, "warming-up", "the routing engine is starting; try again shortly",
            retry_after_s=5,
        )  # fmt: skip

    async def ready(self) -> Loaded:
        """The engine in service; waits (bounded) while the first one loads and warms up."""
        deadline = time.monotonic() + self.options.warmup_wait_s
        while True:
            current = self._current
            if current is not None:
                return current
            if self._state in ("no-data", "failed") or time.monotonic() >= deadline:
                raise self.unavailable()
            await asyncio.sleep(0.05)

    async def run(self, fn: Callable[..., T], *args: Any) -> T:
        """Run ``fn`` in the threadpool once one of the ``slots`` is free (503 ``busy`` after
        ``slot_wait_s``)."""
        loop = asyncio.get_running_loop()
        if self._slots is None or self._slots_loop is not loop:
            self._slots = asyncio.Semaphore(self.options.slots)
            self._slots_loop = loop
        slots = self._slots
        try:
            async with asyncio.timeout(self.options.slot_wait_s):
                await slots.acquire()
        except TimeoutError:
            raise ApiProblem(
                503, "busy", "the server is busy; try again shortly", retry_after_s=2
            ) from None
        try:
            return await run_in_threadpool(fn, *args)
        finally:
            slots.release()

    def search(self, loaded: Loaded, request: SearchRequest) -> bytes:
        """A ``SearchView`` as JSON; its ``snapshotId`` is the snapshot of ``loaded``, the
        engine that computed it."""
        engine = loaded.engine
        for station in (request.from_, request.to):
            if station not in engine.complex_index:
                raise ApiProblem(
                    422, "unknown-station", "the current timetable has no station with this id"
                )
        query = Query(
            from_=request.from_,
            to=request.to,
            depart_after=request.depart_after,
            window_s=request.window_s,
            profile=engine_profile(request.profile),
            max_transfers=request.max_transfers,
        )
        pick = self.overlay.pick(loaded.manifest.snapshot_id, int(self._clock()))
        realtime = pick.status
        if pick.overlay is None:
            result = engine.search(query)
        else:
            try:
                result = engine.search(query, pick.overlay)
            except Exception as exc:
                log.warning(
                    "search with realtime data failed (%s): planned times", type(exc).__name__
                )
                result = engine.search(query)
                realtime = planned("unavailable").status
        return dumps(
            {
                "snapshotId": loaded.manifest.snapshot_id,
                "query": to_json(query),
                "result": to_json(result),
                "lookup": build_lookup(loaded.snapshot, result),
                "realtime": realtime,
                "calibration": {
                    "used": loaded.calibration is not None,
                    "outcomes": 0
                    if loaded.learned is None or loaded.calibration is None
                    else loaded.learned.fit.used,
                },
            }
        )

    def reestimate(self, loaded: Loaded, request: ReestimateRequest) -> bytes:
        """The personal ``TransferEstimate`` to the platform now assigned, or null when the
        complex has no platform with that code or no legal path leads there."""
        snapshot = loaded.snapshot
        if request.snapshot_id != loaded.manifest.snapshot_id:
            raise ApiProblem(409, "snapshot-changed", "the timetable has changed; search again")
        n_trips = len(snapshot.trips)
        if (
            request.complex_idx >= len(snapshot.complexes)
            or request.from_platform_idx >= len(snapshot.platforms)
            or snapshot.platforms[request.from_platform_idx].complex_idx != request.complex_idx
            or request.inbound_trip_idx >= n_trips
            or request.onward_trip_idx >= n_trips
        ):
            raise ApiProblem(
                422, "invalid-request", "the indices do not belong to the current timetable"
            )
        profile = engine_profile(request.profile)
        to_idx = loaded.platform_by_code.get(
            (request.complex_idx, request.to_platform_code.lower())
        )
        if to_idx is None:
            return b"null"
        estimate = loaded.models.aggressive.estimate(
            TransferContext(
                complex_idx=request.complex_idx,
                from_platform_idx=request.from_platform_idx,
                to_platform_idx=to_idx,
                profile=profile,
                at=request.at,
                inbound_trip_idx=request.inbound_trip_idx,
                onward_trip_idx=request.onward_trip_idx,
            )
        )
        return dumps(None if estimate is None else to_json(estimate))

    def status(self) -> dict[str, Any]:
        """A ``StatusView`` (camelCase JSON)."""
        now = int(self._clock())
        loaded = self.loaded()
        state = self._state
        latest = self.overlay.latest()

        def dataset(source: str, built_at: int | None) -> dict[str, Any]:
            return {
                "source": source,
                "builtAt": built_at,
                "ageS": None if built_at is None else max(0, now - built_at),
            }

        common = {
            "engineState": state,
            "engineReady": self._current is not None,
            "serverTime": now,
            "overlayAsOf": None if latest is None else latest.as_of,
            "calibration": self._calibration_status(loaded),
        }
        if loaded is None:
            return {
                "snapshotId": "",
                "timetable": {
                    **dataset("missing", None),
                    "validFrom": None,
                    "validTo": None,
                    "serviceDates": [],
                },
                "stations": dataset("missing", None),
                "delays": dataset("missing", None),
                "doorCloseLeadS": {},
                "attribution": [],
                "realtime": planned("unavailable").status,
                **common,
            }
        m = loaded.manifest
        delay = loaded.delay_model
        return {
            "snapshotId": m.snapshot_id,
            "timetable": {
                **dataset("network", m.created_at),
                "validFrom": m.valid_from,
                "validTo": m.valid_to,
                "serviceDates": list(m.service_dates),
            },
            "stations": dataset("network" if loaded.has_station_maps else "missing", None),
            "delays": dataset(
                "missing" if delay is None else "network",
                None if delay is None else delay.built_at,
            ),
            "doorCloseLeadS": {
                str(mode.mode): mode.door_close_lead_s for mode in m.modes.modes if mode.enabled
            },
            "attribution": [
                *m.attribution,
                *([] if delay is None else [delay.source]),
                *([STATION_MAPS_ATTRIBUTION] if loaded.has_station_maps else []),
            ],
            "realtime": self.overlay.pick(m.snapshot_id, now).status,
            **common,
        }
