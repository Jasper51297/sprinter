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

from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StrictBool, StringConstraints
from pydantic.alias_generators import to_camel

from .common import Contract, Epoch, Mode, PlatformCode, ProfileId
from .station import GeometrySource, PathFeatures, SafetyFlag

Num = Annotated[float, Field(strict=True, allow_inf_nan=False)]
"""A finite JSON number (integer or not); never text or a boolean."""
StrictEpoch = Annotated[int, Field(strict=True, ge=0, le=2**32 - 1)]
Index = Annotated[int, Field(strict=True, ge=0)]
"""A row index into the server's current timetable snapshot."""
StationId = Annotated[str, StringConstraints(min_length=1, max_length=100)]
"""A station complex id from the snapshot (``stoparea:…``)."""

MAX_WINDOW_S = 4 * 3600
MAX_TRANSFERS = 5
DEFAULT_WINDOW_S = 3600
DEFAULT_MAX_TRANSFERS = 3


class ApiContract(Contract):
    """A contract whose JSON keys are camelCase (the engine's and the app's naming)."""

    model_config = ConfigDict(alias_generator=to_camel, serialize_by_alias=True)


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
    from_: str = Field(alias="from", description="Complex id of the origin.")
    to: str
    depart_after: Epoch
    window_s: int = Field(ge=0, description="Range of departures to consider, in seconds.")
    profile: MobilityProfile
    max_transfers: int = Field(ge=0)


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
    assumptions: list[str]
    safety_flags: list[SafetyFlag]
    learned: LearnedCorrection | None = Field(
        description="Set when calibration changed this personal estimate; null otherwise "
        "(always null for the official change time)."
    )


RiskDriverKind = Literal[
    "inbound-delay",
    "model-uncertainty",
    "heuristic-geometry",
    "no-delay-history",
    "platform-not-confirmed",
    "platform-change-likely",
    "lift-required",
    "official-change-not-allowed",
    "onward-may-wait",
    "realtime-stale",
    "official-only",
    "boards-after-whistle",
]


class RiskDriver(ApiContract):
    kind: RiskDriverKind
    detail: str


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
    p_make: float | None
    saving_if_made_s: float
    cost_if_missed_vs_baseline_s: float | None
    expected_saving_s: float | None
    free_bet: bool


class Itinerary(ApiContract):
    kind: Literal["baseline", "aggressive"]
    legs: list[Leg]
    departure: Epoch
    arrival: Epoch
    transfers: int
    worst_slack_band: Literal[0, 1, 2, 3]
    saving_s: float | None
    bet: Bet | None
    label: Literal["baseline", "sprinter-estimate"]


class SearchDiagnostics(ApiContract):
    runs: int
    rounds: int
    labels: int
    boardings: int


class SearchResult(ApiContract):
    baseline: list[Itinerary]
    aggressive: list[Itinerary] = Field(
        description="Only the options an official planner would not show."
    )
    diagnostics: SearchDiagnostics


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
    """``POST /api/search``. ``windowS`` and ``maxTransfers`` default to the app's values. The
    server plans with the signed-in account's stored profile ``profileId``."""

    from_: StationId = Field(alias="from")
    to: StationId
    depart_after: StrictEpoch
    profile_id: ProfileId
    window_s: Annotated[int, Field(strict=True, ge=0, le=MAX_WINDOW_S)] = DEFAULT_WINDOW_S
    max_transfers: Annotated[int, Field(strict=True, ge=0, le=MAX_TRANSFERS)] = (
        DEFAULT_MAX_TRANSFERS
    )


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
    query: Query
    result: SearchResult
    lookup: SearchLookup
    realtime: RealtimeStatus
    calibration: SearchCalibration


class ReestimateRequest(ApiContract):
    """``POST /api/reestimate``: the personal estimate for one transfer after a platform change,
    with the signed-in account's stored profile ``profileId``. Indices are those of a search
    result, and ``snapshotId`` is that result's: the server refuses (409) when its timetable is
    no longer the one the indices came from."""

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


class StationOption(ApiContract):
    """A station picker entry (``GET /api/station-options``)."""

    id: str
    name: str
    code: str | None = Field(description="NS/IFF station code ('ut'), when known.")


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
