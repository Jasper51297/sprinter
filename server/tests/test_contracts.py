"""Boundary contract validation: the rules that keep Python and TypeScript honest."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from sprinter_contracts import export
from sprinter_contracts.cases import GoldenCase, NegativeCase, TrainRef
from sprinter_contracts.common import ProfileId
from sprinter_contracts.delay_model import DelayEntry, DelayLevel, DelayModel
from sprinter_contracts.modes import ModeConfig, load_mode_config
from sprinter_contracts.realtime import LiveRequest
from sprinter_contracts.snapshot import ArrowColumn, ArrowTableSpec
from sprinter_contracts.station import PathFeatures, PlatformPair, StationArtefact
from sprinter_contracts.yamlio import load_yaml, load_yaml_file

REPO = Path(__file__).resolve().parents[2]


# ---- modes -------------------------------------------------------------------------------


def test_repo_mode_config_is_valid() -> None:
    config = load_mode_config(REPO / "config" / "modes.yaml")
    assert config.enabled_route_types() == {2: "rail", 1: "metro", 0: "tram", 3: "bus"}  # D32
    rail = next(m for m in config.modes if m.mode == "rail")
    assert rail.door_close_lead_s == 20 and rail.door_close_lead_verified
    tram = next(m for m in config.modes if m.mode == "tram")
    assert tram.door_close_lead_s == 10 and not tram.door_close_lead_verified
    bus = next(m for m in config.modes if m.mode == "bus")  # placeholders (decision M19)
    assert (bus.conservative_change_s, bus.door_close_lead_s) == (180, 10)
    assert not bus.door_close_lead_verified


def _mode(mode: str, types: list[int], enabled: bool = True) -> dict[str, Any]:
    return {
        "mode": mode,
        "enabled": enabled,
        "gtfs_route_types": types,
        "conservative_change_s": 120,
        "door_close_lead_s": 20,
        "door_close_lead_verified": False,
        "source_note": "test",
    }


def test_mode_config_rejects_duplicate_modes() -> None:
    with pytest.raises(ValidationError, match="only once"):
        ModeConfig(cross_mode_change_s=300, modes=[_mode("rail", [2]), _mode("rail", [1])])


def test_mode_config_rejects_shared_route_type_between_enabled_modes() -> None:
    with pytest.raises(ValidationError, match="only one enabled mode"):
        ModeConfig(cross_mode_change_s=300, modes=[_mode("rail", [2]), _mode("metro", [2])])
    # a disabled mode may reuse a type
    ModeConfig(cross_mode_change_s=300, modes=[_mode("rail", [2]), _mode("tram", [2], False)])


# ---- snapshot table specs -------------------------------------------------------------------


def test_only_string_columns_may_be_nullable() -> None:
    with pytest.raises(ValidationError, match="only utf8"):
        ArrowColumn(name="x", type="int32", nullable=True, description="d")


def test_table_spec_checks_sort_key_and_duplicates() -> None:
    col = ArrowColumn(name="a", type="utf8", description="d")
    with pytest.raises(ValidationError, match="sort_key"):
        ArrowTableSpec(name="t", description="d", sort_key=["b"], columns=[col])
    with pytest.raises(ValidationError, match="duplicate"):
        ArrowTableSpec(name="t", description="d", sort_key=[], columns=[col, col])


# ---- station artefacts ------------------------------------------------------------------


def _path() -> PathFeatures:
    return PathFeatures(
        horizontal_m=120, stairs_up_rise_m=6, stairs_down_rise_m=6, geometry="heuristic"
    )


def _artefact(pairs: list[PlatformPair]) -> StationArtefact:
    return StationArtefact(
        complex_id="stoparea:ut",
        name="Utrecht Centraal",
        coverage="heuristic",
        builder_version="test",
        on_platform_default_m=20,
        platforms=[
            {"platform_id": "a", "code": "5a", "mode": "rail"},
            {"platform_id": "b", "code": "11a", "mode": "rail"},
        ],
        pairs=pairs,
    )


def test_station_artefact_accepts_valid_pairs() -> None:
    art = _artefact([PlatformPair(from_platform_id="a", to_platform_id="b", paths=[_path()])])
    assert art.pairs[0].paths[0].lifts == 0


def test_station_artefact_rejects_unknown_platform_and_duplicates() -> None:
    with pytest.raises(ValidationError, match="unknown platforms"):
        _artefact([PlatformPair(from_platform_id="a", to_platform_id="zz", paths=[_path()])])
    pair = PlatformPair(from_platform_id="a", to_platform_id="b", paths=[_path()])
    with pytest.raises(ValidationError, match="duplicate pair"):
        _artefact([pair, pair])


# ---- delay model ---------------------------------------------------------------------------


def test_delay_entry_keys_must_match_level() -> None:
    DelayEntry(level=DelayLevel.GLOBAL, n=3, arrival_delay_counts=[1, 2])
    with pytest.raises(ValidationError, match="requires exactly keys"):
        DelayEntry(level=DelayLevel.GLOBAL, station="ut", n=3, arrival_delay_counts=[1, 2])
    with pytest.raises(ValidationError, match="requires exactly keys"):
        DelayEntry(level=DelayLevel.STATION, n=3, arrival_delay_counts=[1, 2])
    with pytest.raises(ValidationError, match="sum to n"):
        DelayEntry(level=DelayLevel.GLOBAL, n=4, arrival_delay_counts=[1, 2])


def test_delay_model_bins() -> None:
    entry = DelayEntry(level=DelayLevel.GLOBAL, n=3, arrival_delay_counts=[1, 2])
    base = {"built_at": 0, "source": "test", "months": ["2026-11"], "entries": [entry]}
    DelayModel(bin_edges_s=[-60, 0, 60], **base)
    with pytest.raises(ValidationError, match="strictly increasing"):
        DelayModel(bin_edges_s=[0, 0, 60], **base)
    with pytest.raises(ValidationError, match="one per bin"):
        DelayModel(bin_edges_s=[-60, 0, 60, 120], **base)


# ---- realtime --------------------------------------------------------------------------


def test_live_request_limits() -> None:
    LiveRequest(service_date="20261211", train_numbers=["3567", "3570"])
    with pytest.raises(ValidationError):
        LiveRequest(service_date="20261211", train_numbers=["1", "2", "3"])
    with pytest.raises(ValidationError):
        LiveRequest(service_date="20261211", train_numbers=["IC3567"])


# ---- cases (the YAML you write) ----------------------------------------------------------


def test_train_ref_needs_train_or_time() -> None:
    TrainRef(train="3567")
    TrainRef(time="14:31")
    with pytest.raises(ValidationError, match="train number or the time"):
        TrainRef(platform="5a")


@pytest.mark.parametrize("ok", ["14:31", "00:05", "9:05", "24:15", "35:59"])
def test_local_time_accepts(ok: str) -> None:
    TrainRef(time=ok)


@pytest.mark.parametrize("bad", ["7:5", "14:60", "36:00", "14.31", "1431"])
def test_local_time_rejects(bad: str) -> None:
    with pytest.raises(ValidationError):
        TrainRef(time=bad)


def test_documented_examples_validate() -> None:
    golden = load_yaml_file(REPO / "docs" / "examples" / "golden-case.yaml")
    case = GoldenCase.model_validate(golden)
    assert case.query.from_ == "Amersfoort Centraal"
    assert case.query.depart_after == "14:05"  # unquoted time stays a time
    assert case.transfer.arrive.train == "3567"  # unquoted number becomes a string
    assert case.transfer.arrive.platform == "5a"
    negative = load_yaml_file(REPO / "docs" / "examples" / "negative-case.yaml")
    neg = NegativeCase.model_validate(negative)
    assert neg.profiles == list(ProfileId)


def test_golden_case_rejects_unknown_fields() -> None:
    golden = load_yaml_file(REPO / "docs" / "examples" / "golden-case.yaml")
    golden["platfrom"] = "5a"  # typo must not be silently ignored
    with pytest.raises(ValidationError, match="Extra inputs"):
        GoldenCase.model_validate(golden)


# ---- generated artefacts are in sync -------------------------------------------------------


def test_generated_schemas_are_up_to_date() -> None:
    assert export.main(["--check"]) == 0, "run `make codegen`"


def test_export_writes_missing_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(export, "SCHEMA_DIR", tmp_path / "schema")
    monkeypatch.setattr(export, "REPO_ROOT", tmp_path)
    assert export.main(["--check"]) == 1
    assert export.main([]) == 0
    assert (tmp_path / "schema" / "golden-case.schema.json").exists()
    assert export.main(["--check"]) == 0


def test_case_loader_avoids_yaml_1_1_surprises() -> None:
    data = load_yaml(
        "t: 14:31\nlate: 24:15\nb: no\nn: 3567\nf: 1.5\nd: 2026-12-14\nok: true\nz: ~\n"
    )
    assert data["t"] == "14:31"  # PyYAML's safe_load would give 871
    assert data["late"] == "24:15"
    assert data["b"] == "no"  # not False
    assert data["n"] == 3567 and data["f"] == 1.5 and data["ok"] is True and data["z"] is None
    assert str(data["d"]) == "2026-12-14"


def test_unquoted_platform_number_is_coerced() -> None:
    assert TrainRef.model_validate(load_yaml("time: 9:12\nplatform: 1\n")).platform == "1"


def test_case_guide_snippets_validate() -> None:
    """The YAML in docs/golden-cases.md is what people copy; it must stay valid."""
    import re

    text = (REPO / "docs" / "golden-cases.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```yaml\n(.*?)```", text, flags=re.DOTALL)
    golden = GoldenCase.model_validate(load_yaml(blocks[0]))
    assert golden.transfer.arrive.time == "8:31"
    assert golden.query.to == "'s-Hertogenbosch"
    negative = NegativeCase.model_validate(load_yaml(blocks[1]))
    assert negative.transfer.depart.platform == "21"
