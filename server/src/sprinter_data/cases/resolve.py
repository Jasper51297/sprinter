"""Validate the hand-written golden/negative cases and resolve them against their fixtures.

Output is a ``ResolvedCaseSet`` (JSON) that both verification harnesses run (``make verify``
on the Python engine, ``make verify-ts`` on the TypeScript engine). Every problem is reported
per file, with a message that says what to change: nothing is skipped silently and nothing is
guessed. The CLI also builds the snapshot of every fixture an NS baseline recording refers to.

Usage:
    uv run python -m sprinter_data.cases.resolve [--strict]
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import ValidationError

from sprinter_contracts.cases import (
    CaseError,
    GoldenCase,
    NegativeCase,
    ResolvedCase,
    ResolvedCaseSet,
    ResolvedQuery,
    ResolvedTrainRef,
    ResolvedTransfer,
    TrainRef,
    TransferSpec,
)
from sprinter_contracts.modes import ModeConfig, load_mode_config
from sprinter_contracts.yamlio import load_yaml_file
from sprinter_data.gtfs.timeutil import gtfs_time_to_epoch
from sprinter_data.snapshot.build import ensure_snapshot

from .index import FixtureIndex, ResolveError, StopEvent

REPO_ROOT = Path(__file__).resolve().parents[4]
NEARBY_S = 15 * 60


def _platform_matches(wanted: str, actual: str | None) -> Literal["exact", "section", "no"]:
    if actual is None:
        return "no"
    w, a = wanted.casefold(), actual.casefold()
    if w == a:
        return "exact"
    # '14' on the boards may be '14a'/'14b' in the timetable (platform sections).
    if a.startswith(w) and a[len(w) :].isalpha():
        return "section"
    return "no"


def resolve_train(
    index: FixtureIndex,
    complex_idx: int,
    service_date: date,
    ref: TrainRef,
    role: Literal["arrive", "depart"],
) -> StopEvent:
    sd = service_date.strftime("%Y%m%d")
    station = index.complex_names[complex_idx]
    calls = [
        ev
        for ev in index.calls(complex_idx, sd)
        if (ev.can_alight if role == "arrive" else ev.can_board)
    ]
    target = gtfs_time_to_epoch(service_date, ref.time) if ref.time else None

    def at_time(ev: StopEvent) -> bool:
        t = ev.arrival if role == "arrive" else ev.departure
        return target is not None and target <= t < target + 60

    candidates = calls
    if ref.train is not None:
        candidates = [ev for ev in candidates if ev.train_number == ref.train]
    if target is not None:
        candidates = [ev for ev in candidates if at_time(ev)]

    what = f"{role} {'train ' + ref.train if ref.train else ''} {ref.time or ''}".split()
    label = " ".join(what)
    if not candidates:
        hint = ""
        if target is not None:
            near = [
                ev
                for ev in calls
                if abs((ev.arrival if role == "arrive" else ev.departure) - target) <= NEARBY_S
            ]
            near.sort(key=lambda ev: ev.arrival if role == "arrive" else ev.departure)
            if near:
                hint = " Nearby: " + "; ".join(ev.describe() for ev in near[:8])
            elif ref.time and int(ref.time.split(":")[0]) < 4:
                hint = " After midnight? Use e.g. 24:15 on the previous date."
        elif ref.train is not None:
            hint = f" Train {ref.train} does not {role} at {station} on {service_date}."
        raise ResolveError(f"{station}: no train matches '{label}'.{hint}")

    if ref.platform is not None:
        exact = [
            ev for ev in candidates if _platform_matches(ref.platform, ev.platform_code) == "exact"
        ]
        section = [
            ev
            for ev in candidates
            if _platform_matches(ref.platform, ev.platform_code) == "section"
        ]
        matched = exact or section
        if not matched:
            actual = "; ".join(ev.describe() for ev in candidates)
            raise ResolveError(
                f"{station}: '{label}' is not on platform {ref.platform} in the timetable: {actual}"
            )
        candidates = matched

    if len({ev.trip_id for ev in candidates}) > 1:
        options = "; ".join(ev.describe() for ev in candidates)
        raise ResolveError(
            f"{station}: '{label}' matches several trains: {options}. "
            "Add the train number or the platform."
        )
    return candidates[0]


def resolve_transfer(
    index: FixtureIndex, spec: TransferSpec, service_date: date
) -> ResolvedTransfer:
    complex_idx = index.station(spec.station)
    arrive = resolve_train(index, complex_idx, service_date, spec.arrive, "arrive")
    depart = resolve_train(index, complex_idx, service_date, spec.depart, "depart")
    if arrive.trip_id == depart.trip_id:
        raise ResolveError("arrive and depart are the same train: that is not a transfer")
    return ResolvedTransfer(
        complex_id=index.complex_ids[complex_idx],
        arrive=ResolvedTrainRef(
            trip_id=arrive.trip_id,
            train_number=arrive.train_number,
            platform_id=arrive.platform_id,
            time=arrive.arrival,
        ),
        depart=ResolvedTrainRef(
            trip_id=depart.trip_id,
            train_number=depart.train_number,
            platform_id=depart.platform_id,
            time=depart.departure,
        ),
    )


class Resolver:
    def __init__(self, fixtures_dir: Path, snapshots_dir: Path, modes: ModeConfig) -> None:
        self.fixtures_dir = fixtures_dir
        self.snapshots_dir = snapshots_dir
        self.modes = modes
        self._indexes: dict[str, FixtureIndex] = {}

    def index(self, fixture: str) -> FixtureIndex:
        if fixture not in self._indexes:
            gtfs = self.fixtures_dir / fixture / "gtfs.zip"
            if not gtfs.exists():
                available = sorted(p.name for p in self.fixtures_dir.iterdir() if p.is_dir())
                raise ResolveError(f"fixture '{fixture}' not found (available: {available})")
            out = self.snapshots_dir / fixture
            ensure_snapshot(gtfs, out, self.modes)
            self._indexes[fixture] = FixtureIndex(out)
        return self._indexes[fixture]

    def resolve_file(
        self, path: Path, kind: Literal["golden", "negative"], rel: str
    ) -> ResolvedCase:
        raw = load_yaml_file(path)
        if kind == "golden":
            golden = GoldenCase.model_validate(raw)
            index = self.index(golden.fixture)
            sd = index.check_date(golden.date, golden.fixture)
            transfer = resolve_transfer(index, golden.transfer, golden.date)
            query = ResolvedQuery(
                from_complex_id=index.complex_ids[index.station(golden.query.from_)],
                to_complex_id=index.complex_ids[index.station(golden.query.to)],
                depart_after=gtfs_time_to_epoch(golden.date, golden.query.depart_after),
                profile=golden.query.profile,
            )
            if query.depart_after > transfer.arrive.time:
                raise ResolveError(
                    "query.depart_after is later than the arrival at the transfer station"
                )
            return ResolvedCase(
                id=golden.id,
                kind="golden",
                source_file=rel,
                fixture=golden.fixture,
                service_date=sd,
                query=query,
                transfer=transfer,
                profiles=[golden.query.profile],
                observed=golden.observed,
            )
        negative = NegativeCase.model_validate(raw)
        index = self.index(negative.fixture)
        sd = index.check_date(negative.date, negative.fixture)
        return ResolvedCase(
            id=negative.id,
            kind="negative",
            source_file=rel,
            fixture=negative.fixture,
            service_date=sd,
            query=None,
            transfer=resolve_transfer(index, negative.transfer, negative.date),
            profiles=negative.profiles,
        )


def _format_validation(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"])
        parts.append(f"{loc}: {err['msg']}" if loc else err["msg"])
    return "; ".join(parts)


def resolve_all(
    data_dir: Path, fixtures_dir: Path, snapshots_dir: Path, modes: ModeConfig
) -> ResolvedCaseSet:
    resolver = Resolver(fixtures_dir, snapshots_dir, modes)
    cases: list[ResolvedCase] = []
    errors: list[CaseError] = []
    seen: dict[str, str] = {}
    kinds: tuple[Literal["golden", "negative"], ...] = ("golden", "negative")
    for kind in kinds:
        for path in sorted((data_dir / kind).glob("*.y*ml")):
            rel = f"{kind}/{path.name}"
            try:
                case = resolver.resolve_file(path, kind, rel)
            except ValidationError as exc:
                errors.append(CaseError(source_file=rel, message=_format_validation(exc)))
                continue
            except (ResolveError, ValueError) as exc:
                errors.append(CaseError(source_file=rel, message=str(exc)))
                continue
            except yaml.YAMLError as exc:
                mark = getattr(exc, "problem_mark", None)
                where = f" at line {mark.line + 1}" if mark is not None else ""
                problem = getattr(exc, "problem", None) or "unreadable YAML"
                errors.append(CaseError(source_file=rel, message=f"YAML syntax{where}: {problem}"))
                continue
            if case.id in seen:
                errors.append(
                    CaseError(
                        source_file=rel, message=f"id '{case.id}' also used in {seen[case.id]}"
                    )
                )
                continue
            if path.stem != case.id:
                errors.append(
                    CaseError(source_file=rel, message=f"file name should be '{case.id}.yaml'")
                )
                continue
            seen[case.id] = rel
            cases.append(case)
    return ResolvedCaseSet(cases=cases, errors=errors)


def ensure_recording_snapshots(
    data_dir: Path, fixtures_dir: Path, snapshots_dir: Path, modes: ModeConfig
) -> list[str]:
    """Build the snapshot of every fixture an NS baseline recording refers to."""
    fixtures: set[str] = set()
    for path in sorted((data_dir / "baseline-recordings").glob("*.json")):
        fixture = json.loads(path.read_text(encoding="utf-8")).get("fixture")
        if isinstance(fixture, str):
            fixtures.add(fixture)
    built = []
    for fixture in sorted(fixtures):
        gtfs = fixtures_dir / fixture / "gtfs.zip"
        if gtfs.exists():
            ensure_snapshot(gtfs, snapshots_dir / fixture, modes)
            built.append(fixture)
    return built


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Resolve golden/negative cases.")
    parser.add_argument("--data", type=Path, default=REPO_ROOT / "data")
    parser.add_argument("--fixtures", type=Path, default=REPO_ROOT / "data/fixtures/timetables")
    parser.add_argument("--snapshots", type=Path, default=REPO_ROOT / "data/runtime/snapshots")
    parser.add_argument("--modes", type=Path, default=REPO_ROOT / "config/modes.yaml")
    parser.add_argument(
        "--out", type=Path, default=REPO_ROOT / "data/runtime/verify/resolved-cases.json"
    )
    parser.add_argument("--strict", action="store_true", help="exit 1 if any case has an error")
    args = parser.parse_args(argv)

    modes = load_mode_config(args.modes)
    result = resolve_all(args.data, args.fixtures, args.snapshots, modes)
    ensure_recording_snapshots(args.data, args.fixtures, args.snapshots, modes)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(result.model_dump(mode="json", by_alias=True), indent=2) + "\n",
        encoding="utf-8",
    )
    golden = sum(c.kind == "golden" for c in result.cases)
    negative = len(result.cases) - golden
    print(f"cases: {golden} golden, {negative} negative resolved; {len(result.errors)} with errors")
    for err in result.errors:
        print(f"  ERROR {err.source_file}: {err.message}", file=sys.stderr)
    return 1 if (args.strict and result.errors) else 0


if __name__ == "__main__":
    raise SystemExit(main())
