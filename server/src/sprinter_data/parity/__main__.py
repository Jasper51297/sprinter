"""``make engine-parity``: run the TypeScript and the Python engine over the same corpus, count
every difference and print the first 50.

    python -m sprinter_data.parity [--networks N] [--items N] [--searches N]
                                   [--fixture-searches N] [--follow-ups N] [--work DIR]
                                   [--fixture DIR]

Datasets: the fixture snapshot (built by ``python -m sprinter_data.cases.resolve``, which
``make cases`` and ``make engine-parity`` run), N random networks generated here and written as
real snapshots (every eighth on the Saturday and Sunday of the October switch to winter time,
every eighth on those of the March switch to summer time), and optionally an extra snapshot from
``SPRINTER_PARITY_SNAPSHOT`` (e.g. a 5-day real snapshot; CI does not set it). ``--work`` is
deleted and recreated on every run. Exit code 1 on any difference.

The corpus of a dataset is built in two steps: the groups of ``build_corpus``, then one
follow-up group per group with explanations of the transfers its searches showed in the Python
engine's answers (``corpus.explain_follow_ups``) and of the pass-2 journeys of those searches
that a pass-1 journey matches or beats on arrival (``answer.hidden_bet_explains``). The
TypeScript engine answers all groups in one run.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sprinter_contracts.delay_model import DelayModel
from sprinter_contracts.station import StationArtefact
from sprinter_engine.snapshot import snapshot_from_tables
from sprinter_engine.types import TimetableSnapshot

from ..snapshot.arrow_io import read_snapshot
from ..verify.bench import MONDAY_0800, PAIRS
from . import corpus
from .answer import answer_group, hidden_bet_explains
from .compare import differences
from .networks import DATES, DST_DATES, QueryHint, random_network, write_network

REPO_ROOT = Path(__file__).resolve().parents[4]
WEB = REPO_ROOT / "web"
BINS = [0, 60, 120, 300, 7200]


@dataclass(frozen=True)
class Dataset:
    name: str
    snapshot_dir: Path
    stations_dir: Path | None
    delay_model: Path | None
    hints: tuple[QueryHint, ...] = ()


def load_stations(directory: Path | None) -> dict[str, StationArtefact]:
    stations: dict[str, StationArtefact] = {}
    if directory is None or not directory.exists():
        return stations
    for file in sorted(directory.glob("*.json")):
        artefact = StationArtefact.model_validate_json(file.read_text(encoding="utf-8"))
        stations[artefact.complex_id] = artefact
    return stations


def synthetic_delay_model(snap: TimetableSnapshot, rnd: random.Random) -> dict[str, Any]:
    """A small delay model in JSON form for a random network: a global entry, and station,
    station-bucket and series-station-bucket entries for about 70 % of the complexes with an
    IFF code."""

    def counts(n: int) -> list[int]:
        a = rnd.randint(0, n)
        b = rnd.randint(0, n - a)
        c = rnd.randint(0, n - a - b)
        return [a, b, c, n - a - b - c]

    entries: list[dict[str, Any]] = [
        {"level": "global", "n": 400, "arrival_delay_counts": counts(400)}
    ]
    for c in snap.complexes:
        code = (c.iff_code or "").lower()
        if not code or rnd.random() < 0.3:
            continue
        n = rnd.choice([20, 35, 200])
        entries.append(
            {
                "level": "station",
                "station": code,
                "n": n,
                "arrival_delay_counts": counts(n),
                "p_platform_change": rnd.choice([None, 0.05, 0.2]),
            }
        )
        bucket = rnd.choice(["weekday-peak", "weekday-offpeak", "weekend"])
        n2 = rnd.choice([10, 40])
        entries.append(
            {
                "level": "station_bucket",
                "station": code,
                "bucket": bucket,
                "n": n2,
                "arrival_delay_counts": counts(n2),
                "p_platform_change": rnd.choice([None, 0.3]),
            }
        )
        entries.append(
            {
                "level": "series_station_bucket",
                "series": rnd.choice(["100", "200", "300"]),
                "station": code,
                "bucket": bucket,
                "n": 50,
                "arrival_delay_counts": counts(50),
            }
        )
    return {
        "format_version": 1,
        "built_at": 0,
        "source": "parity",
        "months": [],
        "bin_edges_s": BINS,
        "entries": entries,
    }


def build_corpus(
    snap: TimetableSnapshot,
    seed: int,
    items: int,
    searches: int,
    mapped: set[str],
    hints: list[QueryHint],
) -> dict[str, Any]:
    rnd = random.Random(seed)  # noqa: S311 - test data, not security
    groups: list[dict[str, Any]] = [
        {"items": corpus.transfer_items(snap, rnd, items, mapped=mapped)}
    ]
    cal = corpus.calibration(snap, rnd, pairs=max(4, min(40, len(snap.platforms) // 4)))
    groups.append(
        {
            "calibration": cal,
            "items": corpus.transfer_items(snap, rnd, items, corpus.calibrated(snap, cal), mapped),
        }
    )
    if searches > 0:
        seen = _transfers_seen(snap)
        groups.append({"items": corpus.search_items(snap, rnd, searches, seen, hints)})
        groups.append(
            {
                "calibration": cal,
                "items": corpus.search_items(snap, rnd, searches // 2, seen, hints),
            }
        )
        groups.append(
            {
                "overlay": corpus.overlay(snap, rnd, trips=max(5, len(snap.trips) // 10)),
                "items": corpus.search_items(snap, rnd, searches // 2, seen, hints),
            }
        )
        groups.append(
            {
                "calibration": cal,
                "overlay": corpus.overlay(snap, rnd, trips=max(5, len(snap.trips) // 10)),
                "items": corpus.search_items(snap, rnd, searches // 2, seen, hints),
            }
        )
    return {"groups": groups}


def bench_hints(snap: TimetableSnapshot) -> list[QueryHint]:
    """Queries for the benchmark's station pairs (``verify.bench.PAIRS``) at six times from 06:30
    to 09:00 on Monday 14 December 2026, for the pairs and times the snapshot covers."""
    ids = {c.iff_code.lower(): c.id for c in snap.complexes if c.iff_code is not None}
    return [
        QueryHint(ids[a], ids[b], MONDAY_0800 + offset)
        for a, b in PAIRS
        if a in ids and b in ids
        for offset in (-5400, -2700, -900, 0, 1200, 3600)
        if snap.valid_from <= MONDAY_0800 + offset <= snap.valid_to
    ]


def _transfers_seen(snap: TimetableSnapshot) -> list[tuple[str, str, str]]:
    """Up to 400 (complex id, inbound trip id, onward trip id) triples, taken from the first 40
    stop events at each complex, where the onward trip leaves after the inbound trip arrives,
    by less than 15 minutes: plausible transfers for explain items."""
    at: dict[int, list[int]] = {}
    for t in snap.trips:
        for e in range(t.first_event, t.first_event + t.event_count):
            c = snap.platforms[int(snap.events.platform_idx[e])].complex_idx
            at.setdefault(c, []).append(e)
    out: list[tuple[str, str, str]] = []
    for c, evs in at.items():
        for a in evs[:40]:
            for b in evs[:40]:
                ta = int(snap.events.trip_idx[a])
                tb = int(snap.events.trip_idx[b])
                if ta != tb and 0 < snap.events.departure[b] - snap.events.arrival[a] < 900:
                    out.append((snap.complexes[c].id, snap.trips[ta].id, snap.trips[tb].id))
    return out[:400]


def run_typescript(dataset: Dataset, corpus_file: Path, out_file: Path) -> dict[str, Any]:
    args = [
        "node",
        "verify/src/parity.ts",
        "--snapshot",
        str(dataset.snapshot_dir),
        "--corpus",
        str(corpus_file),
        "--out",
        str(out_file),
    ]
    if dataset.stations_dir is not None:
        args += ["--stations", str(dataset.stations_dir)]
    if dataset.delay_model is not None:
        args += ["--delay-model", str(dataset.delay_model)]
    # Fixed argument list, no shell: the paths are ours.
    subprocess.run(args, cwd=WEB, check=True)  # noqa: S603
    result: dict[str, Any] = json.loads(out_file.read_text(encoding="utf-8"))
    return result


def check(
    dataset: Dataset, work: Path, seed: int, items: int, searches: int, follow_ups: int
) -> tuple[int, list[str]]:
    manifest, tables = read_snapshot(dataset.snapshot_dir)
    snap = snapshot_from_tables(manifest, tables)
    stations = load_stations(dataset.stations_dir)
    hints = list(dataset.hints) or bench_hints(snap)
    the_corpus = build_corpus(snap, seed, items, searches, set(stations), hints)
    delay = (
        None
        if dataset.delay_model is None or not dataset.delay_model.exists()
        else DelayModel.model_validate_json(dataset.delay_model.read_text(encoding="utf-8"))
    )

    def answer(group: dict[str, Any]) -> Any:
        # Round-trip through JSON so both sides are compared in the same representation.
        return json.loads(json.dumps(answer_group(snap, stations, delay, group)))

    groups: list[dict[str, Any]] = the_corpus["groups"]
    py = [answer(g) for g in groups]
    rnd = random.Random(50_000 + seed)  # noqa: S311 - test data, not security
    for source, answers in list(zip(groups, py, strict=True)):
        follow = corpus.explain_follow_ups(snap, rnd, source["items"], answers, follow_ups)
        follow += hidden_bet_explains(snap, stations, delay, source, follow_ups // 2)
        if follow:
            settings = {k: v for k, v in source.items() if k != "items"}
            groups.append({**settings, "items": follow})
            py.append(answer(groups[-1]))
    corpus_file = work / f"{dataset.name}.corpus.json"
    out_file = work / f"{dataset.name}.ts.json"
    corpus_file.write_text(json.dumps(the_corpus), encoding="utf-8")
    ts = run_typescript(dataset, corpus_file, out_file)
    diffs: list[str] = []
    count = 0
    for g, (ts_group, py_group) in enumerate(zip(ts["results"], py, strict=True)):
        for i, (a, b) in enumerate(zip(ts_group, py_group, strict=True)):
            count += 1
            for d in differences(a, b):
                kind = the_corpus["groups"][g]["items"][i]["kind"]
                diffs.append(f"{dataset.name} group {g} item {i} ({kind}): {d}")
    return count, diffs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--networks", type=int, default=24)
    parser.add_argument("--items", type=int, default=40, help="transfer items per group")
    parser.add_argument("--searches", type=int, default=60, help="search items per network")
    parser.add_argument("--fixture-searches", type=int, default=24)
    parser.add_argument(
        "--follow-ups",
        type=int,
        default=8,
        help="explanations of shown transfers per group (and half as many of matched journeys)",
    )
    parser.add_argument("--work", type=Path, default=REPO_ROOT / "data/runtime/parity")
    parser.add_argument(
        "--fixture", type=Path, default=REPO_ROOT / "data/runtime/snapshots/tt2027_20261214"
    )
    args = parser.parse_args(argv)
    work: Path = args.work
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    datasets = [
        Dataset(
            "fixture",
            args.fixture,
            REPO_ROOT / "data/stations",
            REPO_ROOT / "data/models/delay-model.json",
        )
    ]
    for seed in range(args.networks):
        dates = DST_DATES[0] if seed % 8 == 6 else DST_DATES[1] if seed % 8 == 7 else DATES
        net, hints = random_network(seed, dates)
        snapshot_dir, stations_dir = write_network(net, work, f"net{seed}")
        delay_file = work / f"net{seed}" / "delay-model.json"
        rnd = random.Random(10_000 + seed)  # noqa: S311 - test data, not security
        delay_file.write_text(
            json.dumps(synthetic_delay_model(net.snapshot, rnd)), encoding="utf-8"
        )
        datasets.append(Dataset(f"net{seed}", snapshot_dir, stations_dir, delay_file, tuple(hints)))
    extra = os.environ.get("SPRINTER_PARITY_SNAPSHOT")
    if extra:
        datasets.append(
            Dataset(
                "extra",
                Path(extra),
                REPO_ROOT / "data/stations",
                REPO_ROOT / "data/models/delay-model.json",
            )
        )

    started = time.perf_counter()
    total = 0
    all_diffs: list[str] = []
    for k, dataset in enumerate(datasets):
        searches = args.fixture_searches if dataset.name in ("fixture", "extra") else args.searches
        count, diffs = check(dataset, work, k, args.items, searches, args.follow_ups)
        total += count
        all_diffs.extend(diffs)
    for d in all_diffs[:50]:
        print(f"  DIFF {d}")
    print(
        f"engine parity: {total} answers over {len(datasets)} snapshots, "
        f"{len(all_diffs)} differences ({time.perf_counter() - started:.0f} s)"
    )
    return 1 if all_diffs else 0


if __name__ == "__main__":
    sys.exit(main())
