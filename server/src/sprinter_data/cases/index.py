"""Look-ups into one fixture snapshot: stations by name or code, trains at a station."""

from __future__ import annotations

import difflib
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from sprinter_contracts.snapshot import SnapshotManifest
from sprinter_data.gtfs.timeutil import epoch_to_local
from sprinter_data.names import normalise
from sprinter_data.snapshot.arrow_io import read_snapshot


class ResolveError(ValueError):
    """A case could not be resolved unambiguously. The message says what to change."""


@dataclass(frozen=True)
class StopEvent:
    """One train calling at one platform, with everything a case needs to match it."""

    row: int
    trip_idx: int
    trip_id: str
    train_number: str | None
    product: str | None
    service_date: str
    platform_idx: int
    platform_id: str
    platform_code: str | None
    arrival: int
    departure: int
    can_alight: bool
    can_board: bool
    origin_name: str
    destination_name: str

    def local(self, epoch: int) -> str:
        return epoch_to_local(epoch).strftime("%H:%M")

    def describe(self) -> str:
        train = f"{self.product or 'train'} {self.train_number or '?'}"
        return (
            f"{train} arr {self.local(self.arrival)} dep {self.local(self.departure)} "
            f"platform {self.platform_code or '-'} ({self.origin_name} -> {self.destination_name})"
        )


class FixtureIndex:
    """In-memory index over a snapshot, built once per fixture."""

    def __init__(self, snapshot_dir: Path) -> None:
        manifest, tables = read_snapshot(snapshot_dir)
        self.manifest: SnapshotManifest = manifest
        c = tables["complexes"]
        self.complex_ids: list[str] = c.column("complex_id").to_pylist()
        self.complex_names: list[str] = c.column("name").to_pylist()
        self.complex_iff: list[str | None] = c.column("iff_code").to_pylist()
        p = tables["platforms"]
        self.platform_ids: list[str] = p.column("platform_id").to_pylist()
        self.platform_complex: list[int] = p.column("complex_idx").to_pylist()
        self.platform_codes: list[str | None] = p.column("code").to_pylist()
        t = tables["trips"]
        trip_ids: list[str] = t.column("trip_id").to_pylist()
        trains: list[str | None] = t.column("train_number").to_pylist()
        products: list[str | None] = t.column("product").to_pylist()
        dates: list[str] = t.column("service_date").to_pylist()
        first: list[int] = t.column("first_event").to_pylist()
        count: list[int] = t.column("event_count").to_pylist()
        e = tables["stop_events"]
        ev_trip: list[int] = e.column("trip_idx").to_pylist()
        ev_platform: list[int] = e.column("platform_idx").to_pylist()
        arrival: list[int] = e.column("arrival").to_pylist()
        departure: list[int] = e.column("departure").to_pylist()
        pickup: list[int] = e.column("pickup").to_pylist()
        drop_off: list[int] = e.column("drop_off").to_pylist()

        def end_name(trip: int, last: bool) -> str:
            row = first[trip] + (count[trip] - 1 if last else 0)
            return self.complex_names[self.platform_complex[ev_platform[row]]]

        self.events_by_complex: dict[int, list[StopEvent]] = defaultdict(list)
        for row, (trip, plat) in enumerate(zip(ev_trip, ev_platform, strict=True)):
            self.events_by_complex[self.platform_complex[plat]].append(
                StopEvent(
                    row=row,
                    trip_idx=trip,
                    trip_id=trip_ids[trip],
                    train_number=trains[trip],
                    product=products[trip],
                    service_date=dates[trip],
                    platform_idx=plat,
                    platform_id=self.platform_ids[plat],
                    platform_code=self.platform_codes[plat],
                    arrival=arrival[row],
                    departure=departure[row],
                    can_alight=drop_off[row] != 1,
                    can_board=pickup[row] != 1,
                    origin_name=end_name(trip, last=False),
                    destination_name=end_name(trip, last=True),
                )
            )

        self._by_code: dict[str, list[int]] = defaultdict(list)
        self._by_name: dict[str, list[int]] = defaultdict(list)
        for i, (name, code) in enumerate(zip(self.complex_names, self.complex_iff, strict=True)):
            self._by_name[normalise(name)].append(i)
            if code:
                self._by_code[code.casefold()].append(i)

    @property
    def service_dates(self) -> list[str]:
        return list(self.manifest.service_dates)

    def check_date(self, day: date, fixture: str) -> str:
        sd = day.strftime("%Y%m%d")
        if sd not in self.manifest.service_dates:
            covered = ", ".join(f"{d[:4]}-{d[4:6]}-{d[6:]}" for d in self.manifest.service_dates)
            raise ResolveError(f"date {day} is not in fixture '{fixture}' (it covers {covered})")
        return sd

    def station(self, text: str) -> int:
        """Complex index for a station name or NS code. Never guesses."""
        key = normalise(text)
        hits = self._by_code.get(key) or self._by_name.get(key, [])
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            options = "; ".join(f"{self.complex_names[i]} ({self.complex_ids[i]})" for i in hits)
            raise ResolveError(f"station '{text}' is ambiguous: {options}. Use the NS code.")
        close = difflib.get_close_matches(key, list(self._by_name), n=3, cutoff=0.6)
        names = [self.complex_names[self._by_name[c][0]] for c in close]
        hint = f" Did you mean: {', '.join(names)}?" if names else ""
        raise ResolveError(f"station '{text}' not found in the timetable.{hint}")

    def calls(self, complex_idx: int, service_date: str) -> list[StopEvent]:
        return [
            ev
            for ev in self.events_by_complex.get(complex_idx, [])
            if ev.service_date == service_date
        ]
