"""Golden cases' observed outcomes as an outcome import file (sprinter_data.calibration.golden)."""

from __future__ import annotations

from pathlib import Path

import pytest

from sprinter_contracts.cases import ResolvedCaseSet
from sprinter_contracts.modes import load_mode_config
from sprinter_contracts.outcome import OutcomeExport
from sprinter_data.calibration import fit_calibration
from sprinter_data.calibration.golden import golden_export, main, observed_at
from sprinter_data.snapshot.build import ensure_snapshot
from sprinter_data.verify.load import load_snapshot, load_station_artefacts

REPO = Path(__file__).resolve().parents[2]
FIXTURE = "tt2027_20261214"
ARRIVE = 1797231780  # Monday 14 December 2026 08:03 Amsterdam
CASE = {
    "id": "sch-utr-via-rt",
    "kind": "golden",
    "source_file": "golden/sch-utr-via-rt.yaml",
    "fixture": FIXTURE,
    "service_date": "20261214",
    "query": {
        "from_complex_id": "stoparea:17964",
        "to_complex_id": "stoparea:17843",
        "depart_after": 1797231540,
        "profile": "running",
    },
    "transfer": {
        "complex_id": "stoparea:17894",
        "arrive": {
            "trip_id": "399207964@20261214",
            "train_number": "5015",
            "platform_id": "2993768",
            "time": ARRIVE,
        },
        "depart": {
            "trip_id": "403993358@20261214",
            "train_number": "28527",
            "platform_id": "2993758",
            "time": ARRIVE + 120,
        },
    },
    "profiles": ["running"],
    "observed": {"outcome": "just", "spare_s": 10, "on": "2026-12-07"},
}


@pytest.fixture(scope="module")
def snapshots(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("snapshots")
    ensure_snapshot(
        REPO / f"data/fixtures/timetables/{FIXTURE}/gtfs.zip",
        out / FIXTURE,
        load_mode_config(REPO / "config/modes.yaml"),
    )
    return out


def case_set(*overrides: dict[str, object]) -> ResolvedCaseSet:
    return ResolvedCaseSet.model_validate(
        {"cases": [{**CASE, **o} for o in overrides], "errors": []}
    )


def test_an_observed_golden_case_becomes_an_importable_outcome(snapshots: Path) -> None:
    cases = case_set(
        {},
        {"id": "no-observation", "observed": None},
        {"id": "other-fixture", "fixture": "tt1999_19990101"},
        {
            "id": "no-path",
            "transfer": {
                **CASE["transfer"],  # type: ignore[dict-item]
                "depart": {**CASE["transfer"]["depart"], "platform_id": "not-here"},  # type: ignore[index]
            },
        },
    )
    snapshot = load_snapshot(snapshots / FIXTURE)
    stations = load_station_artefacts(REPO / "data/stations")
    export, left_out = golden_export(cases, {FIXTURE: snapshot}, stations, ARRIVE)
    assert left_out == [
        ("other-fixture", "fixture snapshot tt1999_19990101 not loaded"),
        ("no-path", "no model path for its transfer"),
    ]
    OutcomeExport.model_validate_json(export.model_dump_json())  # what History imports
    [record] = export.records
    on_the_day = ARRIVE - 7 * 86400  # 08:03 on Monday 7 December, the day it was done
    assert record.id == "golden-sch-utr-via-rt"
    assert record.at == record.transfer.inbound_arrival == on_the_day
    assert (record.outcome, record.spare_s, record.live) == ("just", 10, None)
    assert record.predicted.available_s == 120
    b = record.predicted.breakdown
    assert b["calibration"] == 0 and b["door_lead"] == 0 and b["alight"] == 8
    assert record.predicted.needed_s == pytest.approx(sum(b.values()))

    # The fit reads it as the model does: 10 s to spare on 120 s is a slower walk than modelled.
    fit = fit_calibration(export.records, on_the_day, _NoModel())
    [seen] = fit.observations
    assert seen.observed_movement_s == pytest.approx(120 - 10 - 8)
    assert seen.movement_s == pytest.approx(b["on_platform"] + b["horizontal"] + b["vertical"])
    assert seen.bucket == "weekday-peak"


def test_without_a_date_the_case_s_own_arrival_is_used() -> None:
    [case] = case_set({"observed": {"outcome": "missed", "spare_s": -5}}).cases
    assert observed_at(case) == ARRIVE


def test_the_command_writes_the_file(snapshots: Path, tmp_path: Path) -> None:
    cases = tmp_path / "resolved.json"
    cases.write_text(case_set({}).model_dump_json(), encoding="utf-8")
    out = tmp_path / "out" / "golden-outcomes.json"
    assert main(["--cases", str(cases), "--snapshots", str(snapshots), "--out", str(out)]) == 0
    export = OutcomeExport.model_validate_json(out.read_text(encoding="utf-8"))
    assert [r.id for r in export.records] == ["golden-sch-utr-via-rt"]


class _NoModel:
    """The fit needs no model for a personal breakdown."""

    def parts(self, **kw: object) -> None:
        raise AssertionError("not needed")

    def platform_id(self, complex_id: str, code: str) -> None:
        raise AssertionError("not needed")
