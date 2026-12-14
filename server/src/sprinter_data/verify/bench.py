"""``make bench``: the routing engine's speed on ten queries with a one-hour window and at most
four transfers (Monday 14 December 2026 08:00, the Running profile), then on five arrive-by
queries (arrive by 10:00 that day, the default three-hour window, at most four transfers) and
two long arrive-by journeys (Maastricht → Groningen, about 4 h, and Vlissingen → Delfzijl,
about 5.5 h: arrive by 18:00, the three-hour window, the Sprint profile, at most five
transfers).

    python -m sprinter_data.verify.bench [--snapshot DIR] [--samples N]

Defaults to the fixture snapshot; ``SPRINTER_BENCH_SNAPSHOT`` or ``--snapshot`` (which wins)
points it at another, e.g. a 5-day snapshot. Prints the snapshot load time, the first search
(timetable index plus numba compile), the median of N timings per query (after one untimed
search), and the median, mean and maximum of those medians, for each set.
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
import time
from pathlib import Path

from sprinter_contracts.search import DEFAULT_ARRIVE_BY_WINDOW_S
from sprinter_engine.engine import create_engine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.risk import create_risk_model
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.types import Query

from .load import load_delay_model, load_snapshot, load_station_artefacts

REPO_ROOT = Path(__file__).resolve().parents[4]
MONDAY_0800 = 1797231600  # 2026-12-14 08:00 Europe/Amsterdam
MONDAY_1000 = MONDAY_0800 + 2 * 3600
MONDAY_1800 = MONDAY_0800 + 10 * 3600
PAIRS = (
    ("sdm", "ut"),
    ("asd", "ehv"),
    ("gvc", "gn"),
    ("rtd", "asd"),
    ("ut", "mt"),
    ("amf", "rtd"),
    ("ledn", "nm"),
    ("hlm", "zl"),
    ("shl", "ah"),
    ("dt", "lw"),
)
ARRIVE_BY_PAIRS = PAIRS[:5]
LONG_PAIRS = (("mt", "gn"), ("vs", "dz"))


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - a timing tool
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--snapshot",
        type=Path,
        default=Path(
            os.environ.get(
                "SPRINTER_BENCH_SNAPSHOT",
                REPO_ROOT / "data/runtime/snapshots/tt2027_20261214",
            )
        ),
    )
    parser.add_argument("--samples", type=int, default=5)
    args = parser.parse_args(argv)

    started = time.perf_counter()
    snapshot = load_snapshot(args.snapshot)
    loaded = time.perf_counter() - started
    engine = create_engine(
        snapshot,
        create_transfer_models(snapshot, load_station_artefacts(REPO_ROOT / "data/stations")),
        create_risk_model(snapshot, load_delay_model(REPO_ROOT / "data/models/delay-model.json")),
    )
    ids = {c.iff_code.lower(): c.id for c in snapshot.complexes if c.iff_code is not None}

    def query(a: str, b: str) -> Query:
        return Query(ids[a], ids[b], MONDAY_0800, 3600, DEFAULT_PROFILES["running"], 4)

    def arrive_by(a: str, b: str, at: int = MONDAY_1000, profile: str = "running") -> Query:
        transfers = 4 if profile == "running" else 5
        return Query(
            ids[a], ids[b], None, DEFAULT_ARRIVE_BY_WINDOW_S, DEFAULT_PROFILES[profile],
            transfers, arrive_by=at,
        )  # fmt: skip

    t0 = time.perf_counter()
    engine.search(query(*PAIRS[0]))
    first = time.perf_counter() - t0
    print(f"snapshot {args.snapshot.name}: loaded in {loaded * 1000:.0f} ms")
    print(f"first query (timetable index + numba compile): {first * 1000:.0f} ms")

    def timed(queries: list[tuple[str, str, Query]]) -> None:
        medians: list[float] = []
        for a, b, q in queries:
            samples = []
            result = engine.search(q)
            for _ in range(args.samples):
                t = time.perf_counter()
                result = engine.search(q)
                samples.append((time.perf_counter() - t) * 1000)
            median = statistics.median(samples)
            medians.append(median)
            d = result.diagnostics
            print(
                f"{a:<4} → {b:<4} {median:6.1f} ms  {len(result.baseline)} baseline, "
                f"{len(result.aggressive)} aggressive, {d.runs} runs, {d.labels} labels"
            )
        print(
            f"median {statistics.median(medians):.1f} ms, mean {statistics.fmean(medians):.1f} "
            f"ms, max {max(medians):.1f} ms over {len(medians)} queries "
            f"(median of {args.samples} run(s) each)"
        )

    timed([(a, b, query(a, b)) for a, b in PAIRS])
    print("arrive by 10:00, three-hour window:")
    timed([(a, b, arrive_by(a, b)) for a, b in ARRIVE_BY_PAIRS])
    print("long journeys, arrive by 18:00, three-hour window, Sprint, five transfers:")
    timed([(a, b, arrive_by(a, b, MONDAY_1800, "sprint")) for a, b in LONG_PAIRS])
    return 0


if __name__ == "__main__":
    sys.exit(main())
