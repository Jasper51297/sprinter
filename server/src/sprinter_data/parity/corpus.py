"""Seeded query corpora for the parity harness (inputs in the TypeScript engine's JSON shape)."""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sprinter_contracts.realtime import RealtimeOverlay
from sprinter_engine.profiles import DEFAULT_PROFILES, PROFILE_ORDER
from sprinter_engine.serialize import to_json
from sprinter_engine.types import EscalatorUse, MobilityProfile, TimetableSnapshot

_BUCKETS = ("weekday-peak", "weekday-offpeak", "weekend")


def profiles(rnd: random.Random) -> list[MobilityProfile]:
    """Each default profile as defined (``respect_door_close_lead`` off) and with
    ``respect_door_close_lead`` on, plus two edited ones."""
    out: list[MobilityProfile] = []
    for pid in PROFILE_ORDER:
        base = DEFAULT_PROFILES[pid]
        out.append(base)
        out.append(replace(base, respect_door_close_lead=True))
    out.append(
        replace(
            DEFAULT_PROFILES["brisk"],
            escalator=EscalatorUse(mode="stand", added_speed_mps=0.7),
            alight_s=rnd.choice([0, 30]),
            personal_reserve_s=rnd.choice([0, 25]),
            confidence_floor=0.9,
        )
    )
    out.append(replace(DEFAULT_PROFILES["running"], flat_pace_mps=2.5, confidence_floor=0.6))
    return out


def calibrated(snap: TimetableSnapshot, cal: dict[str, Any]) -> list[tuple[int, int]]:
    """The (from, to) platform index pairs a calibration has entries for, sorted."""
    by_id = {p.id: i for i, p in enumerate(snap.platforms)}
    pairs = {(by_id[k.split("|")[1]], by_id[k.split("|")[2]]) for k in cal["pairs"]}
    return sorted(pairs)


def calibration(snap: TimetableSnapshot, rnd: random.Random, pairs: int) -> dict[str, Any]:
    """A random calibration in JSON form: α for some profiles, and β and σ per time bucket for
    up to ``pairs`` random platform pairs within one complex (a platform may pair with itself)."""
    personal = {
        pid: {"alpha": rnd.choice([0.7, 0.9, 1.0, 1.15, 1.4]), "n": rnd.randint(0, 40)}
        for pid in PROFILE_ORDER
        if rnd.random() < 0.7
    }
    by_complex: dict[int, list[int]] = {}
    for i, p in enumerate(snap.platforms):
        by_complex.setdefault(p.complex_idx, []).append(i)
    complexes = [c for c, ps in by_complex.items() if ps]
    entries: dict[str, Any] = {}
    for _ in range(pairs):
        c = rnd.choice(complexes)
        a, b = rnd.choice(by_complex[c]), rnd.choice(by_complex[c])
        prefix = f"{snap.complexes[c].id}|{snap.platforms[a].id}|{snap.platforms[b].id}|"
        for bucket in _BUCKETS:
            if rnd.random() < 0.7:
                entries[prefix + bucket] = {
                    "betaS": rnd.choice([-120, -40, -10, 0, 15, 120, 300]),
                    "sigmaS": rnd.choice([5, 12]),
                    "n": rnd.randint(0, 12),
                }
    return {"version": 1, "personal": personal, "pairs": entries}


def dst_switches(snap: TimetableSnapshot) -> list[int]:
    """01:00 UTC on each service date, or the day after one, that is a last Sunday of March or
    October (the moment Europe/Amsterdam switches between summer and winter time)."""
    days: set[date] = set()
    for d in snap.service_dates:
        day = date(int(d[:4]), int(d[4:6]), int(d[6:]))
        days.update((day, day + timedelta(days=1)))
    return sorted(
        int(datetime(day.year, day.month, day.day, 1, tzinfo=UTC).timestamp())
        for day in days
        if day.month in (3, 10) and day.weekday() == 6 and day.day + 7 > 31
    )


def interesting_times(snap: TimetableSnapshot, rnd: random.Random) -> int:
    """A time (epoch seconds) within 90 minutes of a switch between summer and winter time, when
    the snapshot spans one, or else shortly before or after a time-bucket edge (06:30, 09:00,
    16:00, 18:30 or midnight, local winter time) on day 0, 1 or 5 counted from the snapshot's
    first day. Day 5 and the midnight edge can lie outside the snapshot's validity."""
    switches = dst_switches(snap)
    if switches and rnd.random() < 0.5:
        return rnd.choice(switches) + rnd.randint(-5400, 5400)
    base = snap.valid_from - snap.valid_from % 86400 - 3600  # about local midnight (UTC+1)
    day = rnd.choice([0, 0, 1, 5])  # Monday, Tuesday, Saturday for a snapshot starting on Monday
    edge = rnd.choice([6 * 3600 + 1800, 9 * 3600, 16 * 3600, 18 * 3600 + 1800, 24 * 3600])
    return base + day * 86400 + edge + rnd.choice([rnd.randint(-150, 20), rnd.randint(-900, 300)])


def transfer_items(
    snap: TimetableSnapshot,
    rnd: random.Random,
    count: int,
    focus: list[tuple[int, int]] | None = None,
    mapped: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Alternating transfer estimates and risk assessments on random platform pairs within one
    complex: about half on the ``focus`` pairs (calibrated ones) when given, and about half of the
    rest in ``mapped`` complexes (those with a station artefact) when any."""
    profs = [to_json(p) for p in profiles(rnd)]
    by_complex: dict[int, list[int]] = {}
    for i, p in enumerate(snap.platforms):
        by_complex.setdefault(p.complex_idx, []).append(i)
    complexes = list(by_complex)
    with_map = [c for c in complexes if mapped and snap.complexes[c].id in mapped]
    items: list[dict[str, Any]] = []
    for k in range(count):
        if focus and rnd.random() < 0.5:
            a, b = rnd.choice(focus)
            c = snap.platforms[a].complex_idx
        else:
            c = rnd.choice(with_map) if with_map and rnd.random() < 0.5 else rnd.choice(complexes)
            a, b = rnd.choice(by_complex[c]), rnd.choice(by_complex[c])
        ctx = {
            "complexIdx": c,
            "fromPlatformIdx": a,
            "toPlatformIdx": b,
            "profile": rnd.choice(profs),
            "at": interesting_times(snap, rnd),
            "inboundTripIdx": rnd.choice([-1, *(rnd.randrange(len(snap.trips)) for _ in range(4))]),
            "onwardTripIdx": rnd.choice([-1, *(rnd.randrange(len(snap.trips)) for _ in range(4))]),
        }
        if k % 2 == 0:
            items.append({"kind": "estimate", "ctx": ctx, "availableS": rnd.randint(0, 420)})
        else:
            item: dict[str, Any] = {
                "kind": "risk",
                "ctx": ctx,
                "slackS": rnd.choice([-30, 0, 5, 20, 45, 90, 150, 400]) + rnd.random(),
                "withPair": rnd.random() < 0.8,
            }
            if rnd.random() < 0.4:
                item["live"] = {
                    "inboundDelayS": rnd.choice([0, 30, 140]),
                    "ageS": rnd.choice([5, 60, 61, 200]),
                }
            if rnd.random() < 0.3:
                item["platformConfirmed"] = rnd.random() < 0.5
            items.append(item)
    return items


def _query(
    snap: TimetableSnapshot,
    rnd: random.Random,
    profs: list[dict[str, Any]],
    hints: list[Any] | None = None,
) -> dict[str, Any]:
    if hints and rnd.random() < 0.75:
        h = rnd.choice(hints)
        return {
            "from": h.from_,
            "to": h.to,
            "departAfter": h.depart_after,
            "windowS": rnd.choice([3600, 3600, 1800, 7200, 0]),
            "profile": rnd.choice(profs),
            "maxTransfers": rnd.choice([0, 1, 2, 3, 4, 4]),
        }
    n = len(snap.complexes)
    a = rnd.randrange(n)
    b = rnd.randrange(n) if rnd.random() < 0.05 else (a + rnd.randrange(1, n)) % n if n > 1 else a
    base = snap.valid_from - snap.valid_from % 86400 - 3600  # about local midnight (UTC+1)
    when = (
        base
        + rnd.choice([0, 0, 0, 1]) * 86400
        + rnd.choice(
            [rnd.randint(5 * 3600, 23 * 3600), rnd.randint(22 * 3600, 25 * 3600), 8 * 3600]
        )
    )
    return {
        "from": snap.complexes[a].id,
        "to": snap.complexes[b].id,
        "departAfter": when,
        "windowS": rnd.choice([3600, 3600, 1800, 7200, 0]),
        "profile": rnd.choice(profs),
        "maxTransfers": rnd.choice([0, 1, 2, 3, 4, 4]),
    }


def search_items(
    snap: TimetableSnapshot,
    rnd: random.Random,
    count: int,
    transfers_seen: list[tuple[str, str, str]],
    hints: list[Any] | None = None,
    explain: bool = True,
) -> list[dict[str, Any]]:
    """Searches, explanations (of a ``transfers_seen`` candidate 70 % of the time when there are
    any, otherwise of random trips at a random complex) and fallbacks from a platform, in the
    ratio 2:1:1. With ``explain`` false, every item is a search."""
    profs = [to_json(p) for p in profiles(rnd)]
    items: list[dict[str, Any]] = []
    for k in range(count):
        roll = k % 4
        query = _query(snap, rnd, profs, hints)
        if roll in (0, 1) or not explain:
            items.append({"kind": "search", "query": query})
        elif roll == 2:
            if transfers_seen and rnd.random() < 0.7:
                cx, arrive, depart = rnd.choice(transfers_seen)
            else:
                cx = rnd.choice(snap.complexes).id
                arrive = rnd.choice(snap.trips).id
                depart = rnd.choice(snap.trips).id
            items.append(
                {
                    "kind": "explain",
                    "query": query,
                    "expected": {"complexId": cx, "arriveTripId": arrive, "departTripId": depart},
                }
            )
        else:
            p = rnd.randrange(len(snap.platforms))
            items.append(
                {
                    "kind": "fallbackFrom",
                    "from": {
                        "complexId": snap.complexes[snap.platforms[p].complex_idx].id,
                        "platformId": snap.platforms[p].id,
                        "time": query["departAfter"],
                    },
                    "to": query["to"],
                    "exclude": [rnd.choice(snap.trips).id for _ in range(rnd.randint(0, 2))],
                }
            )
    return items


def explain_follow_ups(
    snap: TimetableSnapshot,
    rnd: random.Random,
    items: Sequence[Mapping[str, Any]],
    answers: Sequence[Any],
    limit: int,
) -> list[dict[str, Any]]:
    """Explanations of up to ``limit`` transfers that the searches in ``items`` showed
    (``answers`` are their JSON answers), each with the same query, with one transfer fewer
    allowed than the itinerary uses, starting 1 s to 10 minutes after the itinerary leaves with
    no window, with another profile, or, for a bet with a known chance, with a confidence floor
    above that chance."""
    profs = [to_json(p) for p in profiles(rnd)]
    shown: list[tuple[Mapping[str, Any], Mapping[str, Any], Mapping[str, Any]]] = []
    for item, answer in zip(items, answers, strict=True):
        if item["kind"] != "search":
            continue
        for it in (*answer["aggressive"], *answer["baseline"]):
            legs = [leg for leg in it["legs"] if leg["kind"] == "transfer"]
            shown.extend((item["query"], it, leg) for leg in legs)
    rnd.shuffle(shown)
    out: list[dict[str, Any]] = []
    for query, it, leg in shown[:limit]:
        q = dict(query)
        p_make = None if it.get("bet") is None else it["bet"]["pMake"]
        variants = ["same", "same", "fewer", "later", "profile"]
        variant = rnd.choice(variants if p_make is None else [*variants, "floor", "floor"])
        if variant == "floor" and p_make is not None:
            q["profile"] = {**q["profile"], "confidenceFloor": min(1.0, round(p_make + 0.05, 2))}
        elif variant == "fewer":
            q["maxTransfers"] = it["transfers"] - 1
        elif variant == "later":
            q["departAfter"] = it["departure"] + rnd.choice([1, 60, 600])
            q["windowS"] = 0
        elif variant == "profile":
            q["profile"] = rnd.choice(profs)
        out.append(
            {
                "kind": "explain",
                "query": q,
                "expected": {
                    "complexId": snap.complexes[leg["complexIdx"]].id,
                    "arriveTripId": snap.trips[leg["inboundTripIdx"]].id,
                    "departTripId": snap.trips[leg["onwardTripIdx"]].id,
                },
            }
        )
    return out


def overlay(snap: TimetableSnapshot, rnd: random.Random, trips: int) -> dict[str, Any]:
    """Delays, skipped stops, cancellations and platform changes on random trips."""
    codes_by_complex: dict[int, list[str]] = {}
    for p in snap.platforms:
        if p.code is not None:
            codes_by_complex.setdefault(p.complex_idx, []).append(p.code)
    updates: list[dict[str, Any]] = []
    for t in rnd.sample(range(len(snap.trips)), min(trips, len(snap.trips))):
        trip = snap.trips[t]
        if rnd.random() < 0.1:
            updates.append({"trip_id": trip.id, "cancelled": True, "stops": []})
            continue
        stops: list[dict[str, Any]] = []
        for e in range(trip.first_event, trip.first_event + trip.event_count):
            if rnd.random() < 0.5:
                continue
            stop: dict[str, Any] = {"seq": int(snap.events.seq[e])}
            if rnd.random() < 0.7:
                stop["arrival_delay_s"] = rnd.choice([0, 30, 60, 120, 300, -30])
            if rnd.random() < 0.3:
                stop["departure_delay_s"] = rnd.choice([0, 60, 180])
            if rnd.random() < 0.1:
                stop["skipped"] = True
            if rnd.random() < 0.15:
                c = snap.platforms[int(snap.events.platform_idx[e])].complex_idx
                stop["actual_platform_code"] = rnd.choice([*codes_by_complex.get(c, []), "99x"])
            stops.append(stop)
        updates.append({"trip_id": trip.id, "cancelled": False, "stops": stops})
    as_of = snap.valid_from + rnd.randint(0, 20 * 3600)
    raw = {
        "format_version": 1,
        "as_of": as_of,
        "snapshot_id": snap.id,
        "sources": [{"name": "parity", "fetched_at": as_of}],
        "trips": updates,
    }
    # Complete, as the worker writes it (every optional field present, as null).
    return RealtimeOverlay.model_validate(raw).model_dump(mode="json")
