"""Build a timetable snapshot from a GTFS zip, for the modes enabled in config/modes.yaml.

Steps:
1. Keep routes whose GTFS route_type belongs to an enabled mode.
2. Expand every trip into *instances*, one per service date it runs on.
3. Convert every stop time to absolute UTC epoch seconds (GTFS noon-minus-12h rule).
4. Group platform stops into station complexes (their GTFS parent stop area), then merge nearby
   stop areas of train, metro and tram into one interchange complex (``merge_interchanges``,
   decisions D11 and D31).
5. Give each complex with an NS/IFF code NS's standard change time from the official
   change-times file (``data/official/ns-change-times.csv``, decision D28), when the caller passes
   it in; every other complex gets -1 (unknown).
6. Map official change rules (transfers.txt) onto platform and trip-instance indices.
7. Hand everything to ``write_snapshot``, which validates the full contract.

Usage:
    uv run python -m sprinter_data.snapshot.build --gtfs FEED.zip --out DIR [--dates 20261214,...]
        [--change-times data/official/ns-change-times.csv]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import tempfile
import zipfile
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any

import polars as pl

from sprinter_contracts.common import Mode
from sprinter_contracts.modes import ModeConfig, load_mode_config
from sprinter_contracts.snapshot import SnapshotManifest, SnapshotSource
from sprinter_data.gtfs.reader import active_services, read_member, stream_stop_times
from sprinter_data.gtfs.timeutil import parse_service_date, service_day_origin
from sprinter_data.names import normalise
from sprinter_data.ns.change_times import IFF_CODE, ChangeTimes, load_change_times
from sprinter_data.settings import CHANGE_TIMES_FILE

from .arrow_io import MANIFEST_NAME, SnapshotError, write_snapshot

# Bump when the builder's output for the same input changes; invalidates cached snapshots.
BUILDER_VERSION = "7"
MAX_DEFAULT_DAYS = 14
# Interchange radii (decisions D11 and D31). Each must keep separating real interchanges from
# separate stops in GTFS-NL; the distances below were measured on the feed of 2026-12-11 for
# Monday 2026-12-14.
METRO_TO_RAIL_M = 250.0
"""A metro stop area joins the nearest rail stop area within this distance. Train/metro
interchanges are split up to 165 m apart (Den Haag Centraal); the nearest metro stop that is no
interchange lies 446 m from a station."""
TRAM_TO_RAIL_M = 320.0
"""A tram stop area joins the nearest rail stop area within this distance. Tram stops that serve
a station lie up to 310 m from it (Rotterdam Noord Kootsekade, Rotterdam Zuid
Varkenoordseviaduct); the next tram stops lie 349 m or more from a station."""
TRAM_TO_METRO_M = 200.0
"""A tram stop area within ``TRAM_TO_RAIL_M`` of no rail area joins the nearest metro stop area
within this distance. Tram/metro interchanges with different names lie 28-197 m apart
(Keizerstraat / Beurs); the next pair lies 217 m apart."""
SAME_NAME_M = 250.0
"""Stop areas with the same normalised name within this distance join each other."""
ATTRIBUTION = ["Timetable: GTFS-NL by OVapi, from NDOV Loket data, CC0 1.0."]
CHANGE_TIMES_ATTRIBUTION = "Change times: NS IFF via NDOV Loket, CC0 1.0."
_MODE_PRIORITY = [Mode.RAIL, Mode.METRO, Mode.TRAM, Mode.BUS, Mode.FERRY]
REPO_ROOT = Path(__file__).resolve().parents[4]
PLACEHOLDER_NAMES = frozenset({"onbekend"})
"""Stop-area names that name no place, compared without case: GTFS-NL names some RET metro stop
areas 'Onbekend' ('unknown')."""


class JoinRule(StrEnum):
    """Why one stop area joined another's complex (``merge_interchanges``)."""

    METRO_RAIL = "metro-rail"
    TRAM_RAIL = "tram-rail"
    TRAM_METRO = "tram-metro"
    SAME_NAME = "same-name"


@dataclass(frozen=True)
class AreaJoin:
    """One stop area joining another (``interchange_joins``); joins are transitive."""

    area: str
    joins: str
    rule: JoinRule
    distance_m: float
    area_name: str | None = None
    joins_name: str | None = None

    def describe(self) -> str:
        """One line for the build summary."""
        return (
            f"{self.area} ({self.area_name}) -> {self.joins} ({self.joins_name}): "
            f"{self.rule.value}, {self.distance_m:.0f} m"
        )


@dataclass(frozen=True)
class BuildReport:
    manifest: SnapshotManifest
    dropped_short_trips: int = 0
    merged_stop_areas: dict[str, list[str]] = field(default_factory=dict)
    """Complex id -> its stop areas (sorted, the complex's own included), for merged complexes."""
    area_joins: list[AreaJoin] = field(default_factory=list)
    """Every join that merged stop areas, sorted by area and the area it joins."""
    renamed_stop_areas: dict[str, str] = field(default_factory=dict)
    """Stop areas with a placeholder name, and the name their stops gave them."""
    skipped_transfer_rows: dict[str, int] = field(default_factory=dict)
    with_change_time: int = 0
    """Complexes that got NS's standard change time from the change-times file."""
    without_change_time: list[str] = field(default_factory=list)
    """IFF codes of complexes the change-times file has no time for (sorted)."""


def file_sha256(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(16 * 1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def _feed_dates(zf: zipfile.ZipFile) -> list[date]:
    """All dates with an added service (calendar_dates) or a calendar range; must be short."""
    found: set[date] = set()
    names = set(zf.namelist())
    if "calendar_dates.txt" in names:
        cd = read_member(zf, "calendar_dates.txt").filter(pl.col("exception_type") == "1")
        found.update(parse_service_date(d) for d in cd["date"].unique().to_list())
    if "calendar.txt" in names:
        for row in read_member(zf, "calendar.txt").iter_rows(named=True):
            start, end = parse_service_date(row["start_date"]), parse_service_date(row["end_date"])
            if (end - start).days > MAX_DEFAULT_DAYS:
                found.update([start, end])  # forces the "too long" error below
                continue
            found.update(date.fromordinal(o) for o in range(start.toordinal(), end.toordinal() + 1))
    if not found:
        raise SnapshotError("feed has no service dates")
    if (max(found) - min(found)).days >= MAX_DEFAULT_DAYS:
        raise SnapshotError(
            f"feed spans {min(found)}..{max(found)}; pass explicit --dates for long feeds"
        )
    return sorted(found)


def _distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Equirectangular distance; accurate to well under 1 m at interchange scale."""
    dx = (lon2 - lon1) * 111_320.0 * math.cos(math.radians((lat1 + lat2) / 2))
    dy = (lat2 - lat1) * 110_540.0
    return math.hypot(dx, dy)


def is_placeholder_name(name: str | None) -> bool:
    return name is None or name.strip().casefold() in PLACEHOLDER_NAMES or not name.strip()


def name_from_stops(stop_names: list[str | None]) -> str | None:
    """A name for a stop area whose own name names no place, from its stops' names, which
    GTFS-NL writes as 'town, stop'. The stop's name when it starts with the town ('Maassluis,
    Maassluis Centrum' -> 'Maassluis Centrum'), otherwise the town and the stop's name
    ('Maassluis, Steendijkpolder' -> 'Maassluis Steendijkpolder'); a name without a town as it
    is. None when the stops have different names, or none that names a place."""
    names = {n.strip() for n in stop_names if n is not None and n.strip()}
    if len(names) != 1:
        return None
    (full,) = names
    town, comma, stop = (part.strip() for part in full.partition(","))
    if not comma or not stop:
        name = full
    elif not town or stop.casefold().startswith(town.casefold()):
        name = stop
    else:
        name = f"{town} {stop}"
    return None if is_placeholder_name(name) else name


def _mode_rank(mode: str) -> int:
    """Position of a mode in ``_MODE_PRIORITY`` (rail first); unknown modes come last."""
    for i, m in enumerate(_MODE_PRIORITY):
        if m.value == mode:
            return i
    return len(_MODE_PRIORITY)


def area_mode(platform_modes: list[str]) -> str:
    """A stop area's mode from its platforms' modes: rail if any platform is rail, else metro
    if any is metro, else tram (and so on along ``_MODE_PRIORITY``)."""
    if not platform_modes:
        raise SnapshotError("a stop area without platforms has no mode")
    return min(platform_modes, key=_mode_rank)


def interchange_joins(areas: list[dict[str, Any]]) -> list[AreaJoin]:
    """Which stop areas join which (decisions D11 and D31). ``areas`` rows need: stop_id,
    stop_name, lat, lon, mode (``area_mode``).

    - A metro area joins the nearest rail area within ``METRO_TO_RAIL_M``.
    - A tram area joins the nearest rail area within ``TRAM_TO_RAIL_M``; one that joins no rail
      area joins the nearest metro area within ``TRAM_TO_METRO_M``.
    - Areas with the same normalised name within ``SAME_NAME_M`` join each other.

    Areas of other modes join only by name. The nearest area is the one with the smallest
    distance, then the smallest id. Sorted by area, then the area it joins."""

    def dist(a: dict[str, Any], b: dict[str, Any]) -> float:
        return _distance_m(a["lat"], a["lon"], b["lat"], b["lon"])

    def nearest(a: dict[str, Any], among: list[dict[str, Any]]) -> tuple[dict[str, Any], float]:
        best = min(among, key=lambda b: (dist(a, b), b["stop_id"]))
        return best, dist(a, best)

    def join(a: dict[str, Any], b: dict[str, Any], rule: JoinRule, d: float) -> AreaJoin:
        return AreaJoin(a["stop_id"], b["stop_id"], rule, d, a["stop_name"], b["stop_name"])

    by_mode: dict[str, list[dict[str, Any]]] = {}
    for a in areas:
        by_mode.setdefault(a["mode"], []).append(a)
    rail = by_mode.get(Mode.RAIL.value, [])
    metro = by_mode.get(Mode.METRO.value, [])
    # (mode of the joining area, the areas it may join, radius, rule); the first that applies
    # wins, so a tram area joins a metro area only when no rail area is near enough.
    rules = [
        (Mode.METRO.value, rail, METRO_TO_RAIL_M, JoinRule.METRO_RAIL),
        (Mode.TRAM.value, rail, TRAM_TO_RAIL_M, JoinRule.TRAM_RAIL),
        (Mode.TRAM.value, metro, TRAM_TO_METRO_M, JoinRule.TRAM_METRO),
    ]
    joins: list[AreaJoin] = []
    for a in areas:
        for mode, among, radius, rule in rules:
            if a["mode"] != mode or not among:
                continue
            b, d = nearest(a, among)
            if d <= radius:
                joins.append(join(a, b, rule, d))
                break
    by_name: dict[str, list[dict[str, Any]]] = {}
    for a in areas:
        by_name.setdefault(normalise(a["stop_name"]), []).append(a)
    for group in by_name.values():
        for i, a in enumerate(group):
            for b in group[i + 1 :]:
                d = dist(a, b)
                if d <= SAME_NAME_M:
                    joins.append(join(a, b, JoinRule.SAME_NAME, d))
    return sorted(joins, key=lambda j: (j.area, j.joins, j.rule))


def merge_interchanges(
    areas: list[dict[str, Any]], joins: list[AreaJoin] | None = None
) -> dict[str, str]:
    """Map each stop area id to the id of the interchange complex it belongs to.

    ``areas`` rows need: stop_id, stop_name, lat, lon, mode (``area_mode``), iff (str | None).
    Areas join by ``joins`` (default: ``interchange_joins(areas)``), transitively. The
    representative, whose id and name the complex takes, is the area with an NS code, else the
    first by mode (rail, metro, tram), each time the one with the smallest id, so an area of a
    later mode never takes over a complex.
    """
    parent = {a["stop_id"]: a["stop_id"] for a in areas}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for j in interchange_joins(areas) if joins is None else joins:
        parent[find(j.area)] = find(j.joins)

    members: dict[str, list[dict[str, Any]]] = {}
    for a in areas:
        members.setdefault(find(a["stop_id"]), []).append(a)
    result: dict[str, str] = {}
    for group in members.values():
        rep = min(group, key=lambda a: (a["iff"] is None, _mode_rank(a["mode"]), a["stop_id"]))
        for a in group:
            result[a["stop_id"]] = rep["stop_id"]
    return result


def _seconds(column: str) -> pl.Expr:
    """'HH:MM:SS' (hours may exceed 23) -> seconds since the service-day origin."""
    parts = pl.col(column).str.strip_chars().str.split(":")
    return (
        parts.list.get(0).cast(pl.Int64) * 3600
        + parts.list.get(1).cast(pl.Int64) * 60
        + parts.list.get(2, null_on_oob=True).fill_null("0").cast(pl.Int64)
    )


def _pick_mode(modes: list[str]) -> str:
    for m in _MODE_PRIORITY:
        if m.value in modes:
            return m.value
    raise SnapshotError(f"platform served by unknown modes {modes}")  # pragma: no cover


def build_snapshot(
    source: Path,
    out_dir: Path,
    *,
    modes: ModeConfig,
    dates: list[date] | None = None,
    snapshot_id: str | None = None,
    created_at: int | None = None,
    workdir: Path | None = None,
    change_times: ChangeTimes | None = None,
) -> BuildReport:
    """Build and write a snapshot. Raises SnapshotError on anything the engine can't trust.

    ``change_times`` (``load_change_times``) gives complexes their NS standard change time by
    IFF code; without it every complex's ``standard_change_s`` is -1 and the manifest does not
    credit the change-times source."""
    route_modes = {str(t): m.value for t, m in modes.enabled_route_types().items()}
    with zipfile.ZipFile(source) as zf, tempfile.TemporaryDirectory(dir=workdir) as tmp:
        names = set(zf.namelist())
        if dates is None:
            dates = _feed_dates(zf)
        dates = sorted(set(dates))
        origins = {d.strftime("%Y%m%d"): service_day_origin(d) for d in dates}

        routes = (
            read_member(zf, "routes.txt")
            .filter(pl.col("route_type").is_in(list(route_modes)))
            .with_columns(pl.col("route_type").replace_strict(route_modes).alias("mode"))
        )
        services = active_services(zf, dates)
        trips = (
            read_member(zf, "trips.txt")
            .join(routes.select("route_id", "mode"), on="route_id", how="inner")
            .join(services, on="service_id", how="inner")
            .with_columns((pl.col("trip_id") + "@" + pl.col("date")).alias("instance_id"))
        )
        if trips.is_empty():
            raise SnapshotError("no trips of enabled modes run on the selected dates")

        st = stream_stop_times(zf, trips["trip_id"].unique(), Path(tmp))
        stops = read_member(zf, "stops.txt")
        transfers = read_member(zf, "transfers.txt") if "transfers.txt" in names else None
        feed_version = None
        if "feed_info.txt" in names:
            info = read_member(zf, "feed_info.txt")
            if "feed_version" in info.columns and info.height:
                feed_version = info["feed_version"][0]

    # ---- stop events with absolute times ------------------------------------------------
    st = st.with_columns(
        pl.coalesce("arrival_time", "departure_time").alias("arrival_time"),
        pl.coalesce("departure_time", "arrival_time").alias("departure_time"),
    )
    if st["arrival_time"].null_count():
        raise SnapshotError("stop_times without any time (interpolation is not supported)")
    for col in ("pickup_type", "drop_off_type"):
        if col not in st.columns:
            st = st.with_columns(pl.lit("0").alias(col))
    events = (
        st.join(trips.select("trip_id", "date", "instance_id"), on="trip_id", how="inner")
        .with_columns(
            pl.col("stop_sequence").cast(pl.Int32).alias("seq"),
            pl.col("date").replace_strict(origins, return_dtype=pl.Int64).alias("origin"),
            pl.col("pickup_type").fill_null("0").cast(pl.UInt8).alias("pickup"),
            pl.col("drop_off_type").fill_null("0").cast(pl.UInt8).alias("drop_off"),
        )
        .with_columns(
            (pl.col("origin") + _seconds("arrival_time")).alias("arrival"),
            (pl.col("origin") + _seconds("departure_time")).alias("departure"),
        )
    )

    # Trips that keep fewer than 2 stops cannot be ridden; drop them (and report it).
    counts = events.group_by("instance_id").len()
    short = counts.filter(pl.col("len") < 2)["instance_id"]
    events = events.filter(~pl.col("instance_id").is_in(short.implode()))
    trips = trips.filter(~pl.col("instance_id").is_in(short.implode()))

    # ---- complexes and platforms ----------------------------------------------------------
    used = events.select("stop_id").unique()
    platform_stops = stops.join(used, on="stop_id", how="semi")
    parents = stops.filter(pl.col("location_type") == "1").select("stop_id")
    platform_stops = platform_stops.with_columns(
        pl.when(pl.col("parent_station").is_in(parents["stop_id"].implode()))
        .then(pl.col("parent_station"))
        .otherwise(pl.col("stop_id"))
        .alias("complex_id")
    )
    platform_modes = (
        events.join(trips.select("instance_id", "mode").unique(), on="instance_id")
        .group_by("stop_id")
        .agg(pl.col("mode").unique())
    )
    platform_stops = platform_stops.join(platform_modes, on="stop_id").with_columns(
        pl.col("mode").map_elements(_pick_mode, return_dtype=pl.String)
    )

    area_ids = platform_stops["complex_id"].unique().sort()
    area_rows = (
        stops.filter(pl.col("stop_id").is_in(area_ids.implode()))
        .join(
            platform_stops.group_by("complex_id")
            .agg(pl.col("mode").unique())
            .with_columns(
                pl.col("mode").map_elements(lambda ms: area_mode(list(ms)), return_dtype=pl.String)
            ),
            left_on="stop_id",
            right_on="complex_id",
        )
        .with_columns(
            pl.col("stop_lat").cast(pl.Float64).alias("lat"),
            pl.col("stop_lon").cast(pl.Float64).alias("lon"),
            pl.when(
                (pl.col("mode") == Mode.RAIL.value)
                & pl.col("stop_code").str.contains(IFF_CODE.pattern)
            )
            .then(pl.col("stop_code"))
            .otherwise(None)
            .alias("iff"),
        )
        .sort("stop_id")  # joins do not preserve order: sort last
    )
    # Stop areas named 'Onbekend' take their stops' name, before areas are merged by name.
    stop_names: dict[str, list[str | None]] = dict(
        platform_stops.group_by("complex_id").agg(pl.col("stop_name")).iter_rows()
    )
    renamed: dict[str, str] = {}
    for stop_id, area_name in area_rows.select("stop_id", "stop_name").iter_rows():
        if is_placeholder_name(area_name):
            better = name_from_stops(stop_names.get(stop_id, []))
            if better is not None:
                renamed[stop_id] = better
    if renamed:
        area_rows = area_rows.with_columns(
            pl.Series(
                "stop_name",
                [
                    renamed.get(stop_id, name)
                    for stop_id, name in area_rows.select("stop_id", "stop_name").iter_rows()
                ],
                dtype=pl.String,
            )
        )
    area_dicts = area_rows.to_dicts()
    joins = interchange_joins(area_dicts)
    area_to_complex = merge_interchanges(area_dicts, joins)
    merged: dict[str, list[str]] = {}
    for area, rep in area_to_complex.items():
        if area != rep:
            merged.setdefault(rep, [rep]).append(area)
    platform_stops = platform_stops.with_columns(
        pl.col("complex_id").replace_strict(area_to_complex, return_dtype=pl.String)
    )
    complex_rows = area_rows.filter(
        pl.col("stop_id").is_in(sorted(set(area_to_complex.values())))
    ).sort("stop_id")
    complex_idx = {cid: i for i, cid in enumerate(complex_rows["stop_id"].to_list())}
    # Other names: the merged stop areas whose name differs from their complex's name.
    area_names: dict[str, str | None] = dict(area_rows.select("stop_id", "stop_name").iter_rows())
    other_names: set[tuple[int, str]] = set()
    for area, rep in area_to_complex.items():
        name = (area_names.get(area) or "").strip()
        own = (area_names.get(rep) or "").strip()
        if area != rep and not is_placeholder_name(name) and normalise(name) != normalise(own):
            other_names.add((complex_idx[rep], name))
    iff_codes: list[str | None] = complex_rows["iff"].to_list()
    official = change_times.seconds_by_code() if change_times is not None else {}
    standard_change_s = [official.get(code, -1) if code else -1 for code in iff_codes]
    platform_stops = platform_stops.sort("stop_id")
    platform_idx = {pid: i for i, pid in enumerate(platform_stops["stop_id"].to_list())}

    # ---- routes and trip instances ---------------------------------------------------------
    routes = routes.join(trips.select("route_id").unique(), on="route_id", how="semi").sort(
        "route_id"
    )
    route_idx = {rid: i for i, rid in enumerate(routes["route_id"].to_list())}
    trips = trips.sort("instance_id").with_row_index("trip_idx")
    trip_idx = {tid: i for i, tid in enumerate(trips["instance_id"].to_list())}

    events = (
        events.with_columns(
            pl.col("instance_id").replace_strict(trip_idx, return_dtype=pl.Int32).alias("trip_idx"),
            pl.col("stop_id")
            .replace_strict(platform_idx, return_dtype=pl.Int32)
            .alias("platform_idx"),
        )
        .sort(["trip_idx", "seq"])
        .with_row_index("row")
    )
    spans = events.group_by("trip_idx").agg(
        pl.col("row").min().alias("first_event"), pl.len().alias("event_count")
    )
    trips = trips.join(spans, on="trip_idx").sort("trip_idx")

    def opt(df: pl.DataFrame, col: str) -> list[Any]:
        return df[col].to_list() if col in df.columns else [None] * df.height

    columns: dict[str, dict[str, list[Any]]] = {
        "complexes": {
            "complex_id": complex_rows["stop_id"].to_list(),
            "name": complex_rows["stop_name"].to_list(),
            "lat": complex_rows["lat"].to_list(),
            "lon": complex_rows["lon"].to_list(),
            "iff_code": iff_codes,
            "standard_change_s": standard_change_s,
        },
        "complex_names": {
            "complex_idx": [i for i, _ in sorted(other_names)],
            "name": [n for _, n in sorted(other_names)],
        },
        "platforms": {
            "platform_id": platform_stops["stop_id"].to_list(),
            "complex_idx": [complex_idx[c] for c in platform_stops["complex_id"].to_list()],
            "code": opt(platform_stops, "platform_code"),
            "mode": platform_stops["mode"].to_list(),
            "lat": platform_stops["stop_lat"].cast(pl.Float64).to_list(),
            "lon": platform_stops["stop_lon"].cast(pl.Float64).to_list(),
        },
        "routes": {
            "route_id": routes["route_id"].to_list(),
            "agency_id": opt(routes, "agency_id"),
            "short_name": opt(routes, "route_short_name"),
            "long_name": opt(routes, "route_long_name"),
            "mode": routes["mode"].to_list(),
        },
        "trips": {
            "trip_id": trips["instance_id"].to_list(),
            "gtfs_trip_id": trips["trip_id"].to_list(),
            "route_idx": [route_idx[r] for r in trips["route_id"].to_list()],
            "service_date": trips["date"].to_list(),
            "train_number": [
                num if mode == "rail" else None
                for num, mode in zip(opt(trips, "trip_short_name"), trips["mode"], strict=True)
            ],
            "realtime_trip_id": opt(trips, "realtime_trip_id"),
            "headsign": opt(trips, "trip_headsign"),
            "product": opt(trips, "trip_long_name"),
            "first_event": trips["first_event"].to_list(),
            "event_count": trips["event_count"].to_list(),
        },
        "stop_events": {
            "trip_idx": events["trip_idx"].to_list(),
            "seq": events["seq"].to_list(),
            "platform_idx": events["platform_idx"].to_list(),
            "arrival": events["arrival"].to_list(),
            "departure": events["departure"].to_list(),
            "pickup": events["pickup"].to_list(),
            "drop_off": events["drop_off"].to_list(),
        },
    }
    rules, skipped = _change_rules(transfers, trips, platform_idx)
    columns["change_rules"] = rules

    service_dates = sorted(origins)
    manifest = write_snapshot(
        out_dir,
        snapshot_id=snapshot_id
        or f"{feed_version or source.stem}-{service_dates[0]}-{service_dates[-1]}",
        created_at=created_at if created_at is not None else min(origins.values()),
        service_dates=service_dates,
        valid_from=int(events["arrival"].min()),  # type: ignore[arg-type]
        valid_to=int(events["departure"].max()),  # type: ignore[arg-type]
        source=SnapshotSource(
            name=source.name, sha256=file_sha256(source), feed_version=feed_version
        ),
        modes=modes,
        attribution=[*ATTRIBUTION, *([CHANGE_TIMES_ATTRIBUTION] if change_times else [])],
        columns=columns,
    )
    return BuildReport(
        manifest=manifest,
        dropped_short_trips=short.len(),
        merged_stop_areas={k: sorted(v) for k, v in sorted(merged.items())},
        area_joins=joins,
        renamed_stop_areas=dict(sorted(renamed.items())),
        skipped_transfer_rows=skipped,
        with_change_time=sum(1 for s in standard_change_s if s >= 0),
        without_change_time=sorted(
            code
            for code, s in zip(iff_codes, standard_change_s, strict=True)
            if code is not None and s < 0
        ),
    )


def _change_rules(
    transfers: pl.DataFrame | None, trips: pl.DataFrame, platform_idx: dict[str, int]
) -> tuple[dict[str, list[Any]], dict[str, int]]:
    """Map transfers.txt onto platform indices and same-date trip instances."""
    out: dict[str, list[Any]] = {
        k: []
        for k in (
            "from_platform_idx", "to_platform_idx", "from_trip_idx", "to_trip_idx",
            "transfer_type", "min_transfer_time_s",
        )
    }  # fmt: skip
    skipped: dict[str, int] = {}
    if transfers is None or transfers.is_empty():
        return out, skipped
    for col in ("from_trip_id", "to_trip_id", "from_route_id", "to_route_id", "min_transfer_time"):
        if col not in transfers.columns:
            transfers = transfers.with_columns(pl.lit(None, dtype=pl.String).alias(col))

    known = set(platform_idx)
    at_platforms = transfers.filter(
        pl.col("from_stop_id").is_in(list(known)) & pl.col("to_stop_id").is_in(list(known))
    )
    if transfers.height - at_platforms.height:
        skipped["stop_not_a_snapshot_platform"] = transfers.height - at_platforms.height
    # Route-level rules (route ids, no trip ids) are skipped and counted. Filter with the
    # predicate, not an anti-join: joins never match null keys, and these rows are full of nulls.
    is_route_level = (
        (pl.col("from_route_id").is_not_null() | pl.col("to_route_id").is_not_null())
        & pl.col("from_trip_id").is_null()
        & pl.col("to_trip_id").is_null()
    )
    n_route_level = at_platforms.filter(is_route_level).height
    if n_route_level:
        skipped["route_level_unsupported"] = n_route_level
    rows = at_platforms.filter(~is_route_level)

    inst = trips.select(pl.col("trip_id").alias("gtfs"), "date", pl.col("trip_idx").cast(pl.Int32))
    frm = inst.rename({"gtfs": "from_trip_id", "trip_idx": "from_trip_idx"})
    to = inst.rename({"gtfs": "to_trip_id", "trip_idx": "to_trip_idx"})
    generic = rows.filter(pl.col("from_trip_id").is_null() & pl.col("to_trip_id").is_null())
    generic = generic.with_columns(
        pl.lit(-1, pl.Int32).alias("from_trip_idx"), pl.lit(-1, pl.Int32).alias("to_trip_idx")
    )
    both = rows.filter(pl.col("from_trip_id").is_not_null() & pl.col("to_trip_id").is_not_null())
    both = both.join(frm, on="from_trip_id").join(to, on=["to_trip_id", "date"])
    only_from = rows.filter(pl.col("from_trip_id").is_not_null() & pl.col("to_trip_id").is_null())
    only_from = only_from.join(frm, on="from_trip_id").with_columns(
        pl.lit(-1, pl.Int32).alias("to_trip_idx")
    )
    only_to = rows.filter(pl.col("from_trip_id").is_null() & pl.col("to_trip_id").is_not_null())
    only_to = only_to.join(to, on="to_trip_id").with_columns(
        pl.lit(-1, pl.Int32).alias("from_trip_idx")
    )
    cols = [
        "from_stop_id", "to_stop_id", "from_trip_idx", "to_trip_idx", "transfer_type",
        "min_transfer_time",
    ]  # fmt: skip
    mapped = (
        pl.concat([df.select(cols) for df in (generic, both, only_from, only_to)])
        .with_columns(
            pl.col("from_stop_id").replace_strict(platform_idx, return_dtype=pl.Int32),
            pl.col("to_stop_id").replace_strict(platform_idx, return_dtype=pl.Int32),
            pl.col("transfer_type").fill_null("0").cast(pl.UInt8),
            pl.col("min_transfer_time").replace("", None).fill_null("-1").cast(pl.Int32),
        )
        .unique()
        .sort(["from_stop_id", "to_stop_id", "from_trip_idx", "to_trip_idx"])
    )
    out["from_platform_idx"] = mapped["from_stop_id"].to_list()
    out["to_platform_idx"] = mapped["to_stop_id"].to_list()
    out["from_trip_idx"] = mapped["from_trip_idx"].to_list()
    out["to_trip_idx"] = mapped["to_trip_idx"].to_list()
    out["transfer_type"] = mapped["transfer_type"].to_list()
    out["min_transfer_time_s"] = mapped["min_transfer_time"].to_list()
    return out, skipped


def ensure_snapshot(
    gtfs_zip: Path,
    out_dir: Path,
    modes: ModeConfig,
    change_times_path: Path = CHANGE_TIMES_FILE,
) -> SnapshotManifest:
    """Build the snapshot for a fixture unless an up-to-date one is already in ``out_dir``.

    The official change times are an input like the feed and the modes: their sha256 is in the
    build stamp. A missing or invalid change-times file raises (ChangeTimesError or OSError), so
    tests and ``make verify`` never run on a timetable without them."""
    change_times = load_change_times(change_times_path)
    stamp = out_dir / "build-stamp.json"
    want = {
        "builder_version": BUILDER_VERSION,
        "source_sha256": file_sha256(gtfs_zip),
        "modes_sha256": hashlib.sha256(modes.model_dump_json().encode()).hexdigest(),
        "change_times_sha256": change_times.sha256,
    }
    if stamp.exists() and json.loads(stamp.read_text(encoding="utf-8")) == want:
        return SnapshotManifest.model_validate_json(
            (out_dir / MANIFEST_NAME).read_text(encoding="utf-8")
        )
    report = build_snapshot(gtfs_zip, out_dir, modes=modes, change_times=change_times)
    stamp.write_text(json.dumps(want, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report.manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a timetable snapshot from GTFS.")
    parser.add_argument("--gtfs", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dates", default=None, help="comma-separated YYYYMMDD")
    parser.add_argument("--modes", type=Path, default=REPO_ROOT / "config" / "modes.yaml")
    parser.add_argument("--workdir", type=Path, default=None)
    parser.add_argument("--change-times", type=Path, default=CHANGE_TIMES_FILE)
    args = parser.parse_args(argv)
    dates = (
        [parse_service_date(d.strip()) for d in args.dates.split(",") if d.strip()]
        if args.dates
        else None
    )
    report = build_snapshot(
        args.gtfs,
        args.out,
        modes=load_mode_config(args.modes),
        dates=dates,
        workdir=args.workdir,
        change_times=load_change_times(args.change_times),
    )
    rows = {f.table: f.rows for f in report.manifest.files}
    summary = {
        "snapshot_id": report.manifest.snapshot_id,
        "rows": rows,
        "dropped_short_trips": report.dropped_short_trips,
        "merged_stop_areas": len(report.merged_stop_areas),
        "area_joins": [j.describe() for j in report.area_joins],
        "renamed_stop_areas": report.renamed_stop_areas,
        "skipped_transfer_rows": report.skipped_transfer_rows,
        "complexes_with_change_time": report.with_change_time,
        "iff_codes_without_change_time": report.without_change_time,
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
