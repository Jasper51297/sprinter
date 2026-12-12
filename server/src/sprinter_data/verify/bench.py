"""``make bench``: the Python engine's speed on ten queries with a one-hour window and at most
four transfers (Monday 14 December 2026 08:00, the Running profile). The queries are those of
``web/verify/src/engine.bench.test.ts`` (``make bench-ts``), so the two engines' timings compare
directly.

    python -m sprinter_data.verify.bench [--snapshot DIR] [--samples N]

Defaults to the fixture snapshot; ``SPRINTER_BENCH_SNAPSHOT`` or ``--snapshot`` (which wins)
points it at another, e.g. a 5-day snapshot. Prints the snapshot load time, the first search
(timetable index plus numba compile), the median of N timings per query (after one untimed
search), and the median, mean and maximum of those medians.
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
import time
from pathlib import Path

from sprinter_engine.engine import create_engine
from sprinter_engine.profiles import DEFAULT_PROFILES
from sprinter_engine.risk import create_risk_model
from sprinter_engine.transfer import create_transfer_models
from sprinter_engine.types import Query

from .load import load_delay_model, load_snapshot, load_station_artefacts

REPO_ROOT = Path(__file__).resolve().parents[4]
MONDAY_0800 = 1797231600  # 2026-12-14 08:00 Europe/Amsterdam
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

    t0 = time.perf_counter()
    engine.search(query(*PAIRS[0]))
    first = time.perf_counter() - t0
    print(f"snapshot {args.snapshot.name}: loaded in {loaded * 1000:.0f} ms")
    print(f"first query (timetable index + numba compile): {first * 1000:.0f} ms")
    medians: list[float] = []
    for a, b in PAIRS:
        samples = []
        result = engine.search(query(a, b))
        for _ in range(args.samples):
            t = time.perf_counter()
            result = engine.search(query(a, b))
            samples.append((time.perf_counter() - t) * 1000)
        median = statistics.median(samples)
        medians.append(median)
        d = result.diagnostics
        print(
            f"{a:<4} → {b:<4} {median:6.1f} ms  {len(result.baseline)} baseline, "
            f"{len(result.aggressive)} aggressive, {d.runs} runs, {d.labels} labels"
        )
    print(
        f"median {statistics.median(medians):.1f} ms, mean {statistics.fmean(medians):.1f} ms, "
        f"max {max(medians):.1f} ms over {len(medians)} queries "
        f"(median of {args.samples} run(s) each)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
