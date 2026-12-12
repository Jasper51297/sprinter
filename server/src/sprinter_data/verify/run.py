"""Run resolved golden and negative cases against the engine and classify every result.

Statuses: PASS (golden found / negative not offered), FAIL (golden not found, with the engine's
diagnosis / negative offered under at least one of its profiles), ERROR (the case did not
resolve, its fixture snapshot is not loaded, a golden case has no query, or no query can be built
around a negative case's transfer). PENDING is counted in the report and fails ``exit_code``, but
nothing here produces it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from sprinter_contracts.cases import ResolvedCase, ResolvedCaseSet
from sprinter_engine.engine import SprinterEngine
from sprinter_engine.jsmath import js_round, num_str
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.types import (
    ExpectedTransfer,
    Itinerary,
    MobilityProfile,
    Query,
    TimetableSnapshot,
    TransferDiagnosis,
    TransferLeg,
)

Status = Literal["PASS", "FAIL", "PENDING", "ERROR"]

DEFAULT_WINDOW_S = 3600
DEFAULT_MAX_TRANSFERS = 4


@dataclass(frozen=True)
class CaseResult:
    id: str
    kind: Literal["golden", "negative"]
    source_file: str
    status: Status
    detail: str


def _expected(c: ResolvedCase) -> ExpectedTransfer:
    return ExpectedTransfer(
        complex_id=c.transfer.complex_id,
        arrive_trip_id=c.transfer.arrive.trip_id,
        depart_trip_id=c.transfer.depart.trip_id,
    )


def contains_transfer(
    snapshot: TimetableSnapshot, itineraries: Sequence[Itinerary], expected: ExpectedTransfer
) -> bool:
    """True if any itinerary changes from the expected inbound to the expected onward trip."""
    return any(
        isinstance(leg, TransferLeg)
        and snapshot.trips[leg.inbound_trip_idx].id == expected.arrive_trip_id
        and snapshot.trips[leg.onward_trip_idx].id == expected.depart_trip_id
        for it in itineraries
        for leg in it.legs
    )


def describe_diagnosis(d: TransferDiagnosis) -> str:
    if d.kind == "found":
        return "found"
    if d.kind == "trip-not-in-snapshot":
        return f"trip {d.trip_id} is not in the snapshot"
    if d.kind == "outside-window":
        return f"outside the search window: {d.detail}"
    if d.kind == "max-transfers":
        return f"needs {d.needed_transfers} transfers, above the limit"
    if d.kind == "no-path":
        return f"no legal walking path: {d.detail}"
    if d.kind == "infeasible" and d.needed is not None and d.available_s is not None:
        b = d.needed.breakdown
        return (
            f"judged infeasible: needs {num_str(js_round(d.needed.seconds))} s, has "
            f"{num_str(d.available_s)} s (alight {num_str(b.alight)}, platform "
            f"{num_str(b.on_platform)}, horizontal {num_str(b.horizontal)}, vertical "
            f"{num_str(b.vertical)}, gates {num_str(b.gates)}, door lead {num_str(b.door_lead)}, "
            f"reserve {num_str(b.reserve)}, calibration {num_str(b.calibration)})"
        )
    if d.itinerary is None:
        return d.kind
    if d.kind == "below-confidence-floor":
        return (
            f"below the confidence floor: the bet leaving {num_str(d.itinerary.departure)} and "
            f"arriving {num_str(d.itinerary.arrival)} has a {num_str(d.p_make or 0)} chance of "
            f"making it, under the profile's floor of {num_str(d.floor or 0)}, so it is not shown"
        )
    if d.kind == "saves-no-time":
        return (
            f"saves no time: an official itinerary leaving {num_str(d.itinerary.departure)} "
            f"arrives {num_str(d.itinerary.arrival)} with {d.itinerary.transfers} transfers, "
            "so the bet is not shown"
        )
    return (
        f"dominated by an itinerary arriving {num_str(d.itinerary.arrival)} with "
        f"{d.itinerary.transfers} transfers"
    )


def query_around_transfer(
    snapshot: TimetableSnapshot, c: ResolvedCase, profile: MobilityProfile, max_transfers: int
) -> Query | str:
    """The query for a negative case: from the inbound trip's stop before the transfer station to
    the onward trip's stop after it, departing when the inbound trip leaves that stop, with no
    window. Uses the inbound trip's last call and the onward trip's first call at the station.
    Returns an error message instead when either trip is not in the snapshot, or the station is
    not a call of the inbound trip after its first stop and of the onward trip before its last."""
    index = {t.id: i for i, t in enumerate(snapshot.trips)}
    inbound = index.get(c.transfer.arrive.trip_id)
    onward = index.get(c.transfer.depart.trip_id)
    if inbound is None or onward is None:
        return "transfer trips are not in the snapshot"
    events = snapshot.events

    def complex_at(row: int) -> int:
        if not 0 <= row < events.length:
            return -1
        return snapshot.platforms[int(events.platform_idx[row])].complex_idx

    target = next(
        (i for i, cx in enumerate(snapshot.complexes) if cx.id == c.transfer.complex_id), -1
    )
    in_trip = snapshot.trips[inbound]
    on_trip = snapshot.trips[onward]
    arrive_row = -1
    for r in range(in_trip.first_event + 1, in_trip.first_event + in_trip.event_count):
        if complex_at(r) == target:
            arrive_row = r
    depart_row = -1
    for r in range(on_trip.first_event, on_trip.first_event + on_trip.event_count - 1):
        if complex_at(r) == target and depart_row == -1:
            depart_row = r
    if arrive_row == -1 or depart_row == -1:
        return "transfer station is not an intermediate stop of both trains"
    frm = complex_at(arrive_row - 1)
    to = complex_at(depart_row + 1)
    if frm < 0 or to < 0:
        return "transfer station is not an intermediate stop of both trains"
    return Query(
        from_=snapshot.complexes[frm].id,
        to=snapshot.complexes[to].id,
        depart_after=int(events.departure[arrive_row - 1]),
        window_s=0,
        profile=profile,
        max_transfers=max_transfers,
    )


def _run_golden(c: ResolvedCase, engine: SprinterEngine) -> tuple[Status, str]:
    q = c.query
    if q is None:
        return "ERROR", "golden case without a query"
    query = Query(
        from_=q.from_complex_id,
        to=q.to_complex_id,
        depart_after=q.depart_after,
        window_s=DEFAULT_WINDOW_S,
        profile=DEFAULT_PROFILES[str(q.profile)],
        max_transfers=DEFAULT_MAX_TRANSFERS,
    )
    diagnosis = engine.explain_transfer(query, _expected(c))
    if diagnosis.kind == "found":
        return "PASS", "found"
    return "FAIL", describe_diagnosis(diagnosis)


def _run_negative(
    c: ResolvedCase, snapshot: TimetableSnapshot, engine: SprinterEngine
) -> tuple[Status, str]:
    offered: list[str] = []
    for profile_id in c.profiles:
        query = query_around_transfer(snapshot, c, DEFAULT_PROFILES[str(profile_id)], 1)
        if isinstance(query, str):
            return "ERROR", query
        result = engine.search(query)
        explained = engine.explain_transfer(query, _expected(c))
        if (
            contains_transfer(snapshot, [*result.baseline, *result.aggressive], _expected(c))
            or explained.kind == "found"
        ):
            offered.append(str(profile_id))
    if offered:
        return "FAIL", f"offered under profile(s): {', '.join(offered)}"
    return "PASS", f"not offered under {', '.join(str(p) for p in c.profiles)}"


def run_verification(
    cases: ResolvedCaseSet,
    snapshots: dict[str, TimetableSnapshot],
    engine_for: Callable[[TimetableSnapshot], SprinterEngine],
) -> list[CaseResult]:
    results = [
        CaseResult(
            id=e.source_file,
            kind="negative" if e.source_file.startswith("negative/") else "golden",
            source_file=e.source_file,
            status="ERROR",
            detail=e.message,
        )
        for e in cases.errors
    ]
    for c in cases.cases:
        snapshot = snapshots.get(c.fixture)
        if snapshot is None:
            results.append(
                CaseResult(
                    c.id,
                    c.kind,
                    c.source_file,
                    "ERROR",
                    f"snapshot for fixture '{c.fixture}' not loaded",
                )
            )
            continue
        engine = engine_for(snapshot)
        status, detail = (
            _run_golden(c, engine) if c.kind == "golden" else _run_negative(c, snapshot, engine)
        )
        results.append(CaseResult(c.id, c.kind, c.source_file, status, detail))
    return results


def exit_code(results: Sequence[CaseResult]) -> int:
    return 1 if any(r.status in ("FAIL", "ERROR", "PENDING") for r in results) else 0


def format_report(results: Sequence[CaseResult]) -> str:
    lines: list[str] = []
    for kind in ("golden", "negative"):
        rs = [r for r in results if r.kind == kind]

        def count(s: Status, rs: list[CaseResult] = rs) -> int:
            return sum(1 for r in rs if r.status == s)

        lines.append(
            f"{kind:<8} {len(rs)} cases: {count('PASS')} pass, {count('FAIL')} fail, "
            f"{count('PENDING')} pending, {count('ERROR')} error"
        )
        for r in rs:
            if r.status != "PASS":
                lines.append(f"  {r.status:<7} {r.source_file}: {r.detail}")
    return "\n".join(lines)
