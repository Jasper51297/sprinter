"""Seeded query corpora for the parity harness (inputs in the TypeScript engine's JSON shape)."""

from __future__ import annotations

import random
from dataclasses import replace
from typing import Any

from sprinter_engine.profiles import DEFAULT_PROFILES, PROFILE_ORDER
from sprinter_engine.serialize import to_json
from sprinter_engine.types import EscalatorUse, MobilityProfile, TimetableSnapshot

_BUCKETS = ("weekday-peak", "weekday-offpeak", "weekend")


def profiles(rnd: random.Random) -> list[MobilityProfile]:
    """The four defaults with the whistle off and on, plus a few edited ones."""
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
        )
    )
    out.append(replace(DEFAULT_PROFILES["running"], flat_pace_mps=2.5, confidence_floor=0.6))
    return out


def calibrated(snap: TimetableSnapshot, cal: dict[str, Any]) -> list[tuple[int, int]]:
    """The platform pairs a calibration has entries for."""
    by_id = {p.id: i for i, p in enumerate(snap.platforms)}
    pairs = {(by_id[k.split("|")[1]], by_id[k.split("|")[2]]) for k in cal["pairs"]}
    return sorted(pairs)


def calibration(snap: TimetableSnapshot, rnd: random.Random, pairs: int) -> dict[str, Any]:
    """A calibration with per-profile α and β per platform pair and time bucket."""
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


def interesting_times(snap: TimetableSnapshot, rnd: random.Random) -> int:
    """A time near a bucket edge, on a weekday or at the weekend, in the snapshot's range."""
    base = snap.valid_from - snap.valid_from % 86400 - 3600  # about local midnight (UTC+1)
    day = rnd.choice([0, 0, 1, 5])  # Monday, Tuesday, Saturday
    edge = rnd.choice([6 * 3600 + 1800, 9 * 3600, 16 * 3600, 18 * 3600 + 1800, 24 * 3600])
    return base + day * 86400 + edge + rnd.choice([rnd.randint(-150, 20), rnd.randint(-900, 300)])


def transfer_items(
    snap: TimetableSnapshot,
    rnd: random.Random,
    count: int,
    focus: list[tuple[int, int]] | None = None,
    mapped: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Transfer estimates and risk assessments on random platform pairs; half of them on the
    ``focus`` pairs (calibrated ones) or in ``mapped`` complexes (with a station map)."""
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
