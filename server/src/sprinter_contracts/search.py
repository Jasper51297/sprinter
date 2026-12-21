"""Search API contracts: what the app sends to plan a journey and what the server answers.

The field names are camelCase (``alias``): this JSON is the routing engine's own result format
(``sprinter_engine.serialize.to_json``). Station, platform and trip references inside results
are row indices into the server's current timetable snapshot; ``SearchView.lookup`` names every
index a result uses. Boundary types written by the Python builders keep their snake_case keys
(``PathFeatures`` inside a ``TransferEstimate``).

Request models check JSON types strictly (no numbers as text, no 0/1 as booleans). A profile's
numbers must lie in the ranges ``MobilityProfile`` declares (the app's profile editor offers the
same ranges); the engine then checks the profile again with its own rules.
"""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BeforeValidator,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)

from .common import (
    ApiContract,
    Contract,
    Epoch,
    Mode,
    PlatformCode,
    ProfileId,
    at_most_one_per_mode,
)
from .station import GeometrySource, PathFeatures, SafetyFlag
from .texts import Assumption, RiskDriver

Num = Annotated[float, Field(strict=True, allow_inf_nan=False)]
"""A finite JSON number (integer or not); never text or a boolean."""
StrictEpoch = Annotated[int, Field(strict=True, ge=0, le=2**32 - 1)]
Index = Annotated[int, Field(strict=True, ge=0)]
"""A row index into the server's current timetable snapshot."""
StationId = Annotated[str, StringConstraints(min_length=1, max_length=100)]
"""A station complex id from the snapshot (``stoparea:…``)."""


def _each_once(value: list[Mode]) -> list[Mode]:
    if len(set(value)) != len(value):
        raise ValueError("each mode once")
    return value


ChosenModes = Annotated[
    list[Mode],
    Field(min_length=1),
    BeforeValidator(at_most_one_per_mode),
    AfterValidator(_each_once),
]
"""Modes chosen for a search (decision D34): at least one, each once."""

MAX_WINDOW_S = 4 * 3600
MAX_TRANSFERS = 5
DEFAULT_WINDOW_S = 3600
"""Departures considered after ``departAfter`` when a request names no window."""
DEFAULT_ARRIVE_BY_WINDOW_S = 3 * 3600
"""Departures considered before ``arriveBy`` when a request names no window (decision D24)."""
DEFAULT_MAX_TRANSFERS = 3
MAX_EARLIER_S = 2 * 3600
DEFAULT_EARLIER_S = 1800
"""Leaving after: departures also considered before ``departAfter`` (never before the server's
clock) when a request names none (decision M17)."""


# ---------------------------------------------------------------------------------------------
# Mobility profile
# ---------------------------------------------------------------------------------------------


class EscalatorUse(ApiContract):
    mode: Literal["stand", "walk", "run"]
    added_speed_mps: Annotated[Num, Field(ge=0, le=3)] = Field(
        description="Your own speed on top of the belt, 0–3 m/s."
    )


class MobilityProfile(ApiContract):
    """A mobility profile as the app edits it. Every number has a physically sensible range
    (the app's profile editor offers the same); the engine checks the profile again."""

    id: ProfileId
    label: Annotated[str, StringConstraints(min_length=1, max_length=60)]
    flat_pace_mps: Annotated[Num, Field(ge=0.5, le=8)] = Field(
        description="Horizontal pace on the flat, 0.5–8 m/s."
    )
    stair_up_mps: Annotated[Num, Field(ge=0.1, le=2)] = Field(
        description="Stairs: vertical metres per second going up, 0.1–2."
    )
    stair_down_mps: Annotated[Num, Field(ge=0.1, le=2)] = Field(
        description="Stairs: vertical metres per second going down, 0.1–2."
    )
    escalator: EscalatorUse
    alight_s: Annotated[Num, Field(ge=0, le=120)] = Field(
        description="From the train stopping to standing on the platform, 0–120 s."
    )
    personal_reserve_s: Annotated[Num, Field(ge=0, le=120)] = Field(
        description="Your own margin, 0–120 s."
    )
    respect_door_close_lead: StrictBool = Field(
        description="Plan with the operator's door-close lead (decision M11)."
    )
    lift_policy: Literal["only-if-no-alternative"]
    confidence_floor: Annotated[Num, Field(ge=0, le=1)] | None = Field(
        description="Hide aggressive options below this chance of making it, 0–1 (null: show all)."
    )


# ---------------------------------------------------------------------------------------------
# Query and results (the engine's JSON)
# ---------------------------------------------------------------------------------------------


class Query(ApiContract):
    """The query as planned: exactly one of ``departAfter`` and ``arriveBy`` is set."""

    from_: str = Field(alias="from", description="Complex id of the origin.")
    to: str
    depart_after: Epoch | None = Field(description="Leave at or after; null when arriving by.")
    window_s: int = Field(
        ge=0,
        description="Departures considered, in seconds: from departAfter on, or before arriveBy.",
    )
    profile: MobilityProfile
    max_transfers: int = Field(ge=0)
    arrive_by: Epoch | None = Field(
        description="The deadline: arrive at or before (decision D24); null when leaving after."
    )
    earlier_s: int = Field(
        default=0,
        ge=0,
        description="Leaving after: departures also considered before departAfter, never "
        "before the server's clock (decision M17); 0 when arriving by.",
    )
    modes: list[Mode] | None = Field(
        default=None,
        description="The modes whose trips the search may board, sorted (decision D34); null: "
        "every mode.",
    )


class PlatformState(ApiContract):
    planned_idx: int
    actual_idx: int | None
    confirmed: bool


class RideLeg(ApiContract):
    kind: Literal["ride"]
    trip_idx: int
    trip_id: str
    train_number: str | None
    mode: Mode
    from_: PlatformState = Field(alias="from")
    to: PlatformState
    departure: Epoch
    arrival: Epoch


class TransferBreakdown(ApiContract):
    """Each term of the time needed for a transfer, in seconds."""

    alight: float
    on_platform: float
    horizontal: float
    vertical: float
    gates: float
    door_lead: float
    reserve: float
    calibration: float


class LearnedCorrection(ApiContract):
    """What the server learned from your logged outcomes and put into a personal estimate. Its
    seconds are the breakdown's ``calibration`` term."""

    speed_factor: float = Field(
        description="Your speed factor for this profile: the model's movement time is "
        "multiplied by it (1 = the model as it is)."
    )
    speed_outcomes: float = Field(
        description="Logged outcomes behind the speed factor, weighted by age (half weight "
        "after a year)."
    )
    pair_correction_s: float = Field(
        description="Seconds added to the movement on this platform pair at this time of day "
        "(negative: removed); 0 without one."
    )
    pair_outcomes: float = Field(
        description="Logged outcomes behind the pair's correction, weighted by age; 0 without one."
    )


class TransferEstimate(ApiContract):
    seconds: float
    sigma_s: float
    breakdown: TransferBreakdown
    path: PathFeatures
    geometry: GeometrySource
    assumptions: list[Assumption] = Field(
        description="Each with its code and parameters (sprinter_contracts.texts) and the "
        "English sentence."
    )
    safety_flags: list[SafetyFlag]
    learned: LearnedCorrection | None = Field(
        description="Set when calibration changed this personal estimate; null otherwise "
        "(always null for the official change time)."
    )


class Risk(ApiContract):
    p_make: float | None = Field(description="Chance of making it; null when unknown.")
    band: Literal["high", "medium", "low", "unknown"]
    drivers: list[RiskDriver]


class ItinerarySummary(ApiContract):
    departure: Epoch
    arrival: Epoch
    transfers: int
    train_numbers: list[str | None]


class Fallback(ApiContract):
    """What happens if a transfer is missed (computed with the conservative model)."""

    itinerary: ItinerarySummary | None
    arrival: Epoch | None
    cost_vs_plan_s: float | None
    cost_vs_baseline_s: float | None


class TransferLeg(ApiContract):
    kind: Literal["transfer"]
    complex_idx: int
    inbound_trip_idx: int
    onward_trip_idx: int
    from_: PlatformState = Field(alias="from")
    to: PlatformState
    available_s: float
    needed: TransferEstimate
    conservative_needed_s: float | None
    slack_s: float
    required_pace_mps: float | None
    tight: bool
    risk: Risk
    fallback: Fallback | None
    personal_needed: TransferEstimate | None


Leg = Annotated[RideLeg | TransferLeg, Field(discriminator="kind")]


class Bet(ApiContract):
    """docs/risk-model.md, "The bet". Leaving after: savings are earlier arrivals. Arriving by
    (decision D24): savings are later departures, and ``lateIfMissedS`` says how late you are if
    you miss it."""

    p_make: float | None
    saving_if_made_s: float | None = Field(
        description="Null only when arriving by and no official option arrives in time."
    )
    cost_if_missed_vs_baseline_s: float | None
    expected_saving_s: float | None
    free_bet: bool
    late_if_missed_s: float | None = Field(
        description="Arriving by: the latest fallback arrival minus the deadline (0 or less: "
        "still in time); null when a fallback is missing, and always when leaving after."
    )


class Itinerary(ApiContract):
    kind: Literal["baseline", "aggressive"]
    legs: list[Leg]
    departure: Epoch
    arrival: Epoch
    transfers: int
    worst_slack_band: Literal[0, 1, 2, 3, 4] = Field(
        description="The worst change's slack band: 0 two minutes or more, 1 one to two "
        "minutes, 2 30–60 s, 3 under 30 s, 4 below 0 s (the change does not fit; only an "
        "itinerary refined with the trains' positions, never a search)."
    )
    saving_s: float | None = Field(
        description="Aggressive options: the earlier arrival (leaving after) or the later "
        "departure (arriving by) against the official reference; null without one."
    )
    bet: Bet | None
    label: Literal["baseline", "sprinter-estimate"]


class SearchDiagnostics(ApiContract):
    runs: int
    rounds: int
    labels: int
    boardings: int


class DepartureWindow(ApiContract):
    """The departures from the origin a search considered (both ends included)."""

    start: Epoch
    end: Epoch


class SearchResult(ApiContract):
    baseline: list[Itinerary]
    aggressive: list[Itinerary] = Field(
        description="Only the options an official planner would not show."
    )
    diagnostics: SearchDiagnostics
    asked_at: Epoch = Field(
        description="The moment the realtime data's age is measured against (decision M9). "
        "Leaving after: departAfter, or the server's clock when that is later (never the "
        "earlier departures earlierS adds). Arriving by: the window's start."
    )
    window: DepartureWindow | None = Field(
        description="Leaving after: from earlierS before departAfter, but not before the "
        "server's clock (and never later than departAfter), to departAfter + windowS. "
        "Arriving by: windowS "
        "seconds ending at the deadline minus the shortest travel time the timetable allows, "
        "starting no earlier than the server's clock. Null when no departure can arrive in "
        "time (arriveByEmpty: the window would end before now, or unreachable) and from a "
        "station to itself."
    )
    arrive_by_empty: Literal["past", "unreachable"] | None = Field(
        description="Arriving by, when nothing is found: 'past', nothing leaving now or later "
        "arrives by the deadline (no train you can still take arrives by then; the window is "
        "null when it would end before now, or set when now cut its start); 'unreachable', no "
        "rides in the timetable connect the two stations. Null otherwise, also when a window "
        "the clock did not cut holds no journey (decision D24)."
    )


# ---------------------------------------------------------------------------------------------
# Names for the indices a result uses
# ---------------------------------------------------------------------------------------------


class ComplexInfo(ApiContract):
    id: str
    name: str
    iff_code: str | None


class PlatformInfo(ApiContract):
    id: str
    code: str | None
    mode: Mode
    complex_idx: int


class TripInfo(ApiContract):
    id: str
    train_number: str | None
    product: str | None
    line: str | None = Field(
        description="The line's public name, from GTFS route_short_name (decision D33): for a "
        "metro, tram or bus its short name ('E', '9', '12'); for a train its short name only "
        "when that holds a digit ('IC37', 'S47', 'RB51'), since a short name without one "
        "('Sprinter', 'Intercity') is a product name. Null when there is none."
    )
    headsign: str | None
    mode: Mode
    service_date: str


class SearchLookup(ApiContract):
    """Names for every index the itineraries refer to. Keys are snapshot row indices."""

    complexes: dict[str, ComplexInfo]
    platforms: dict[str, PlatformInfo]
    trips: dict[str, TripInfo]


# ---------------------------------------------------------------------------------------------
# Realtime status
# ---------------------------------------------------------------------------------------------

PlannedReason = Literal["unavailable", "mismatch", "stale"]
"""Why a search used planned times: ``unavailable`` (no overlay, or one the server could not read
or use), ``mismatch`` (the overlay belongs to another snapshot) or ``stale`` (older than 10
minutes)."""


class RealtimeLive(ApiContract):
    kind: Literal["live"]
    as_of: Epoch = Field(description="The overlay's as_of (server clock).")
    age_s: float = Field(ge=0, description="The overlay's age when the search ran.")
    not_refreshed: PlannedReason | None = Field(
        description="Set when a newer overlay could not be read and this one was used instead."
    )


class RealtimePlanned(ApiContract):
    kind: Literal["planned"]
    reason: PlannedReason


RealtimeStatus = Annotated[RealtimeLive | RealtimePlanned, Field(discriminator="kind")]


# ---------------------------------------------------------------------------------------------
# Requests and views
# ---------------------------------------------------------------------------------------------


class SearchRequest(ApiContract):
    """``POST /api/search``: leave at or after ``departAfter``, or arrive by ``arriveBy``
    (decision D24); exactly one of the two, and two different stations (422 otherwise).
    ``windowS`` (departures considered: after ``departAfter``, or before ``arriveBy``) and
    ``maxTransfers`` default to the app's values. The departures searched span at most
    ``MAX_WINDOW_S`` (4 h): leaving after, ``earlierS`` and ``windowS`` together (422
    otherwise). The server plans with the signed-in account's stored profile ``profileId``."""

    from_: StationId = Field(alias="from")
    to: StationId
    depart_after: StrictEpoch | None = None
    arrive_by: StrictEpoch | None = None
    profile_id: ProfileId
    window_s: Annotated[int, Field(strict=True, ge=0, le=MAX_WINDOW_S)] | None = Field(
        default=None,
        description="Null or absent: 1 h after departAfter, 3 h before arriveBy.",
    )
    max_transfers: Annotated[int, Field(strict=True, ge=0, le=MAX_TRANSFERS)] = (
        DEFAULT_MAX_TRANSFERS
    )
    earlier_s: Annotated[int, Field(strict=True, ge=0, le=MAX_EARLIER_S)] | None = Field(
        default=None,
        description="Leaving after: also show departures up to this many seconds before "
        "departAfter, never ones that have left (decision M17). Null or absent: 30 min. "
        "Ignored when arriving by.",
    )
    modes: ChosenModes | None = Field(
        default=None,
        description="Board only trips of these modes (decision D34), each once; they must be "
        "modes of the server's timetable (TimetableStatus.modes; 422 otherwise). Null or "
        "absent: every mode.",
    )

    @model_validator(mode="after")
    def _one_question(self) -> Self:
        if (self.depart_after is None) == (self.arrive_by is None):
            raise ValueError("give either departAfter or arriveBy")
        if self.from_ == self.to:
            raise ValueError("from and to are the same station")
        if self.earlier() + self.window() > MAX_WINDOW_S:
            raise ValueError("earlierS and windowS together may span at most 4 hours")
        return self

    def window(self) -> int:
        """``window_s``, or the default for the question asked."""
        if self.window_s is not None:
            return self.window_s
        return DEFAULT_WINDOW_S if self.arrive_by is None else DEFAULT_ARRIVE_BY_WINDOW_S

    def earlier(self) -> int:
        """``earlier_s``, or the default; 0 when arriving by."""
        if self.arrive_by is not None:
            return 0
        return DEFAULT_EARLIER_S if self.earlier_s is None else self.earlier_s


class SearchCalibration(ApiContract):
    """Whether a search planned with what was learned from your outcomes."""

    used: bool = Field(description="True when the personal model included learned corrections.")
    outcomes: int = Field(description="Outcomes they were learned from (0 when not used).")


class SearchView(ApiContract):
    """``POST /api/search``: the query as planned, the result, names, realtime and calibration
    use."""

    snapshot_id: str = Field(
        description="The timetable snapshot the result's indices belong to; a re-estimate "
        "sends it back."
    )
    time_mode: Literal["depart-after", "arrive-by"] = Field(
        description="The question asked: leave after query.departAfter, or arrive by the "
        "deadline (decision D24)."
    )
    deadline: Epoch | None = Field(description="Arriving by: the deadline; null otherwise.")
    query: Query
    result: SearchResult
    lookup: SearchLookup
    realtime: RealtimeStatus
    calibration: SearchCalibration


TrainNumber = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9]{1,6}$")]


class ReestimateRequest(ApiContract):
    """``POST /api/reestimate``: the personal estimate for one transfer after a platform change,
    with the signed-in account's stored profile ``profileId``. Indices are those of a search
    result, and ``snapshotId`` is that result's: the server refuses (409) when its timetable is
    no longer the one the indices came from. With ``trainNumbers`` and ``serviceDate`` (both or
    neither; they must be the two trips' own) the estimate uses the trains' positions from the
    compositions the server already holds for ``POST /api/coach`` (decision D30); it never asks
    NS for one."""

    complex_idx: Index
    from_platform_idx: Index
    to_platform_code: PlatformCode = Field(
        description="The newly assigned platform code of the onward train ('7a')."
    )
    inbound_trip_idx: Index
    onward_trip_idx: Index
    at: StrictEpoch
    profile_id: ProfileId
    snapshot_id: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    train_numbers: Annotated[list[TrainNumber], Field(min_length=2, max_length=2)] | None = Field(
        default=None, description="The inbound and the onward train's numbers."
    )
    service_date: Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9]{8}$")] | None = (
        Field(default=None, description="The trains' service date (YYYYMMDD).")
    )

    @model_validator(mode="after")
    def _trains_with_date(self) -> Self:
        if (self.train_numbers is None) != (self.service_date is None):
            raise ValueError("give trainNumbers and serviceDate together")
        return self


class StationOption(ApiContract):
    """A station picker entry (``GET /api/station-options``)."""

    id: str
    name: str
    code: str | None = Field(description="NS/IFF station code ('ut'), when known.")
    lat: float | None = Field(
        description="Latitude (WGS84, 5 decimals); null when the timetable has no position."
    )
    lon: float | None = Field(description="Longitude (WGS84, 5 decimals); null likewise.")
    aliases: list[str] = Field(
        description="Other names people use (config/station-aliases.yaml): nicknames, short "
        "forms, former names; then the names of the stop areas merged into the station (a "
        "metro, tram or bus stop's own name)."
    )
    nearest_excluded: bool = Field(
        description="True when the app must never offer this station as the nearest one: it "
        "has no position, or no real name (RET stop areas named 'Onbekend')."
    )
    modes: list[Mode] = Field(
        description="The modes of the trips that let passengers board or alight at the "
        "station, each once, sorted by name: ['bus', 'rail'] for a station with bus stops "
        "(a bus at a stop served by tram and bus counts as bus). The list holds only stations "
        "where some trip lets passengers board or alight."
    )


DataSourceKind = Literal["network", "missing"]
"""Whether the server has loaded a dataset (``network``) or has none (``missing``)."""

EngineState = Literal["no-data", "loading", "warming-up", "ready", "failed"]


class DatasetStatus(ApiContract):
    source: DataSourceKind
    built_at: Epoch | None = Field(description="When the dataset was built; null if unknown.")
    age_s: float | None = Field(description="Server time minus built_at; null if unknown.")


class TimetableStatus(ApiContract):
    source: DataSourceKind
    built_at: Epoch | None
    age_s: float | None
    valid_from: Epoch | None
    valid_to: Epoch | None
    service_dates: list[str] = Field(description="Service days covered (YYYYMMDD, Amsterdam).")
    modes: list[Mode] = Field(
        description="The modes of the timetable's trips, sorted by name: what a search may "
        "choose from (SearchRequest.modes, decision D34). Empty without a timetable."
    )


class CalibrationStatus(ApiContract):
    """The learning loop in short (``GET /api/calibration`` has the details)."""

    learning: Literal["on", "off", "unavailable"] = Field(
        description="The setting as of the latest fit; unavailable: the outcome log could not be "
        "read."
    )
    in_use: bool = Field(description="True when searches plan with what was learned.")
    outcomes_used: int
    effective_outcomes: float = Field(description="The outcomes used, weighted by age.")
    updating: bool = Field(description="True while a change waits to be learned from.")


class StatusView(ApiContract):
    """``GET /api/status``: the data the server plans with, and whether it can search now."""

    snapshot_id: str = Field(description="The current timetable snapshot; empty when none.")
    timetable: TimetableStatus
    stations: DatasetStatus
    delays: DatasetStatus
    door_close_lead_s: dict[Mode, float] = Field(
        description="Operator door-close lead per enabled mode. Not a profile value."
    )
    attribution: list[str]
    engine_state: EngineState
    engine_ready: bool = Field(description="True when a search can run without waiting.")
    server_time: Epoch
    realtime: RealtimeStatus = Field(description="What a search started now would use.")
    overlay_as_of: Epoch | None = Field(
        description="as_of of the newest overlay the server read, even when it is not used."
    )
    calibration: CalibrationStatus


ErrorCode = Literal[
    "invalid-request",
    "invalid-profile",
    "unknown-station",
    "no-data",
    "warming-up",
    "busy",
    "rate-limited",
    "snapshot-changed",
    "not-found",
    "outcome-log-full",
    "body-too-large",
    "failed",
    "cross-origin",
    "unsupported-media-type",
    "signed-out",
    "recovery-only",
    "step-up-required",
    "forbidden",
    "too-many-attempts",
    "not-configured",
    "username-invalid",
    "username-taken",
    "sign-up-closed",
    "sign-up-unavailable",
    "sign-up-limit",
    "invite-invalid",
    "passkey-failed",
    "challenge-expired",
    "account-disabled",
    "recovery-failed",
    "claim-unavailable",
    "last-admin",
    "last-passkey",
    "confirmation-mismatch",
    "calibration-pending",
    "storage-full",
    "claim-refused",
    "passkey-limit",
    "account-changed",
]


class ApiError(Contract):
    """The JSON body of every error answer. ``code`` says what went wrong (``signed-out``: no
    valid session; ``step-up-required``: a passkey check is needed first; ``recovery-only``: a
    recovery session may only register a passkey); ``fields`` names the request fields that
    failed validation (422), never their values."""

    detail: str
    code: ErrorCode | None = None
    fields: list[str] | None = None
