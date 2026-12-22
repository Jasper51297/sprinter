"""One routing engine for the API process: loading, reloading, warm-up, overlay, limits.

**What it loads.** The current timetable snapshot (the directory named by
``runtime/snapshots/current.json``, written by the worker), the station maps
(``SPRINTER_STATIONS_DIR``), the rail delay model (``models/delay-model.json``) and the metro,
tram and bus delay model (``models/line-delay-model.arrow``, fitted by the worker from its
realtime archive), and builds the engine with ``sprinter_engine``'s public API. Station maps or
a delay model that cannot be read are left out (heuristic geometry, unknown risk; the status
shows the station maps and the rail model as missing; a missing or refused line model is only
logged, with the reason); a snapshot that cannot be read leaves the previous engine in
service. The line model is read as columns (``read_line_model``) and indexed once per engine
in service; every risk model on that engine shares the index.

**Calibration per account** (decision D19). The engine in service is uncalibrated. With an
outcome log attached (``use_outcomes``), each account plans with what the server learned from
its own outcomes (``calibration.py``): a ``Planner`` is the engine in service plus the account's
fit over it. Fits run only in one background worker thread, one at a time for all accounts,
over the account's stored outcomes and setting against the timetable's uncalibrated transfer
models; a request never fits. The host keeps a small ``FitSummary`` per account (up to
``MAX_SUMMARIES``, the least recently active dropped first). Every fit is also stored in the
database (``OutcomeStore.put_fit``): the summary with its ``CalibrationState``, the account's
calibration view as JSON (``calibration.view_json``) and the ``log_version`` it read. The view
is served from that store (the last ``MAX_VIEWS`` in memory too), with the setting stored now
and whether a fit is pending added, so a view never asks for a fit.

When the host holds no summary of an account on the engine in service (after a restart, or
when it was dropped), the stored fit is read. When it was fitted on this snapshot and on the
log as it is now (its ``log_version``), it is current: the account plans with it and nothing is
fitted again. Otherwise it is planned with at once as a *provisional* summary while the worker
fits the account again. A new timetable turns every summary the host holds into a provisional
one on the new engine and queues those accounts' fits, the most recently active first. An
account with neither a summary nor a stored fit (its first fit) has its fit queued as urgent
(due ``URGENT_LEAD_S`` ago: ahead of the fits queued since, behind those that waited longer,
so queued fits age and none is passed over for ever); one request per account waits for it on
the event loop, never in a threadpool thread, up to ``fit_wait_s``, and every other request
goes on without it meanwhile (a search without calibration, the calibration view with 503
``calibration-pending``). A stored state that the checks or the engine refuse plans without
calibration and is fitted again. Every fit, asked for or not, starts no sooner than
``calibration_min_interval_s`` after the account's previous one.

An account whose summary has no ``CalibrationState`` (no outcomes, learning off, or refused)
plans with the engine in service itself. Otherwise the account gets an engine built with that
state, searching the engine in service's timetables (``SharedTimetables``); only searches keep
these engines, at most ``calibrated_engines`` of them (least recently used dropped, then built
again on the account's next search, about 25 ms).

After a change to an account's outcomes or setting (``outcomes_changed``), its fit runs again
once no further change came for ``calibration_debounce_s``, and no sooner than
``calibration_min_interval_s`` after its previous fit began; when what the account plans with
differs, its new engine is built and warmed up before it replaces a kept one. The account's
searches meanwhile use what it had. A fit that fails waits ``calibration_retry_s`` (doubling up
to ``calibration_retry_max_s``) before it runs again, never in a loop; a further change cancels
the wait. A fit that cannot read the outcome log fails the same way: the account keeps what it
plans with, and when the store opens again (``OutcomeStore.on_recover``) the fits waiting for a
retry run at once. ``forget`` drops everything kept for a deleted account, and a fit or search
that ends after the deletion keeps nothing.

**Reloads.** ``check`` compares the snapshot pointer, the manifest's modification time and both
delay models' modification times and sizes with those of the engine in service, at most every
``check_every_s`` seconds (the app calls it from a background task). On a change it builds the
new engine in a background thread, runs the warm-up search on it, and only then puts it in
service; searches meanwhile use the previous engine. Data that failed to load is not retried
until it changes again.

**Warm-up.** numba compiles the search on its first call in a process (about 4 s), and the
first search on a snapshot builds its planned timetable. The warm-up search does both before an
engine serves requests. Until the first engine is in service, a search waits up to
``warmup_wait_s`` for it, then answers 503 (``warming-up``). Without a snapshot it answers 503
(``no-data``) at once.

**Concurrency.** Searches, re-estimates and coach advice run in the threadpool, at most
``slots`` at a time for the server and one at a time per account: an account's request first
waits for the account's turn, then for a slot, so one account never holds more than one slot
and the waiting requests of one account hold none. A request that has neither after
``slot_wait_s`` answers 503 (``busy``). The slots and turns belong to the event loop that
awaits ``run`` (only route handlers do), so only that loop's thread touches them.

**Realtime.** ``check_overlay`` (every ``overlay_check_every_s``, from the app's background
task, and once a new engine is in service) reads a changed overlay file in a background thread
and builds its realtime timetable on the engine in service's ``SharedTimetables``; only then is
the overlay *published* there, and searches use it. A search never reads the file or builds a
realtime timetable: until the first overlay is published on an engine, searches use planned
times. Each search uses the overlay that ``OverlaySource.pick`` (sprinter_api/overlay.py) judges
usable; when a search with the overlay raises, it runs again on planned times and reports
``unavailable``. A search never fails because of live data. Only the published overlay's realtime
timetable is held; a search holds the one it picked until it ends. When a new snapshot or delay
model starts loading, the engine in service drops its realtime timetable first, so it is not held
next to the new engine; until the new engine is in service, searches use planned times, and a
refresh meanwhile builds nothing and counts as no failure.
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import json
import logging
import re
import threading
import time
import weakref
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

from starlette.concurrency import run_in_threadpool

from sprinter_contracts.aliases import load_station_aliases
from sprinter_contracts.coach import CoachRequest
from sprinter_contracts.delay_model import DelayModel
from sprinter_contracts.search import EngineState, ReestimateRequest, SearchRequest
from sprinter_contracts.search import MobilityProfile as ProfileContract
from sprinter_contracts.snapshot import SnapshotManifest
from sprinter_contracts.station import StationArtefact
from sprinter_data.delays.line_file import read_line_model
from sprinter_data.ns.virtual_train import VirtualTrain
from sprinter_data.settings import DataPaths
from sprinter_data.snapshot.arrow_io import read_snapshot, release_arrow_memory
from sprinter_data.verify.load import load_delay_model, load_station_artefacts
from sprinter_engine import create_risk_model, create_transfer_models
from sprinter_engine.engine import SprinterEngine, Timetables, create_engine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.realtime.overlay import Overlay, OverlayColumns
from sprinter_engine.risk import MIN_SAMPLES, LineDelayIndex
from sprinter_engine.search.timetable import Timetable, build_timetable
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

from . import coach
from .calibration import (
    VIEW_UNAVAILABLE,
    Learned,
    SnapshotInterpreter,
    fit_records,
    learn,
    read_settings,
    same_state,
    state_from_json,
    state_json,
    view_json,
)
from .errors import ApiProblem
from .outcomes import OutcomeStore, StoredFit
from .overlay import OverlayPick, OverlaySource, planned
from .views import build_lookup, station_options, timetable_modes

log = logging.getLogger("sprinter.engine")
AMS = ZoneInfo("Europe/Amsterdam")
SNAPSHOT_DIR = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
STATION_MAPS_ATTRIBUTION = "Station maps: © OpenStreetMap contributors, ODbL."
WARMUP_PAIRS = (("sdm", "ut"), ("rtd", "asd"), ("ut", "asd"))
"""Warm-up query: the first of these station pairs (NS codes) the snapshot has, Running profile,
08:00 on its first service day. Without any, a trip's first stop to its last stop."""

T = TypeVar("T")


class _Turn:
    """One account's turn in ``EngineHost.run``: held while one of its requests waits for or
    holds a slot; ``users`` counts its requests in ``run``, and the turn is dropped at 0."""

    __slots__ = ("lock", "users")

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.users = 0


@dataclass(frozen=True, slots=True)
class HostOptions:
    """The engine host's limits (docs/deploy.md lists them)."""

    check_every_s: float = 30.0
    """How often the snapshot pointer and the delay model are compared."""
    warmup_wait_s: float = 20.0
    """How long a search waits for the first engine to be in service."""
    slots: int = 2
    """Searches, re-estimates and coach advice running at the same time (one per account)."""
    slot_wait_s: float = 5.0
    """How long a request waits for its account's turn and a free slot together."""
    calibration_debounce_s: float = 2.0
    """How long after the latest change to the outcomes or the setting the fit runs again."""
    calibration_retry_s: float = 60.0
    calibration_retry_max_s: float = 1800.0
    """After a failed fit: the first retry, doubling up to the maximum, until a fit works or the
    outcomes or setting change again."""
    calibrated_engines: int = 4
    """Calibrated engines kept for the accounts that searched most recently (at least 1). They
    share the timetables of the engine in service."""
    calibration_min_interval_s: float = 10.0
    """An account's fit runs no sooner than this after its previous fit began."""
    overlay_check_every_s: float = 5.0
    """How often the app asks ``check_overlay`` for a new overlay file."""
    fit_wait_s: float = 2.0
    """How long a search, re-estimate or calibration view waits (on the event loop) for the fit
    of an account the host knows nothing about yet; it then goes on without it (the fit stays
    queued)."""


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
    line_delay_model: tuple[int, int] | None = None
    """(mtime_ns, size) of the line delay model file; None when there is none."""


class TimetableUnavailable(Exception):
    """No timetable with this overlay: it could not be built before (it is not tried again), or
    it is not built and searches never build one."""


class RealtimeDropped(TimetableUnavailable):
    """Realtime timetables are dropped (a new engine is loading): nothing is built."""


class SharedTimetables:
    """The timetables of one snapshot, shared by the engine in service and every calibrated
    engine built on it (``sprinter_engine.engine.TimetableSource``).

    A built timetable is returned without a lock. Builds are serialised, the planned one and the
    overlay ones under separate locks, so a planned search never waits behind an overlay build;
    each is built once however many searches ask for it at the same moment.

    Realtime timetables (``OverlayColumns``) are built only by ``build`` (the host's background
    refresh), never for a search. Each shares the planned one's unchanged arrays. Only the
    published one (``publish``) is held here; ``current`` gives it with its overlay, and a search
    that keeps that pair keeps its timetable alive until it ends. Any other realtime timetable is
    found (``timetable``) only while something else still holds it (the build that has not
    published it yet, a search that picked it); one that nothing holds is gone, and asking for it
    raises ``TimetableUnavailable``. When the timetable with an overlay cannot be built, that
    overlay is remembered and later builds of it raise ``TimetableUnavailable`` at once (the
    search then runs on planned times). ``drop_realtime`` unpublishes and refuses new builds
    (``RealtimeDropped``) until ``resume_realtime`` (the engine is being replaced)."""

    __slots__ = (
        "_current", "_dropped", "_failed", "_planned_lock", "_realtime", "_realtime_lock",
        "inner",
    )  # fmt: skip

    def __init__(self, inner: Timetables) -> None:
        self.inner = inner
        self._planned_lock = threading.Lock()
        self._realtime_lock = threading.Lock()
        self._realtime: weakref.WeakValueDictionary[OverlayColumns, Timetable] = (
            weakref.WeakValueDictionary()
        )
        self._failed: Overlay | None = None
        self._dropped = False
        self._current: tuple[OverlayColumns, Timetable] | None = None

    @classmethod
    def of(cls, snapshot: TimetableSnapshot) -> SharedTimetables:
        return cls(Timetables(snapshot))

    @property
    def published(self) -> OverlayColumns | None:
        """The overlay searches on this snapshot use: its realtime timetable is built."""
        current = self._current
        return None if current is None else current[0]

    def current(self) -> tuple[OverlayColumns, Timetable] | None:
        """The published overlay and its realtime timetable (one read, so they belong
        together)."""
        return self._current

    def timetable(self, overlay: Overlay | None = None) -> Timetable:
        if overlay is None:
            built = self.inner.cached(None)
            if built is not None:
                return built
            with self._planned_lock:
                return self.inner.timetable(None)
        if isinstance(overlay, OverlayColumns):
            built = self._realtime.get(overlay)
            if built is None:
                raise TimetableUnavailable
            return built
        built = self.inner.cached(overlay)
        if built is not None:
            return built
        return self.build(overlay)

    def build(self, overlay: Overlay) -> Timetable:
        """The timetable with ``overlay``, built now unless it is built already. The caller
        holds a realtime timetable until ``publish`` (nothing here keeps it before)."""
        planned = self.timetable(None)
        with self._realtime_lock:
            if self._dropped:
                raise RealtimeDropped
            if self._failed is overlay:
                raise TimetableUnavailable
            if not isinstance(overlay, OverlayColumns):
                try:
                    return self.inner.timetable(overlay)
                except Exception:
                    self._failed = overlay
                    raise
            built = self._realtime.get(overlay)
            if built is not None:
                return built
            try:
                built = build_timetable(self.inner.snapshot, None, overlay, planned=planned)
            except Exception:
                self._failed = overlay
                raise
            self._realtime[overlay] = built
            return built

    def publish(self, overlay: OverlayColumns) -> None:
        """Searches on this snapshot use ``overlay`` from now on, when its timetable is built
        (and realtime timetables are not dropped). The previously published timetable is let
        go: it lives on only while searches that picked it run."""
        with self._realtime_lock:
            built = self._realtime.get(overlay)
            if not self._dropped and built is not None:
                self._current = (overlay, built)

    def drop_realtime(self) -> None:
        """Let go of the published realtime timetable (searches holding it keep it until they
        end) and refuse to build another until ``resume_realtime``."""
        with self._realtime_lock:
            self._dropped = True
            self._current = None

    def resume_realtime(self) -> None:
        with self._realtime_lock:
            self._dropped = False


@dataclass(frozen=True, slots=True, eq=False)
class Loaded:
    """The uncalibrated engine and everything the API serves from the data it was built with."""

    sources: Sources
    manifest: SnapshotManifest
    snapshot: TimetableSnapshot
    engine: SprinterEngine
    models: TransferModels
    """The uncalibrated transfer models: what outcomes are interpreted against."""
    has_station_maps: bool
    delay_model: DelayModel | None
    station_options: bytes
    station_options_gzip: bytes
    """``station_options`` gzipped once (level 9) when the timetable is loaded."""
    platform_by_code: dict[tuple[int, str, str], int] = field(repr=False)
    """(complex index, mode, lower-case platform code) → the first such platform. Metro and
    tram stops of one complex may share a code (RandstadRail stations), so the mode is part of
    the key; NS live data names rail platforms only."""
    stations: Mapping[str, StationArtefact] = field(repr=False)
    timetables: SharedTimetables | None = field(default=None, repr=False)
    """The timetables every engine on this snapshot searches."""
    modes: tuple[str, ...] = ()
    """The modes of the snapshot's trips, sorted (``TimetableStatus.modes``): what a search may
    choose from (decision D34)."""
    line_delays: LineDelayIndex | None = field(default=None, repr=False)
    """The metro, tram and bus delay model, shared by every engine on this snapshot."""


@dataclass(frozen=True, slots=True, eq=False)
class FitSummary:
    """What an account plans with on one engine in service: the small part of a fit, kept for
    every account (the full fit, with its observations and history, is not kept)."""

    loaded: Loaded
    generation: int
    """The account's count of changes this fit saw."""
    state: CalibrationState | None
    """What the engine plans with: None when learning is off, nothing was learned, the state was
    refused, or the log could not be read."""
    enabled: bool
    refused: bool
    outcomes: int
    used: int
    effective: float
    unavailable: bool = False
    """The outcome log could not be read (or fitted); a retry is scheduled."""
    provisional: bool = False
    """From an earlier fit (the stored one, or one on the previous timetable): planned with
    until the fit on this engine is done."""

    @classmethod
    def of(cls, loaded: Loaded, learned: Learned, generation: int) -> FitSummary:
        return cls(
            loaded=loaded,
            generation=generation,
            state=learned.state,
            enabled=learned.settings.enabled,
            refused=learned.refused,
            outcomes=learned.outcomes,
            used=learned.fit.used,
            effective=learned.fit.effective,
        )

    @classmethod
    def unreadable(cls, loaded: Loaded, generation: int) -> FitSummary:
        return cls(loaded, generation, None, True, False, 0, 0, 0.0, unavailable=True)

    def payload(self) -> str:
        """The summary as stored (``OutcomeStore.put_fit``)."""
        return json.dumps(
            {
                "state": None if self.state is None else state_json(self.state),
                "enabled": self.enabled,
                "refused": self.refused,
                "outcomes": self.outcomes,
                "used": self.used,
                "effective": self.effective,
            },
            separators=(",", ":"),
            allow_nan=False,
        )

    @classmethod
    def stored(
        cls, loaded: Loaded, generation: int, payload: str, *, provisional: bool = True
    ) -> FitSummary | None:
        """A summary on ``loaded`` from a stored one; None when it cannot be read (a stored
        state that is not acceptable plans without calibration)."""
        try:
            value = json.loads(payload)
            raw_state = value["state"]
            state = None if raw_state is None else state_from_json(raw_state)
            summary = cls(
                loaded=loaded,
                generation=generation,
                state=state,
                enabled=bool(value["enabled"]),
                refused=bool(value["refused"]) or (raw_state is not None and state is None),
                outcomes=int(value["outcomes"]),
                used=int(value["used"]),
                effective=float(value["effective"]),
                # A stored state that is no longer accepted is fitted again.
                provisional=provisional or (raw_state is not None and state is None),
            )
        except (KeyError, TypeError, ValueError):
            return None
        return summary


@dataclass(frozen=True, slots=True, eq=False)
class Planner:
    """What one account plans with: the engine in service, or one built with its calibration."""

    loaded: Loaded
    engine: SprinterEngine
    models: TransferModels
    summary: FitSummary | None
    """The account's fit; None while it has none on this engine (or without an outcome log)."""

    @property
    def calibration(self) -> CalibrationState | None:
        """What the engine plans with."""
        return None if self.summary is None else self.summary.state


def chosen_modes(loaded: Loaded, modes: Sequence[str] | None) -> tuple[str, ...] | None:
    """The modes a request chose, sorted (None: every mode). Decision D34: they must be modes of
    the timetable in service (the contract checks that there is at least one, each once);
    422 otherwise."""
    if modes is None:
        return None
    chosen = tuple(sorted(str(m) for m in modes))
    if not set(chosen) <= set(loaded.modes):
        raise ApiProblem(
            422,
            "invalid-request",
            "the timetable has no trips of a mode chosen",
            fields=["body.modes"],
        )
    return chosen


def base_planner(loaded: Loaded, summary: FitSummary | None = None) -> Planner:
    """The engine in service, without calibration."""
    return Planner(loaded, loaded.engine, loaded.models, summary)


def _stamp(path: Path | None) -> tuple[int, int] | None:
    if path is None:
        return None
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def sources_of(
    snapshot_dir: Path, delay_model: Path, line_delay_model: Path | None = None
) -> Sources | None:
    """The ``Sources`` of a snapshot directory and the delay model files (None without a
    manifest)."""
    try:
        manifest_mtime = (snapshot_dir / "manifest.json").stat().st_mtime_ns
    except OSError:
        return None
    return Sources(snapshot_dir, manifest_mtime, _stamp(delay_model), _stamp(line_delay_model))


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


def _line_delays(sources: Sources, path: Path | None) -> LineDelayIndex | None:
    """The line delay model, or None when there is none or it cannot be read or indexed: any
    failure means no line model, never a failed load. The log names the kind of failure (the
    exception's type), never anything from the file."""
    if sources.line_delay_model is None or path is None:
        log.info("no line delay model: metro, tram and bus risk unknown")
        return None
    try:
        header, columns = read_line_model(path)
        index = LineDelayIndex(columns, min_samples=MIN_SAMPLES)
    except Exception as exc:  # a refused or unreadable file, or one the index cannot hold
        log.warning(
            "line delay model not loaded (%s): metro, tram and bus risk unknown",
            type(exc).__name__,
        )
        return None
    log.info(
        "line delay model loaded: %d entries from %d service days", header.entries, header.days
    )
    return index


def _engine_for(
    snapshot: TimetableSnapshot,
    stations: Mapping[str, StationArtefact],
    delay: DelayModel | None,
    base: TransferModels,
    calibration: CalibrationState | None,
    timetables: SharedTimetables | None = None,
    line_delays: LineDelayIndex | None = None,
) -> tuple[TransferModels, SprinterEngine]:
    models = (
        base
        if calibration is None
        else create_transfer_models(snapshot, stations, calibration, share=base)
    )
    risk = create_risk_model(snapshot, delay, calibration, line_delays)
    return models, create_engine(snapshot, models, risk, timetables)


def _station_aliases(path: Path | None) -> dict[str, list[str]]:
    if path is None:
        return {}
    try:
        return load_station_aliases(path).aliases
    except Exception as exc:  # any failure (also RecursionError): no aliases, never no engine
        log.warning("station aliases not loaded (%s): none offered", type(exc).__name__)
        return {}


def build_loaded(
    sources: Sources,
    stations_dir: Path,
    delay_model: Path,
    aliases: Path | None = None,
    line_delay_model: Path | None = None,
) -> Loaded:
    """Read the line delay model, the snapshot, station maps, delay model and station aliases
    (``aliases``, see ``sprinter_contracts.aliases``; none when not given or unreadable) and
    build the uncalibrated engine (no warm-up). The line model is read first, so its read
    buffers are gone before the snapshot loads."""
    line_delays = _line_delays(sources, line_delay_model)
    manifest, tables = read_snapshot(sources.snapshot_dir)
    snapshot = snapshot_from_tables(manifest, tables)
    del tables  # the snapshot holds copies: Arrow's memory goes back to the system
    release_arrow_memory()
    stations = _station_maps(stations_dir)
    delay = _delay_model(sources, delay_model)
    timetables = SharedTimetables.of(snapshot)
    models, engine = _engine_for(
        snapshot,
        stations,
        delay,
        create_transfer_models(snapshot, stations),
        None,
        timetables,
        line_delays,
    )
    options = dumps(station_options(snapshot, _station_aliases(aliases)))
    by_code: dict[tuple[int, str, str], int] = {}
    for i, p in enumerate(snapshot.platforms):
        if p.code is not None:
            by_code.setdefault((p.complex_idx, str(p.mode), p.code.lower()), i)
    return Loaded(
        sources=sources,
        manifest=manifest,
        snapshot=snapshot,
        engine=engine,
        models=models,
        has_station_maps=bool(stations),
        delay_model=delay,
        station_options=options,
        station_options_gzip=gzip.compress(options, compresslevel=9, mtime=0),
        platform_by_code=by_code,
        stations=stations,
        timetables=timetables,
        modes=tuple(timetable_modes(snapshot)),
        line_delays=line_delays,
    )


def planner_with(loaded: Loaded, summary: FitSummary | None, previous: Planner | None) -> Planner:
    """The planner for a fit: the engine in service without a state; ``previous``'s engine when
    it plans with the same state; else a new engine on the shared timetables (without
    calibration when the engine refuses the state: the summary is then marked refused)."""
    state = None if summary is None else summary.state
    if summary is None or state is None:
        return base_planner(loaded, summary)
    if (
        previous is not None
        and previous.loaded is loaded
        and same_state(previous.calibration, state)
    ):
        return replace(previous, summary=summary)
    try:
        models, engine = _engine_for(
            loaded.snapshot,
            loaded.stations,
            loaded.delay_model,
            loaded.models,
            state,
            loaded.timetables,
            loaded.line_delays,
        )
    except Exception as exc:  # e.g. TransferInputError: plan without calibration
        log.warning(
            "calibration refused by the engine (%s): planning without it", type(exc).__name__
        )
        return base_planner(loaded, replace(summary, state=None, refused=True))
    return Planner(loaded, engine, models, summary)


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


MAX_SUMMARIES = 4096
"""Fit summaries kept (one per account; each holds the account's ``CalibrationState``)."""
MAX_VIEWS = 64
"""Calibration views (JSON) kept in memory; the others are read from the database."""
MAX_FORGOTTEN = 10_000
"""Deleted account ids remembered, so a fit that ends after the deletion is not kept."""
URGENT_LEAD_S = 30.0
"""A first fit a request waits for is queued as due this long ago: ahead of the fits due since,
behind those that have waited longer (queued fits age, so none is passed over for ever)."""


class LogUnavailable(Exception):
    """An account's outcome log could not be read (or fitted)."""


class CalibrationPending(Exception):
    """The account has no calibration view yet; its fit is queued."""


class ViewUnavailable(Exception):
    """The account's calibration view cannot be shown (a number in it is not finite)."""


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
        if self.options.calibrated_engines < 1:
            raise ValueError("calibrated_engines must be at least 1")
        self._clock = clock
        self._warmup = warmup
        self.overlay = OverlaySource(paths.overlay)
        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        self._current: Loaded | None = None
        self._warming: Loaded | None = None
        self._state: EngineState = "no-data"
        self._loading = False
        self._last_check = -float("inf")
        self._failed: Sources | None = None
        self._thread: threading.Thread | None = None
        self._slots: asyncio.Semaphore | None = None
        self._slots_loop: asyncio.AbstractEventLoop | None = None
        self._turns: dict[str, _Turn] = {}
        """Per account with a request in ``run``: its turn (on ``_slots_loop`` only)."""
        self._outcomes: OutcomeStore | None = None
        # Per account: the generation of changes, the fit summary, a few views, the engine.
        self._generation: dict[str, int] = {}
        self._summaries: OrderedDict[str, FitSummary] = OrderedDict()
        self._views: OrderedDict[str, str] = OrderedDict()
        self._engines: OrderedDict[str, Planner] = OrderedDict()
        self._build_lock = threading.Lock()
        self._forgotten: OrderedDict[str, None] = OrderedDict()
        # The background worker: fits due (debounced or asked for), retries after a failure.
        self._due: dict[str, float] = {}
        self._retry_at: dict[str, float] = {}
        self._retry_s: dict[str, float] = {}
        self._cal_failed: dict[str, int] = {}
        """The generation whose fit failed; it waits for its retry."""
        self._last_fit: dict[str, float] = {}
        # Requests waiting on the event loop for an account's first fit, one per account; the
        # worker wakes them through their loop.
        self._waiters: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Event]] = {}
        self._running: str | None = None
        self._worker: threading.Thread | None = None
        self._stopping = False
        self._overlay_busy = False

    # -- loading ------------------------------------------------------------------------------

    def _sources(self) -> Sources | None:
        folder = current_snapshot_dir(self._paths)
        return (
            None
            if folder is None
            else sources_of(folder, self._paths.delay_model, self._paths.line_delay_model)
        )

    def check(self, *, force: bool = False) -> bool:
        """Start loading a new engine when the data changed. True when a load started."""
        now = time.monotonic()
        with self._lock:
            if self._loading or (not force and now - self._last_check < self.options.check_every_s):
                return False
            self._last_check = now
        sources = self._sources()
        with self._lock:
            if self._loading or self._stopping:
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
            # The calibrated engines go first, so they are not held next to the new engine;
            # calibrated accounts build theirs again on their next search.
            self._engines.clear()
            thread = threading.Thread(
                target=self._load, args=(sources,), name="sprinter-engine-load", daemon=True
            )
            self._thread = thread
            thread.start()  # under the lock: ``wait_idle`` never sees an unstarted thread
        return True

    def wait_idle(self, timeout: float | None = None) -> None:
        """Wait for a running load and for the fits that are due (tests and tools); a fit that
        waits for its retry after a failure is not waited for."""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._lock:
            while (
                self._loading
                or self._overlay_busy
                or self._running is not None
                or (self._due and self._current is not None)
            ):
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return
                self._wake.wait(0.05 if remaining is None else min(remaining, 0.05))

    def stop(self, timeout: float = 10.0) -> None:
        """Stop the background worker (at shutdown, before the outcome store closes)."""
        with self._lock:
            self._stopping = True
            self._due.clear()
            self._retry_at.clear()
            worker = self._worker
            self._wake.notify_all()
            self._notify(None)
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout)

    def _build(self, sources: Sources) -> Loaded:
        return build_loaded(
            sources,
            self._paths.stations,
            self._paths.delay_model,
            self._paths.station_aliases,
            self._paths.line_delay_model,
        )

    def _load(self, sources: Sources) -> None:
        started = time.perf_counter()
        # The realtime timetable goes too: searches use planned times until the new engine is
        # in service.
        with self._lock:
            in_service = self._current
        if in_service is not None and in_service.timetables is not None:
            in_service.timetables.drop_realtime()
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
                # Fits and calibrated engines belong to the previous timetable. Each account
                # plans with its last fit's state (provisional) until it is fitted again in the
                # background, the most recently active first; engines are built by searches.
                previous = list(self._summaries.items())  # least recently active first
                self._engines.clear()
                self._summaries = OrderedDict(
                    (a, replace(summary, loaded=loaded, provisional=True))
                    for a, summary in previous
                )
                due = time.monotonic() - 1.0
                for rank, (account_id, _) in enumerate(reversed(previous)):
                    self._due.setdefault(account_id, due + rank * 1e-6)
                self._notify(None)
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
                elif self._current.timetables is not None:
                    self._current.timetables.resume_realtime()
        finally:
            with self._lock:
                self._loading = False
                self._engines.clear()
                if self._due:
                    self._start_worker()
                self._wake.notify_all()
            self.check_overlay()

    # -- realtime ------------------------------------------------------------------------------

    def check_overlay(self) -> bool:
        """Start a background refresh of the overlay: read the file when it changed and build
        the realtime timetable of the newest overlay on the engine in service, then publish it
        there. True when a refresh started (never while a snapshot loads or another refresh
        runs)."""
        with self._lock:
            loaded = self._current
            if loaded is None or self._loading or self._stopping or self._overlay_busy:
                return False
            self._overlay_busy = True
            thread = threading.Thread(
                target=self._refresh_overlay, args=(loaded,), name="sprinter-overlay", daemon=True
            )
            thread.start()
        return True

    def _refresh_overlay(self, loaded: Loaded) -> None:
        try:
            overlay = self.overlay.refresh()
            timetables = loaded.timetables
            if (
                overlay is None
                or timetables is None
                or overlay.snapshot_id != loaded.manifest.snapshot_id
                or timetables.published is overlay
            ):
                return
            started = time.perf_counter()
            try:
                built = timetables.build(overlay)  # held here until it is published
            except RealtimeDropped:  # a new engine is loading: not a failure of this overlay
                return
            except TimetableUnavailable:  # failed before
                self.overlay.failed(overlay)
                return
            except Exception as exc:
                log.warning(
                    "realtime timetable not built (%s): searches keep the previous overlay",
                    type(exc).__name__,
                )
                self.overlay.failed(overlay)
                return
            timetables.publish(overlay)
            del built
            log.debug("realtime timetable built (%.0f ms)", (time.perf_counter() - started) * 1000)
        except Exception as exc:  # never kill the caller's loop
            log.warning("realtime refresh failed (%s)", type(exc).__name__)
        finally:
            with self._lock:
                self._overlay_busy = False
                self._wake.notify_all()

    def _pick(self, loaded: Loaded, now: int) -> OverlayPick:
        """The overlay a search on ``loaded`` uses now. A pick of the published overlay holds
        its realtime timetable: keep the pick while the search runs."""
        current = None if loaded.timetables is None else loaded.timetables.current()
        published = None if current is None else current[0]
        pick = self.overlay.pick(published, loaded.manifest.snapshot_id, now)
        if current is not None and pick.overlay is published:
            return replace(pick, timetable=current[1])
        return pick

    # -- calibration per account --------------------------------------------------------------

    def use_outcomes(self, store: OutcomeStore) -> None:
        """Learn from this outcome log (``create_app`` attaches its store); fit again when it
        recovers from a failure."""
        self._outcomes = store
        store.on_recover = self._store_recovered

    def _store_recovered(self) -> None:
        """The outcome log opens again: the fits waiting for a retry run now. (The store calls
        this holding its own lock; the host never calls the store holding the host's.)"""
        with self._lock:
            now = time.monotonic()
            for account_id in list(self._retry_at):
                self._due[account_id] = now
            self._retry_at.clear()
            if self._due:
                self._start_worker()
            self._wake.notify_all()

    def _learn(self, account_id: str, loaded: Loaded) -> Learned | None:
        """The account's fit on ``loaded``; None without an outcome log. ``LogUnavailable``
        when the log cannot be read or fitted. Runs in the worker only."""
        store = self._outcomes
        if store is None:
            return None
        try:
            records = fit_records(store, account_id, background=True)
            settings = read_settings(store, account_id, background=True)
            interpreter = SnapshotInterpreter(loaded.snapshot, loaded.platform_by_code)
            learned = learn(records, settings, int(self._clock()), interpreter)
        except Exception as exc:  # never let the outcome log stop a search
            log.warning("calibration not updated (%s): the outcome log", type(exc).__name__)
            raise LogUnavailable from None
        log.info(
            "calibration fitted: %d of %d outcomes used, learning %s%s",
            learned.fit.used,
            learned.outcomes,
            "on" if settings.enabled else "off",
            ", refused" if learned.refused else "",
        )
        return learned

    # The caller of each ``_keep_*`` holds the lock.

    def _keep_summary(self, account_id: str, summary: FitSummary) -> None:
        """Keep ``summary`` unless the account has a newer one on its engine (a provisional one
        never replaces any). The order of ``_summaries`` is that of recent activity
        (``known``), so the least recently active account's summary goes first."""
        if summary.loaded is not self._current or account_id in self._forgotten:
            return
        known = self._summaries.get(account_id)
        if (
            known is not None
            and known.loaded is summary.loaded
            and (summary.provisional or known.generation > summary.generation)
        ):
            return
        self._summaries[account_id] = summary
        while len(self._summaries) > MAX_SUMMARIES:
            self._summaries.popitem(last=False)

    def _keep_view(self, account_id: str, view: str) -> None:
        if account_id in self._forgotten:
            return
        self._views[account_id] = view
        self._views.move_to_end(account_id)
        while len(self._views) > MAX_VIEWS:
            self._views.popitem(last=False)

    def _keep_engine(self, account_id: str, planner: Planner) -> None:
        """A search's planner: kept when it has an engine of its own (never during a load)."""
        if (
            planner.engine is planner.loaded.engine
            or planner.loaded is not self._current
            or self._loading
            or account_id in self._forgotten
        ):
            return
        self._engines[account_id] = planner
        self._engines.move_to_end(account_id)
        while len(self._engines) > self.options.calibrated_engines:
            self._engines.popitem(last=False)

    def _ask(self, account_id: str, *, urgent: bool = False) -> None:
        """Queue a fit of the account unless one is queued, running or waiting for its retry,
        no sooner than ``calibration_min_interval_s`` after its previous fit began. ``urgent``
        (a request waits for the account's first fit) queues it as due ``URGENT_LEAD_S`` ago,
        moving a queued one forward (the caller holds the lock)."""
        if account_id in self._forgotten or self._stopping or self._outcomes is None:
            return
        if account_id in self._retry_at or self._running == account_id:
            return
        now = time.monotonic()
        due = now - URGENT_LEAD_S if urgent else now
        last = self._last_fit.get(account_id)
        if last is not None:
            due = max(due, last + self.options.calibration_min_interval_s)
        queued = self._due.get(account_id)
        if queued is not None and queued <= due:
            return
        self._due[account_id] = due
        self._start_worker()
        self._wake.notify_all()

    def known(self, account_id: str, loaded: Loaded) -> FitSummary | None:
        """The account's fit summary on ``loaded``, when the host holds one (counts as the
        account's activity)."""
        with self._lock:
            summary = self._summaries.get(account_id)
            if summary is None or summary.loaded is not loaded:
                return None
            self._summaries.move_to_end(account_id)
            return summary

    def _stored_summary(self, account_id: str, loaded: Loaded) -> FitSummary | None:
        """The account's stored fit as a summary on ``loaded`` (kept, with its view); None
        without one. A stored fit of this snapshot and of the log as it is now
        (``log_version``) is current and is not fitted again; any other is provisional and its
        fit is queued. Reads the database: call it in the threadpool."""
        store = self._outcomes
        if store is None:
            return None
        try:
            found = store.stored_fit(account_id)
        except Exception as exc:  # the log may be unavailable: plan without it
            log.warning("stored calibration not read (%s)", type(exc).__name__)
            return None
        if found is None:
            return None
        row, version = found
        current = (
            row.log_version == version
            and row.snapshot_id == loaded.manifest.snapshot_id
            and row.view is not None
        )
        with self._lock:
            generation = self._generation.get(account_id, 0)
        summary = FitSummary.stored(loaded, generation, row.summary, provisional=not current)
        if summary is None:
            log.warning("stored calibration not readable: planning without it until refitted")
        with self._lock:
            if summary is not None and self._summaries.get(account_id) is None:
                self._keep_summary(account_id, summary)
                if row.view is not None:
                    self._keep_view(account_id, row.view)
            kept = self._summaries.get(account_id)
            if kept is None or kept.loaded is not loaded or kept.provisional:
                self._ask(account_id)
            return kept if kept is not None and kept.loaded is loaded else None

    def summary_now(self, account_id: str, loaded: Loaded) -> FitSummary | None:
        """What the host knows about the account's fit on ``loaded`` without waiting: the
        summary it holds, else the stored one; without either the fit is queued. Reads the
        database (the threadpool)."""
        summary = self.known(account_id, loaded)
        if summary is None:
            summary = self._stored_summary(account_id, loaded)
        if summary is None:
            with self._lock:
                self._ask(account_id)
        return summary

    async def fit_for(self, account_id: str, loaded: Loaded) -> FitSummary | None:
        """The account's fit summary on ``loaded`` for a search or the calibration view: the
        one the host holds or the stored one at once (a provisional one is refitted in the
        background). Without either (its first fit), the fit is queued as urgent and one request
        per account waits for it on the event loop, up to ``fit_wait_s``; further requests
        meanwhile go on without it."""
        if self._outcomes is None:
            return None
        summary = self.known(account_id, loaded)
        if summary is None:
            summary = await run_in_threadpool(self._stored_summary, account_id, loaded)
        if summary is not None:
            return summary
        await self._wait(account_id, timeout_s=self.options.fit_wait_s)
        return self.known(account_id, loaded)

    async def _wait(self, account_id: str, *, timeout_s: float) -> None:
        loop = asyncio.get_running_loop()
        event = asyncio.Event()
        with self._lock:
            if account_id in self._waiters or account_id in self._forgotten or self._stopping:
                self._ask(account_id)
                return
            self._waiters[account_id] = (loop, event)
            self._ask(account_id, urgent=True)
        try:
            async with asyncio.timeout(timeout_s):
                await event.wait()
        except TimeoutError:
            pass
        finally:
            with self._lock:
                if self._waiters.get(account_id, (None, None))[1] is event:
                    del self._waiters[account_id]

    def _notify(self, account_id: str | None) -> None:
        """Wake the requests waiting for the account (every account with None); the caller
        holds the lock."""
        for waiting, (loop, event) in list(self._waiters.items()):
            if account_id is None or waiting == account_id:
                with contextlib.suppress(RuntimeError):  # the loop is closed
                    loop.call_soon_threadsafe(event.set)

    def await_fit(self, account_id: str, loaded: Loaded, timeout_s: float) -> FitSummary | None:
        """Block until the worker has a fit summary of the account on ``loaded``, up to
        ``timeout_s`` (tests and tools; requests use ``fit_for``)."""
        if self._outcomes is None:
            return None
        deadline = time.monotonic() + timeout_s
        with self._lock:
            while True:
                summary = self._summaries.get(account_id)
                if summary is not None and summary.loaded is loaded and not summary.provisional:
                    return summary
                if account_id in self._forgotten or self._current is not loaded:
                    return None
                self._ask(account_id)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self._wake.wait(min(remaining, 0.25))

    def planner(self, account_id: str, loaded: Loaded) -> Planner:
        """What the account plans with on ``loaded``. Never fits or waits: without a fit summary
        the account plans with the engine in service (and its fit is queued). May build the
        account's engine (call it in the threadpool, inside a slot); only searches keep built
        engines."""
        summary = self.known(account_id, loaded)
        if summary is None:
            with self._lock:
                self._ask(account_id)
        if summary is None or summary.state is None:
            return base_planner(loaded, summary)
        with self._lock:
            cached = self._engines.get(account_id)
            if (
                cached is not None
                and cached.loaded is loaded
                and same_state(cached.calibration, summary.state)
            ):
                self._engines.move_to_end(account_id)
                return replace(cached, summary=summary)
        with self._build_lock:
            with self._lock:
                cached = self._engines.get(account_id)
            planner = planner_with(loaded, summary, cached)
            with self._lock:
                if planner.summary is not summary and planner.summary is not None:
                    self._keep_summary(account_id, planner.summary)  # refused by the engine
                self._keep_engine(account_id, planner)
        return planner

    def outcomes_changed(self, account_id: str) -> None:
        """The account's outcomes or setting changed: fit again after
        ``calibration_debounce_s``, and no sooner than ``calibration_min_interval_s`` after its
        previous fit began."""
        with self._lock:
            if account_id in self._forgotten or self._stopping:
                return
            self._generation[account_id] = self._generation.get(account_id, 0) + 1
            self._retry_at.pop(account_id, None)
            now = time.monotonic()
            due = now + self.options.calibration_debounce_s
            last = self._last_fit.get(account_id)
            if last is not None:
                due = max(due, last + self.options.calibration_min_interval_s)
            self._due[account_id] = due
            self._start_worker()
            self._wake.notify_all()

    def forget(self, account_id: str) -> None:
        """Drop everything kept for a deleted account; a fit or search that ends later keeps
        nothing for it."""
        with self._lock:
            self._forgotten[account_id] = None
            while len(self._forgotten) > MAX_FORGOTTEN:
                self._forgotten.popitem(last=False)
            for table in (
                self._generation,
                self._summaries,
                self._views,
                self._engines,
                self._due,
                self._retry_at,
                self._retry_s,
                self._cal_failed,
                self._last_fit,
            ):
                table.pop(account_id, None)
            self._notify(account_id)

    def calibration_behind(self, account_id: str) -> bool:
        """True while a change of the account has not been learned from yet, or its first fit on
        this engine is queued (a fit that failed waits for its retry and does not count)."""
        with self._lock:
            return self._behind(account_id)

    def _behind(self, account_id: str) -> bool:
        if self._outcomes is None or self._current is None:
            return False
        if account_id in self._due or self._running == account_id:
            return True
        summary = self._summaries.get(account_id)
        generation = self._generation.get(account_id, 0)
        if summary is None or summary.loaded is not self._current:
            return False
        if self._cal_failed.get(account_id) == generation:
            return False  # waits for its retry
        return summary.provisional or generation != summary.generation

    def _start_worker(self) -> None:
        """Start the background worker unless it runs (the caller holds the lock)."""
        if self._worker is None and not self._stopping:
            worker = threading.Thread(target=self._work, name="sprinter-calibration", daemon=True)
            self._worker = worker
            worker.start()

    def _next(self) -> str | None:
        """The account whose fit is due now, removed from the queue; None when nothing is due
        yet (the caller holds the lock)."""
        now = time.monotonic()
        for queue in (self._due, self._retry_at):
            ready = [a for a, at in queue.items() if at <= now]
            if ready:
                account_id = min(ready, key=lambda a: queue[a])
                del queue[account_id]
                return account_id
        return None

    def _work(self) -> None:
        """Run due fits one at a time, for every account; exit when nothing is queued."""
        while True:
            with self._lock:
                while True:
                    if self._stopping or (self._current is None and not self._loading):
                        # No engine: each account is fitted when a request asks on one.
                        self._due.clear()
                        self._retry_at.clear()
                    if not self._due and not self._retry_at:
                        self._worker = None
                        self._wake.notify_all()
                        return
                    if self._current is None:  # the first engine is loading
                        self._wake.wait(0.5)
                        continue
                    account_id = self._next()
                    if account_id is not None:
                        self._running = account_id
                        break
                    waits = [at for q in (self._due, self._retry_at) for at in q.values()]
                    self._wake.wait(max(0.01, min(waits) - time.monotonic()))
            try:
                self._refit(account_id)
            finally:
                with self._lock:
                    self._running = None
                    self._wake.notify_all()
                    self._notify(account_id)

    def _refit(self, account_id: str) -> None:
        started = time.perf_counter()
        with self._lock:
            loaded = self._current
            attempted = self._generation.get(account_id, 0)
            known = self._summaries.get(account_id)
            previous = self._engines.get(account_id)
            retrying = account_id in self._cal_failed
            if loaded is None or account_id in self._forgotten:
                return
            self._last_fit[account_id] = time.monotonic()
        if (
            not retrying
            and known is not None
            and known.loaded is loaded
            and known.generation == attempted
            and not known.unavailable
            and not known.provisional
        ):
            return  # this generation is fitted already
        try:
            version = self._log_version(account_id)  # read before the log: never newer than it
            try:
                learned = self._learn(account_id, loaded)
            except LogUnavailable:
                # The log could not be read: keep what the account has, try again later.
                with self._lock:
                    if known is None or known.loaded is not loaded:
                        self._keep_summary(account_id, FitSummary.unreadable(loaded, attempted))
                delay_s = self._retry_later(account_id, attempted)
                log.warning("outcome log unavailable: calibration retried in %.0f s", delay_s)
                return
            if learned is None:
                return
            summary = FitSummary.of(loaded, learned, attempted)
            kept = previous if previous is not None and previous.loaded is loaded else None
            # The engine is built to learn whether it accepts the state; it replaces an engine
            # the account's searches keep (warmed up first), and is dropped otherwise.
            built = planner_with(loaded, summary, kept)
            summary = built.summary or summary
            planner = built if kept is not None else None
            shown = replace(learned, refused=True) if summary.refused else learned
            view = view_json(shown, loaded.snapshot)
            if (
                planner is not None
                and kept is not None
                and planner.engine is not kept.engine
                and planner.engine is not loaded.engine
            ):
                try:
                    self._warmup(replace(loaded, engine=planner.engine, models=planner.models))
                except Exception as exc:  # the engine may still answer other queries
                    log.warning("warm-up search failed (%s)", type(exc).__name__)
            with self._lock:
                self._keep_summary(account_id, summary)
                self._keep_view(account_id, view)
                if planner is not None and account_id in self._engines:
                    if planner.engine is loaded.engine:
                        self._engines.pop(account_id, None)
                    else:
                        self._keep_engine(account_id, planner)
                self._cal_failed.pop(account_id, None)
                self._retry_s.pop(account_id, None)
                stored = account_id not in self._forgotten
            if stored:
                self._store_fit(account_id, loaded, summary, view, version)
            if (
                planner is not None
                and previous is not None
                and planner.engine is not previous.engine
            ):
                log.info(
                    "calibrated engine replaced (%.0f ms)", (time.perf_counter() - started) * 1000
                )
        except Exception as exc:
            # Handled: this generation waits for a retry with back-off, never a loop.
            delay_s = self._retry_later(account_id, attempted)
            log.error(
                "calibration failed (%s); the account plans as before, retry in %.0f s",
                type(exc).__name__,
                delay_s,
            )

    def _log_version(self, account_id: str) -> int | None:
        store = self._outcomes
        try:
            return None if store is None else store.log_version(account_id)
        except Exception:  # the fit itself reports an unreadable log
            return None

    def _store_fit(
        self,
        account_id: str,
        loaded: Loaded,
        summary: FitSummary,
        view: str,
        version: int | None,
    ) -> None:
        """Store the fit so a restart or a new timetable plans with it at once."""
        store = self._outcomes
        if store is None:
            return
        fit = StoredFit(
            snapshot_id=loaded.manifest.snapshot_id,
            fitted_at=int(self._clock()),
            summary=summary.payload(),
            view=view,
            log_version=version,
        )
        try:
            store.put_fit(account_id, fit)
        except Exception as exc:  # the fit stays in use; it is stored with the next one
            log.warning("calibration not stored (%s)", type(exc).__name__)

    def _retry_later(self, account_id: str, generation: int) -> float:
        """Mark ``generation``'s fit of the account as failed and schedule its retry with
        back-off (a further change cancels it); returns the delay."""
        with self._lock:
            self._cal_failed[account_id] = generation
            delay_s = min(
                self.options.calibration_retry_max_s,
                max(self.options.calibration_retry_s, 2 * self._retry_s.get(account_id, 0.0)),
            )
            self._retry_s[account_id] = delay_s
            if self._generation.get(account_id, 0) == generation and not self._stopping:
                self._retry_at[account_id] = time.monotonic() + delay_s
                self._start_worker()
                self._wake.notify_all()
        return delay_s

    def calibration_view(self, account_id: str, loaded: Loaded) -> bytes | None:
        """The account's ``CalibrationView`` (JSON) from the view stored with its latest fit,
        with the setting stored now and whether a fit is pending (``updating``). Never fits or
        waits: without a stored view it queues the fit and raises ``CalibrationPending``
        (``fit_for`` waits for a first fit before). None without an outcome log, or when it
        could not be read. Reads the database (the threadpool)."""
        store = self._outcomes
        if store is None:
            return None
        with self._lock:
            summary = self._summaries.get(account_id)
            if summary is not None and summary.loaded is loaded and summary.unavailable:
                return None
            view = self._views.get(account_id)
        if view is None:
            found = store.stored_fit(account_id)
            view = None if found is None else found[0].view
            with self._lock:
                if view is None:
                    self._ask(account_id)
                    raise CalibrationPending
                self._keep_view(account_id, view)
        if view == VIEW_UNAVAILABLE:
            raise ViewUnavailable
        with self._lock:
            behind = self._behind(account_id)
        settings = read_settings(store, account_id).model_dump_json(by_alias=True)
        head = f'{{"settings":{settings},"updating":{"true" if behind else "false"},'
        return head.encode() + view[1:].encode()

    def _calibration_status(self, account_id: str, loaded: Loaded | None) -> dict[str, Any]:
        """Never fits: without a summary on the engine in service the fit is queued and the
        status says ``updating``."""
        summary = None
        if loaded is not None and loaded is self._current:
            summary = self.summary_now(account_id, loaded)
        if summary is None and self._outcomes is not None and loaded is self._current:
            try:
                enabled = read_settings(self._outcomes, account_id).enabled
                learning = "on" if enabled else "off"
            except Exception:  # the store cannot answer: say so
                learning = "unavailable"
        elif summary is None or summary.unavailable:
            learning = "unavailable"
        else:
            learning = "on" if summary.enabled else "off"
        return {
            "learning": learning,
            "inUse": summary is not None and summary.state is not None,
            "outcomesUsed": 0 if summary is None else summary.used,
            "effectiveOutcomes": 0 if summary is None else summary.effective,
            "updating": self.calibration_behind(account_id),
        }

    def check_profile(self, profile: ProfileContract) -> MobilityProfile:
        """The engine's own checks of a profile (422 ``invalid-profile`` when it refuses)."""
        return engine_profile(profile)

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

    async def run(self, fn: Callable[..., T], *args: Any, account: str | None = None) -> T:
        """Run ``fn`` in the threadpool once ``account`` has its turn (one request of an
        account at a time) and one of the ``slots`` is free; 503 ``busy`` when both have not
        come within ``slot_wait_s``."""
        loop = asyncio.get_running_loop()
        if self._slots is None or self._slots_loop is not loop:
            self._slots = asyncio.Semaphore(self.options.slots)
            self._slots_loop = loop
            self._turns = {}
        slots = self._slots
        turns = self._turns
        turn: _Turn | None = None
        if account is not None:
            turn = turns.get(account)
            if turn is None:
                turn = turns[account] = _Turn()
            turn.users += 1
        try:
            try:
                async with asyncio.timeout(self.options.slot_wait_s):
                    if turn is not None:
                        await turn.lock.acquire()
                    try:
                        await slots.acquire()
                    except BaseException:
                        if turn is not None:
                            turn.lock.release()
                        raise
            except TimeoutError:
                raise ApiProblem(
                    503, "busy", "the server is busy; try again shortly", retry_after_s=2
                ) from None
            try:
                return await run_in_threadpool(fn, *args)
            finally:
                slots.release()
                if turn is not None:
                    turn.lock.release()
        finally:
            if account is not None and turn is not None:
                turn.users -= 1
                if turn.users == 0 and turns.get(account) is turn:
                    del turns[account]

    def search(self, planner: Planner, request: SearchRequest, profile: ProfileContract) -> bytes:
        """A ``SearchView`` as JSON with the account's ``profile`` (the stored profile of
        ``request.profile_id``); its ``snapshotId`` is the snapshot of the engine that computed
        it."""
        loaded = planner.loaded
        engine = planner.engine
        for station in (request.from_, request.to):
            if station not in engine.complex_index:
                raise ApiProblem(
                    422, "unknown-station", "the current timetable has no station with this id"
                )
        modes = chosen_modes(loaded, request.modes)
        query = Query(
            from_=request.from_,
            to=request.to,
            depart_after=request.depart_after,
            window_s=request.window(),
            profile=engine_profile(profile),
            max_transfers=request.max_transfers,
            arrive_by=request.arrive_by,
            earlier_s=request.earlier(),
            modes=modes,
        )
        now = int(self._clock())
        pick = self._pick(loaded, now)
        realtime = pick.status
        if pick.overlay is None:
            result = engine.search(query, None, now)
        else:
            try:
                result = engine.search(query, pick.overlay, now)
            except Exception as exc:
                if not isinstance(exc, TimetableUnavailable):  # that one was logged already
                    log.warning(
                        "search with realtime data failed (%s): planned times", type(exc).__name__
                    )
                result = engine.search(query, None, now)
                realtime = planned("unavailable").status
        return dumps(
            {
                "snapshotId": loaded.manifest.snapshot_id,
                "timeMode": "depart-after" if query.arrive_by is None else "arrive-by",
                "deadline": query.arrive_by,
                "query": to_json(query),
                "result": to_json(result),
                "lookup": build_lookup(loaded.snapshot, result),
                "realtime": realtime,
                "calibration": {
                    "used": planner.calibration is not None,
                    "outcomes": 0
                    if planner.summary is None or planner.calibration is None
                    else planner.summary.used,
                },
            }
        )

    def reestimate(
        self,
        planner: Planner,
        request: ReestimateRequest,
        profile: ProfileContract,
        compositions: Callable[[coach.TrainKey], VirtualTrain | None] | None = None,
    ) -> bytes:
        """The personal ``TransferEstimate`` to the platform now assigned, or null when the
        complex has no platform with that code or no legal path leads there. With the
        request's train numbers, the trains' positions come from ``compositions`` (those
        already held for coach advice; decision D30)."""
        loaded = planner.loaded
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
        personal = engine_profile(profile)
        # An NS platform change names a rail platform.
        to_idx = loaded.platform_by_code.get(
            (request.complex_idx, "rail", request.to_platform_code.lower())
        )
        if to_idx is None:
            return b"null"
        vehicles = (
            None
            if compositions is None
            else coach.reestimate_vehicles(snapshot, loaded.stations, request, to_idx, compositions)
        )
        estimate = planner.models.aggressive.estimate(
            TransferContext(
                complex_idx=request.complex_idx,
                from_platform_idx=request.from_platform_idx,
                to_platform_idx=to_idx,
                profile=personal,
                at=request.at,
                inbound_trip_idx=request.inbound_trip_idx,
                onward_trip_idx=request.onward_trip_idx,
                vehicles=vehicles,
            )
        )
        return dumps(None if estimate is None else to_json(estimate))

    def coach_plan(self, planner: Planner, request: CoachRequest) -> coach.CoachPlan:
        """The rides and changes of a ``POST /api/coach`` request on the account's engine, with
        the realtime overlay a search would use now (planned times when it cannot be used);
        409 ``snapshot-changed`` for another snapshot, 422 for an itinerary that does not
        belong to it."""
        loaded = planner.loaded
        if request.snapshot_id != loaded.manifest.snapshot_id:
            raise ApiProblem(409, "snapshot-changed", "the timetable has changed; search again")
        chosen_modes(loaded, request.modes)
        now = self._clock()
        pick = self._pick(loaded, int(now))  # holds the realtime timetable while it plans
        if pick.overlay is not None:
            try:
                return coach.plan(planner.engine, loaded.stations, request, pick.overlay, now)
            except ApiProblem:
                raise
            except Exception as exc:
                if not isinstance(exc, TimetableUnavailable):  # that one was logged already
                    log.warning("coach with realtime data failed (%s)", type(exc).__name__)
        return coach.plan(planner.engine, loaded.stations, request, None, now)

    def coach_answer(
        self,
        plan: coach.CoachPlan,
        trains: Mapping[coach.TrainKey, VirtualTrain | None],
        profile: ProfileContract,
    ) -> bytes:
        """The ``CoachView`` for a plan and the compositions fetched for it."""
        return dumps(coach.answer(plan, trains, engine_profile(profile)))

    def status(self, account_id: str) -> dict[str, Any]:
        """A ``StatusView`` (camelCase JSON) for the account."""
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
            "calibration": self._calibration_status(account_id, loaded),
        }
        if loaded is None:
            return {
                "snapshotId": "",
                "timetable": {
                    **dataset("missing", None),
                    "validFrom": None,
                    "validTo": None,
                    "serviceDates": [],
                    "modes": [],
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
                "modes": list(loaded.modes),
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
            "realtime": self._pick(loaded, now).status,
            **common,
        }
