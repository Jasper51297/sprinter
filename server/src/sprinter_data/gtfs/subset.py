"""Cut a small, deterministic GTFS subset (selected modes x service dates) from a full feed.

Used to produce the frozen timetable fixtures that the golden/negative test sets are pinned to.
The national GTFS-NL feed is ~280 MB zipped (stop_times.txt alone is >1 GB), far too big to commit;
a rail+metro subset for two service days is a few MB.

Design notes:
- Every column is read as a string. GTFS ids and platform codes are strings ("5a", "1-2"), and
  stop times can exceed 24:00:00, so nothing may be coerced to numbers or clock times here.
- Output is normalised to calendar_dates.txt only (one row per active date), whatever the input
  used, so a fixture's validity is exactly its selected dates.
- shapes.txt (ODbL) and ticketing_* (CC-BY-NC-ND) are deliberately dropped: the snapshot does not
  need them, and dropping them keeps the fixture under the feed's CC0 licence.
- Output bytes are deterministic (sorted rows, fixed zip timestamps), so re-running on the same
  source produces an identical file and fixture diffs stay meaningful.

- Boxes (``--box``) narrow the routes of some route types (``--box-route-types``): such a
  route is kept only when one of its trips on the selected dates stops inside a box. Routes of
  the other selected types are kept whole.

Usage:
    uv run python -m sprinter_data.gtfs.subset --source FEED.zip --out-dir DIR \
        --dates 20261211,20261212 --route-types 1,2
    uv run python -m sprinter_data.gtfs.subset --source FEED.zip --out-dir DIR \
        --dates 20261214,20261215 --route-types 0,1,2,3 --box-route-types 3 \
        --box 52.00,5.00,52.12,5.27 --box 51.87,4.42,51.95,4.57
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import tempfile
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import polars as pl

from .reader import active_services, read_member, stream_stop_times
from .timeutil import parse_service_date

# Files never copied into a subset (licence or size reasons, see module docstring).
EXCLUDED_MEMBERS = frozenset(
    {"shapes.txt", "ticketing_identifiers.txt", "ticketing_deep_links.txt"}
)
_FIXED_ZIP_TIME = (1980, 1, 1, 0, 0, 0)


@dataclass(frozen=True)
class Box:
    """A latitude/longitude rectangle (WGS84 degrees), edges included."""

    south: float
    west: float
    north: float
    east: float

    def __post_init__(self) -> None:
        values = (self.south, self.west, self.north, self.east)
        if not all(math.isfinite(v) for v in values):
            raise ValueError(f"box {values} has a value that is not a finite number")
        if not (-90 <= self.south <= self.north <= 90 and -180 <= self.west <= self.east <= 180):
            raise ValueError(f"box {values} is not south,west,north,east in degrees")

    @classmethod
    def parse(cls, text: str) -> Box:
        """``"south,west,north,east"``, e.g. ``"52.00,5.00,52.12,5.27"``."""
        parts = [p.strip() for p in text.split(",")]
        try:
            numbers = [float(p) for p in parts]
        except ValueError:
            numbers = []
        if len(numbers) != 4:
            raise ValueError(f"box {text!r} needs four numbers: south,west,north,east")
        return cls(*numbers)

    def contains(self) -> pl.Expr:
        """Whether a stop (columns ``stop_lat``, ``stop_lon`` as strings) lies inside."""
        lat = pl.col("stop_lat").cast(pl.Float64, strict=False)
        lon = pl.col("stop_lon").cast(pl.Float64, strict=False)
        return lat.is_between(self.south, self.north) & lon.is_between(self.west, self.east)

    def as_list(self) -> list[float]:
        return [self.south, self.west, self.north, self.east]


@dataclass(frozen=True)
class SubsetReport:
    """What a subset run produced; written next to the fixture as provenance.json."""

    source_name: str
    source_sha256: str
    feed_version: str | None
    service_dates: list[str]
    route_types: list[int]
    row_counts: dict[str, int] = field(default_factory=dict)
    boxes: list[Box] = field(default_factory=list)
    box_route_types: list[int] = field(default_factory=list)

    def to_json(self) -> str:
        data: dict[str, object] = {
            "source": self.source_name,
            "source_sha256": self.source_sha256,
            "feed_version": self.feed_version,
            "service_dates": self.service_dates,
            "route_types": self.route_types,
            "row_counts": self.row_counts,
            "excluded_files": sorted(EXCLUDED_MEMBERS),
            "licence": "CC0-1.0 (GTFS-NL via OVapi); shapes and ticketing files excluded",
        }
        if self.boxes:
            data["boxes"] = [b.as_list() for b in self.boxes]
            data["box_route_types"] = self.box_route_types
        return json.dumps(data, indent=2, sort_keys=True)


def _sorted(df: pl.DataFrame, *keys: str) -> pl.DataFrame:
    present = [k for k in keys if k in df.columns]
    return df.sort(present) if present else df


def build_subset(
    source: Path,
    dates: list[date],
    route_types: set[int],
    workdir: Path | None = None,
    boxes: Sequence[Box] = (),
    box_route_types: set[int] | None = None,
) -> tuple[dict[str, pl.DataFrame], SubsetReport]:
    """Build the subset tables in memory. Returns (filename -> table, report).

    With ``boxes``, a route whose type is in ``box_route_types`` is kept only when one of its
    trips on ``dates`` stops at a stop inside a box; routes of the other types are kept whole."""
    if not dates:
        raise ValueError("at least one service date is required")
    if not route_types:
        raise ValueError("at least one route_type is required")
    boxed = set(box_route_types or ())
    if bool(boxes) != bool(boxed):
        raise ValueError("boxes and box route types go together")
    if not boxed <= route_types:
        raise ValueError(f"box route types {sorted(boxed - route_types)} are not selected")

    sha = hashlib.sha256()
    with source.open("rb") as fh:
        for chunk in iter(lambda: fh.read(16 * 1024 * 1024), b""):
            sha.update(chunk)

    with zipfile.ZipFile(source) as zf, tempfile.TemporaryDirectory(dir=workdir) as tmp:
        names = set(zf.namelist())
        routes = read_member(zf, "routes.txt").filter(
            pl.col("route_type").is_in([str(t) for t in sorted(route_types)])
        )
        services = active_services(zf, dates)
        trips = (
            read_member(zf, "trips.txt")
            .join(routes.select("route_id"), on="route_id", how="semi")
            .join(services.select("service_id").unique(), on="service_id", how="semi")
        )
        if "shape_id" in trips.columns:
            trips = trips.with_columns(pl.lit(None, dtype=pl.String).alias("shape_id"))
        routes = routes.join(trips.select("route_id").unique(), on="route_id", how="semi")

        stop_times = stream_stop_times(zf, trips["trip_id"], Path(tmp))

        all_stops = read_member(zf, "stops.txt")
        if boxes:
            trips, stop_times = _keep_routes_in_boxes(
                routes, trips, stop_times, all_stops, boxes, boxed
            )
            routes = routes.join(trips.select("route_id").unique(), on="route_id", how="semi")
        used = all_stops.join(stop_times.select("stop_id").unique(), on="stop_id", how="semi")
        parent_ids = used["parent_station"].drop_nulls().unique()
        parents = all_stops.filter(pl.col("stop_id").is_in(parent_ids.implode()))
        stops = pl.concat([used, parents]).unique(subset="stop_id", keep="first")

        agency = read_member(zf, "agency.txt")
        if "agency_id" in routes.columns and "agency_id" in agency.columns:
            agency = agency.join(routes.select("agency_id").unique(), on="agency_id", how="semi")

        tables: dict[str, pl.DataFrame] = {
            "agency.txt": _sorted(agency, "agency_id"),
            "routes.txt": _sorted(routes, "route_id"),
            "trips.txt": _sorted(trips, "trip_id"),
            "stops.txt": _sorted(stops, "stop_id"),
            "stop_times.txt": stop_times.sort(["trip_id", pl.col("stop_sequence").cast(pl.Int64)]),
            "calendar_dates.txt": services.with_columns(pl.lit("1").alias("exception_type")).sort(
                ["service_id", "date"]
            ),
        }

        if "transfers.txt" in names:
            transfers = read_member(zf, "transfers.txt")
            keep_trips = trips["trip_id"].implode()
            keep_stops = stops["stop_id"].implode()
            for col in ("from_trip_id", "to_trip_id"):
                if col in transfers.columns:
                    transfers = transfers.filter(
                        pl.col(col).is_null() | pl.col(col).is_in(keep_trips)
                    )
            transfers = transfers.filter(
                pl.col("from_stop_id").is_in(keep_stops) & pl.col("to_stop_id").is_in(keep_stops)
            )
            tables["transfers.txt"] = _sorted(
                transfers, "from_stop_id", "to_stop_id", "from_trip_id", "to_trip_id"
            )

        feed_version: str | None = None
        if "feed_info.txt" in names:
            info = read_member(zf, "feed_info.txt")
            iso = sorted(d.strftime("%Y%m%d") for d in dates)
            info = info.with_columns(
                pl.lit(iso[0]).alias("feed_start_date"), pl.lit(iso[-1]).alias("feed_end_date")
            )
            if "feed_version" in info.columns and info.height:
                feed_version = info["feed_version"][0]
            tables["feed_info.txt"] = info

        if "licenses.txt" in names:
            lic = read_member(zf, "licenses.txt")
            excluded_tables = [m.removesuffix(".txt") for m in EXCLUDED_MEMBERS]
            tables["licenses.txt"] = lic.filter(
                pl.col("licensed_table_name").is_null()
                | ~pl.col("licensed_table_name").is_in(excluded_tables)
            )

    report = SubsetReport(
        source_name=source.name,
        source_sha256=sha.hexdigest(),
        feed_version=feed_version,
        service_dates=sorted(d.strftime("%Y%m%d") for d in dates),
        route_types=sorted(route_types),
        row_counts={name: df.height for name, df in sorted(tables.items())},
        boxes=list(boxes),
        box_route_types=sorted(boxed),
    )
    return tables, report


def _keep_routes_in_boxes(
    routes: pl.DataFrame,
    trips: pl.DataFrame,
    stop_times: pl.DataFrame,
    stops: pl.DataFrame,
    boxes: Sequence[Box],
    boxed: set[int],
) -> tuple[pl.DataFrame, pl.DataFrame]:
    """The trips and stop times left once the routes of the ``boxed`` types that stop inside no
    box are dropped (``build_subset``)."""
    inside = pl.any_horizontal([b.contains() for b in boxes])
    stops_inside = stops.filter(inside).select("stop_id")
    boxed_routes = routes.filter(pl.col("route_type").is_in([str(t) for t in sorted(boxed)]))
    reaching = (
        stop_times.select("trip_id", "stop_id")
        .join(stops_inside, on="stop_id", how="semi")
        .join(trips.select("trip_id", "route_id"), on="trip_id")
        .select("route_id")
        .unique()
    )
    dropped = boxed_routes.join(reaching, on="route_id", how="anti").select("route_id")
    trips = trips.join(dropped, on="route_id", how="anti")
    stop_times = stop_times.join(trips.select("trip_id"), on="trip_id", how="semi")
    return trips, stop_times


def write_subset_zip(tables: dict[str, pl.DataFrame], out_zip: Path) -> None:
    """Write tables as a GTFS zip with deterministic bytes."""
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w") as zf:
        for name in sorted(tables):
            buf = io.BytesIO()
            tables[name].write_csv(buf)
            info = zipfile.ZipInfo(name, date_time=_FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, buf.getvalue())


def date_range(start: date, days: int) -> list[date]:
    return [start + timedelta(days=i) for i in range(days)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, required=True, help="full GTFS zip")
    parser.add_argument("--out-dir", type=Path, required=True, help="fixture directory to write")
    parser.add_argument("--dates", required=True, help="comma-separated YYYYMMDD service dates")
    parser.add_argument("--route-types", default="1,2", help="comma-separated GTFS route_types")
    parser.add_argument("--workdir", type=Path, default=None, help="scratch dir for extraction")
    parser.add_argument(
        "--box",
        action="append",
        default=[],
        help="south,west,north,east in degrees (repeatable): keep only the routes of "
        "--box-route-types that stop inside one",
    )
    parser.add_argument(
        "--box-route-types", default="", help="comma-separated GTFS route_types the boxes narrow"
    )
    args = parser.parse_args(argv)

    dates = [parse_service_date(d.strip()) for d in args.dates.split(",") if d.strip()]
    route_types = {int(t) for t in args.route_types.split(",") if t.strip()}
    boxes = [Box.parse(b) for b in args.box]
    box_route_types = {int(t) for t in args.box_route_types.split(",") if t.strip()}
    tables, report = build_subset(
        args.source, dates, route_types, args.workdir, boxes, box_route_types
    )
    write_subset_zip(tables, args.out_dir / "gtfs.zip")
    (args.out_dir / "provenance.json").write_text(report.to_json() + "\n", encoding="utf-8")
    print(json.dumps(report.row_counts, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
