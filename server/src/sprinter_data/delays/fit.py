"""Fit the rail ``DelayModel`` from Rijden de Treinen monthly archives (docs/risk-model.md).

One sample per *arrival* of a train at a station; cancelled stops and stops without an arrival
are skipped. ``delay_s = 60 x arrival delay in minutes``. Samples are pooled at four levels
(series+station+bucket, station+bucket, station, global); an entry is emitted only when it has
at least ``MIN_N`` samples, except ``global``, which is always emitted.

The archive is CC BY 4.0: the model's ``source`` names it, and the app must show the attribution.

Usage:
    uv run python -m sprinter_data.delays.fit [--download] [--months 3]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import polars as pl

from sprinter_contracts.delay_model import DelayEntry, DelayLevel, DelayModel
from sprinter_data.settings import REPO_ROOT

from .download import ensure_recent_months

BIN_EDGES_S: Final = [-300, -60, 0, 60, 120, 180, 240, 300, 420, 600, 900, 1800, 7200]
MIN_N: Final = 30
SOURCE_ATTRIBUTION: Final = (
    "Rijden de Treinen train archive (https://www.rijdendetreinen.nl/en/open-data/"
    "train-archive), licensed CC BY 4.0. Source: Rijden de Treinen."
)
LOCAL_TZ: Final = "Europe/Amsterdam"
# Peak windows on weekdays, local time, as [start, end) minutes after midnight.
PEAK_WINDOWS: Final = ((6 * 60 + 30, 9 * 60), (16 * 60, 18 * 60 + 30))

COLUMNS: Final = {
    "Service:Train number": "train_number",
    "Stop:Station code": "station_code",
    "Stop:Arrival time": "arrival_time",
    "Stop:Arrival delay": "arrival_delay",
    "Stop:Arrival cancelled": "arrival_cancelled",
    "Stop:Platform change": "platform_change",
}
LEVEL_KEYS: Final[dict[DelayLevel, tuple[str, ...]]] = {
    DelayLevel.SERIES_STATION_BUCKET: ("series", "station", "bucket"),
    DelayLevel.STATION_BUCKET: ("station", "bucket"),
    DelayLevel.STATION: ("station",),
    DelayLevel.GLOBAL: (),
}
PLATFORM_LEVELS: Final = frozenset({DelayLevel.STATION_BUCKET, DelayLevel.STATION})
MONTH_FILE = re.compile(r"services-(\d{4}-\d{2})\.csv(\.gz)?$")


def read_archive(path: Path) -> pl.DataFrame:
    """Read the columns we need from one archive file (gzip or plain CSV), all as strings."""
    df = pl.read_csv(path, columns=list(COLUMNS), infer_schema=False)
    return df.rename(COLUMNS)


def samples(raw: pl.DataFrame) -> pl.DataFrame:
    """One row per usable arrival: series, station, bucket, bin, platform_change."""
    k = len(BIN_EDGES_S) - 1
    planned = (
        pl.col("arrival_time")
        .str.to_datetime("%Y-%m-%dT%H:%M:%S%:z", time_zone="UTC", strict=False)
        .dt.convert_time_zone(LOCAL_TZ)
    )
    minute = pl.col("planned").dt.hour().cast(pl.Int32) * 60 + pl.col("planned").dt.minute()
    peak = pl.lit(False)
    for start, end in PEAK_WINDOWS:
        peak = peak | ((minute >= start) & (minute < end))
    # bin index = number of interior edges <= delay; this also clips values outside the range.
    bin_index = pl.sum_horizontal(
        [(pl.col("delay_s") >= edge).cast(pl.Int32) for edge in BIN_EDGES_S[1:k]]
    )
    train = pl.col("train_number").cast(pl.Int64, strict=False)
    return (
        raw.lazy()
        .filter(
            pl.col("arrival_time").is_not_null()
            & pl.col("arrival_delay").is_not_null()
            & (pl.col("arrival_cancelled").fill_null("false") != "true")
            & pl.col("station_code").is_not_null()
        )
        .with_columns(
            planned=planned,
            delay_s=pl.col("arrival_delay").cast(pl.Int64, strict=False) * 60,
            station=pl.col("station_code").str.to_lowercase(),
            series=pl.when(train.is_not_null())
            .then((train // 100 * 100).cast(pl.String))
            .otherwise(None),
            platform_change=pl.col("platform_change").fill_null("false") == "true",
        )
        .filter(pl.col("planned").is_not_null() & pl.col("delay_s").is_not_null())
        .with_columns(
            bucket=pl.when(pl.col("planned").dt.weekday() >= 6)
            .then(pl.lit("weekend"))
            .when(peak)
            .then(pl.lit("weekday-peak"))
            .otherwise(pl.lit("weekday-offpeak")),
            bin=bin_index,
        )
        .select("series", "station", "bucket", "bin", "platform_change")
        .collect()
    )


def _aggregate(df: pl.DataFrame, keys: tuple[str, ...]) -> list[dict[str, Any]]:
    k = len(BIN_EDGES_S) - 1
    aggs = [
        pl.len().alias("n"),
        pl.col("platform_change").mean().alias("p_platform_change"),
        *((pl.col("bin") == i).sum().alias(f"b{i}") for i in range(k)),
    ]
    if keys:
        frame = df.filter(pl.all_horizontal(pl.col(c).is_not_null() for c in keys))
        grouped = frame.group_by(list(keys)).agg(aggs).sort(list(keys))
    else:
        grouped = df.select(aggs)
    return grouped.to_dicts()


def fit(df: pl.DataFrame, *, min_n: int = MIN_N) -> list[DelayEntry]:
    """Pool ``samples`` into contract entries, most specific level first, sorted by key."""
    k = len(BIN_EDGES_S) - 1
    entries: list[DelayEntry] = []
    for level, keys in LEVEL_KEYS.items():
        for row in _aggregate(df, keys):
            n = int(row["n"])
            if n == 0 or (level is not DelayLevel.GLOBAL and n < min_n):
                continue
            p = row["p_platform_change"]
            entries.append(
                DelayEntry(
                    level=level,
                    series=row.get("series"),
                    station=row.get("station"),
                    bucket=row.get("bucket"),
                    n=n,
                    arrival_delay_counts=[int(row[f"b{i}"]) for i in range(k)],
                    p_platform_change=round(float(p), 4)
                    if level in PLATFORM_LEVELS and p is not None
                    else None,
                )
            )
    if not any(e.level is DelayLevel.GLOBAL for e in entries):
        entries.append(DelayEntry(level=DelayLevel.GLOBAL, n=0, arrival_delay_counts=[0] * k))
    return entries


def month_of(path: Path) -> str:
    match = MONTH_FILE.search(path.name)
    if not match:
        raise ValueError(f"{path.name}: expected services-YYYY-MM.csv[.gz]")
    return match.group(1)


def build_model(paths: Sequence[Path], *, built_at: int, min_n: int = MIN_N) -> DelayModel:
    months = sorted(month_of(p) for p in paths)
    frames = [samples(read_archive(p)) for p in sorted(paths)]
    data = pl.concat(frames) if frames else pl.DataFrame()
    return DelayModel(
        built_at=built_at,
        source=f"{SOURCE_ATTRIBUTION} Months: {', '.join(months)}.",
        months=months,
        bin_edges_s=BIN_EDGES_S,
        entries=fit(data, min_n=min_n),
    )


def write_model(model: DelayModel, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(model.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.write_text(text + "\n", encoding="utf-8")
    tmp.replace(out)


def summary(model: DelayModel) -> dict[str, Any]:
    per_level = {lvl.value: 0 for lvl in DelayLevel}
    for e in model.entries:
        per_level[e.level.value] += 1
    glob = next(e for e in model.entries if e.level is DelayLevel.GLOBAL)
    return {"months": model.months, "entries": per_level, "global_n": glob.n}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fit the rail delay model.")
    parser.add_argument("--raw", type=Path, default=REPO_ROOT / "data/raw/rdt")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "data/models/delay-model.json")
    parser.add_argument("--months", type=int, default=3)
    parser.add_argument("--download", action="store_true", help="fetch missing months first")
    parser.add_argument("--min-n", type=int, default=MIN_N)
    args = parser.parse_args(argv)

    if args.download:
        months = ensure_recent_months(args.raw, datetime.now(UTC).date(), count=args.months)
    else:
        available = sorted(
            month_of(p) for p in args.raw.glob("services-*.csv*") if MONTH_FILE.search(p.name)
        )
        months = available[-args.months :]
    paths = [
        p
        for p in args.raw.glob("services-*.csv*")
        if MONTH_FILE.search(p.name) and month_of(p) in months
    ]
    if len(paths) < args.months:
        print(
            f"error: need {args.months} months in {args.raw}, found {sorted(months)}",
            file=sys.stderr,
        )
        return 2
    model = build_model(paths, built_at=int(time.time()), min_n=args.min_n)
    write_model(model, args.out)
    print(json.dumps(summary(model)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
