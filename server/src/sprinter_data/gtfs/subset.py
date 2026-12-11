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

Usage:
    uv run python -m sprinter_data.gtfs.subset --source FEED.zip --out-dir DIR \
        --dates 20261211,20261212 --route-types 1,2
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import tempfile
import zipfile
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
class SubsetReport:
    """What a subset run produced; written next to the fixture as provenance.json."""

    source_name: str
    source_sha256: str
    feed_version: str | None
    service_dates: list[str]
    route_types: list[int]
    row_counts: dict[str, int] = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(
            {
                "source": self.source_name,
                "source_sha256": self.source_sha256,
                "feed_version": self.feed_version,
                "service_dates": self.service_dates,
                "route_types": self.route_types,
                "row_counts": self.row_counts,
                "excluded_files": sorted(EXCLUDED_MEMBERS),
                "licence": "CC0-1.0 (GTFS-NL via OVapi); shapes and ticketing files excluded",
            },
            indent=2,
            sort_keys=True,
        )


def _sorted(df: pl.DataFrame, *keys: str) -> pl.DataFrame:
    present = [k for k in keys if k in df.columns]
    return df.sort(present) if present else df


def build_subset(
    source: Path,
    dates: list[date],
    route_types: set[int],
    workdir: Path | None = None,
) -> tuple[dict[str, pl.DataFrame], SubsetReport]:
    """Build the subset tables in memory. Returns (filename -> table, report)."""
    if not dates:
        raise ValueError("at least one service date is required")
    if not route_types:
        raise ValueError("at least one route_type is required")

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
    )
    return tables, report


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
    args = parser.parse_args(argv)

    dates = [parse_service_date(d.strip()) for d in args.dates.split(",") if d.strip()]
    route_types = {int(t) for t in args.route_types.split(",") if t.strip()}
    tables, report = build_subset(args.source, dates, route_types, args.workdir)
    write_subset_zip(tables, args.out_dir / "gtfs.zip")
    (args.out_dir / "provenance.json").write_text(report.to_json() + "\n", encoding="utf-8")
    print(json.dumps(report.row_counts, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
