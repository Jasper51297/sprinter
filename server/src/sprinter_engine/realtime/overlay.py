"""Apply a RealtimeOverlay to the snapshot's stop events: delays, cancellations, skipped stops
and platform changes. Pure: the snapshot is never modified; new columns are returned.

- A cancelled trip can be neither boarded nor left; nor can a skipped stop.
- Delays propagate the GTFS-realtime way: a stop without its own update inherits the last known
  delay of an earlier stop of the same trip; stops before the first update keep their planned
  times. Times stay consistent (no stop departs before it arrives, or arrives before the
  previous one departed).
- ``actual_platform_code`` moves the stop to the platform with that code in the same complex:
  the planned platform when its code matches, else the only platform of the same mode with that
  code. An unknown or ambiguous code keeps the planned platform, reported as unconfirmed.
- ``arrival_known`` marks stops whose arrival is covered by realtime.
Trip ids the snapshot does not contain are ignored.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

from sprinter_contracts.realtime import RealtimeOverlay

from ..types import F64, I32, U8, TimetableSnapshot


@dataclass(frozen=True, slots=True, eq=False)
class EffectiveEvents:
    arrival: F64
    departure: F64
    platform_idx: I32
    pickup: U8
    """Non-zero = cannot board: the planned GTFS pickup_type, set to 1 for a skipped stop or a
    cancelled trip."""
    drop_off: U8
    """Non-zero = cannot alight; set the same way as ``pickup``."""
    trip_cancelled: U8
    trip_realtime: U8
    """1 when the overlay has an update for the trip (its platforms are confirmed)."""
    platform_unresolved: U8
    arrival_known: U8


def planned_events(snapshot: TimetableSnapshot) -> EffectiveEvents:
    e = snapshot.events
    n = e.length
    return EffectiveEvents(
        arrival=e.arrival.astype(np.float64),
        departure=e.departure.astype(np.float64),
        platform_idx=e.platform_idx.astype(np.int32),
        pickup=e.pickup.astype(np.uint8),
        drop_off=e.drop_off.astype(np.uint8),
        trip_cancelled=np.zeros(len(snapshot.trips), dtype=np.uint8),
        trip_realtime=np.zeros(len(snapshot.trips), dtype=np.uint8),
        platform_unresolved=np.zeros(n, dtype=np.uint8),
        arrival_known=np.zeros(n, dtype=np.uint8),
    )


def apply_overlay(
    snapshot: TimetableSnapshot, overlay: RealtimeOverlay, trip_index: Mapping[str, int]
) -> EffectiveEvents:
    out = planned_events(snapshot)
    # complex|mode|code → platforms with that code (more than one = ambiguous).
    by_code: dict[tuple[int, str, str], list[int]] = {}
    for i, p in enumerate(snapshot.platforms):
        if p.code is not None:
            by_code.setdefault((p.complex_idx, str(p.mode), p.code), []).append(i)

    def resolve(planned_idx: int, code: str) -> int | None:
        planned = snapshot.platforms[planned_idx]
        if planned.code == code:
            return planned_idx
        candidates = by_code.get((planned.complex_idx, str(planned.mode), code), [])
        return candidates[0] if len(candidates) == 1 else None

    seq = snapshot.events.seq
    planned_arrival = snapshot.events.arrival
    planned_departure = snapshot.events.departure
    planned_platform = snapshot.events.platform_idx
    for update in overlay.trips:
        trip_idx = trip_index.get(update.trip_id)
        if trip_idx is None:
            continue
        trip = snapshot.trips[trip_idx]
        out.trip_realtime[trip_idx] = 1
        last = trip.first_event + trip.event_count
        if update.cancelled:
            out.trip_cancelled[trip_idx] = 1
            out.pickup[trip.first_event : last] = 1
            out.drop_off[trip.first_event : last] = 1
            continue
        by_seq = {s.seq: s for s in update.stops}
        delay: float = 0
        known = False
        previous_departure = -math.inf
        for ev in range(trip.first_event, last):
            stop = by_seq.get(int(seq[ev]))
            arrival_delay: float = (
                stop.arrival_delay_s
                if stop is not None and stop.arrival_delay_s is not None
                else delay
            )
            departure_delay: float = (
                stop.departure_delay_s
                if stop is not None and stop.departure_delay_s is not None
                else arrival_delay
            )
            known = known or (stop is not None and stop.arrival_delay_s is not None)
            out.arrival_known[ev] = 1 if known else 0
            known = known or (stop is not None and stop.departure_delay_s is not None)
            delay = departure_delay
            arrival = max(previous_departure, float(planned_arrival[ev]) + arrival_delay)
            departure = max(arrival, float(planned_departure[ev]) + departure_delay)
            out.arrival[ev] = arrival
            out.departure[ev] = departure
            previous_departure = departure
            if stop is not None and stop.skipped:
                out.pickup[ev] = 1
                out.drop_off[ev] = 1
            if stop is not None and stop.actual_platform_code is not None:
                actual = resolve(int(planned_platform[ev]), stop.actual_platform_code)
                if actual is None:
                    out.platform_unresolved[ev] = 1
                else:
                    out.platform_idx[ev] = actual
    return out
