"""Platform ref parsing / matching, and the builder's default profiles (they must equal
web/engine/src/profiles.ts)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from sprinter_contracts.common import ProfileId
from sprinter_contracts.station import Escalator, GeometrySource, PathFeatures
from sprinter_data.osm.profiles import (
    DEFAULT_PROFILES,
    ESCALATOR_BELT_MPS,
    ESCALATOR_ENTRY_S,
    LIFT_COST_S,
    PROFILES_BY_ID,
)
from sprinter_data.osm.refs import base_number, match_quality, ref_tokens

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("raw", "tokens"),
    [
        ("6;7", ("6", "7")),
        ("18; 19", ("18", "19")),
        ("5a;5b", ("5a", "5b")),
        ("5A / 5B", ("5a", "5b")),
        ("1-2", ("1-2", "1", "2")),
        ("Spoor 14", ("14",)),
        ("11 en 12", ("11", "12")),
        ("", ()),
        (None, ()),
    ],
)
def test_ref_tokens(raw: str | None, tokens: tuple[str, ...]) -> None:
    assert ref_tokens(raw) == tokens


def test_base_number() -> None:
    assert base_number("5a") == "5"
    assert base_number("14") == "14"
    assert base_number("1-2") is None


@pytest.mark.parametrize(
    ("code", "ref", "quality"),
    [
        ("14", "13;14", 3),  # island platform
        ("5a", "5a;5b", 3),  # sections mapped as refs
        ("5", "5a;5b", 2),  # GTFS whole platform, OSM only sections
        ("5a", "5", 1),  # GTFS section, OSM whole platform
        ("5b", "5;6", 1),
        ("1-2", "1-2", 3),
        ("15", "5;6", 0),
        ("1", "11;12", 0),
        ("5", "15a", 0),
    ],
)
def test_match_quality(code: str, ref: str, quality: int) -> None:
    assert match_quality(code, ref_tokens(ref)) == quality


def _ts_profiles() -> dict[str, dict[str, float | str]]:
    text = (REPO / "web" / "engine" / "src" / "profiles.ts").read_text(encoding="utf-8")
    out: dict[str, dict[str, float | str]] = {}
    for block in re.finditer(r"(\w+): \{\s*id: '(\w+)'(.*?)\n  \},", text, re.S):
        body = block.group(3)
        vals: dict[str, float | str] = {}
        for key in ("flatPaceMps", "stairUpMps", "stairDownMps", "alightS", "personalReserveS"):
            m = re.search(rf"{key}: ([0-9.]+)", body)
            assert m, (block.group(2), key)
            vals[key] = float(m.group(1))
        esc = re.search(r"escalator: \{ mode: '(\w+)', addedSpeedMps: ([0-9.]+) \}", body)
        assert esc
        vals["mode"], vals["added"] = esc.group(1), float(esc.group(2))
        out[block.group(2)] = vals
    return out


def test_profiles_match_the_engine_defaults() -> None:
    ts = _ts_profiles()
    assert set(ts) == {p.value for p in ProfileId}
    for p in DEFAULT_PROFILES:
        t = ts[p.id.value]
        assert (p.flat_pace_mps, p.stair_up_mps, p.stair_down_mps) == (
            t["flatPaceMps"],
            t["stairUpMps"],
            t["stairDownMps"],
        )
        assert (p.alight_s, p.personal_reserve_s) == (t["alightS"], t["personalReserveS"])
        assert (p.escalator_mode, p.escalator_added_mps) == (t["mode"], t["added"])


def test_transfer_model_constants() -> None:
    doc = (REPO / "docs" / "transfer-model.md").read_text(encoding="utf-8")
    assert f"`ESCALATOR_BELT_MPS` | {ESCALATOR_BELT_MPS}" in doc
    assert f"`ESCALATOR_ENTRY_S` | {ESCALATOR_ENTRY_S:g}" in doc
    assert f"`LIFT_COST_S` | {LIFT_COST_S:g}" in doc


def test_path_time_formula() -> None:
    p = PathFeatures(
        horizontal_m=64,
        stairs_up_rise_m=5.5,
        stairs_down_rise_m=6,
        escalators=[Escalator(length_m=15, rise_m=6, direction="up")],
        lifts=1,
        geometry=GeometrySource.OSM,
    )
    running = PROFILES_BY_ID[ProfileId.RUNNING]
    assert running.path_time_s(p) == pytest.approx(
        64 / 3.2 + 5.5 / 0.55 + 6 / 0.6 + 3 + 15 / 1.5 + 90
    )
    relaxed = PROFILES_BY_ID[ProfileId.RELAXED]
    assert relaxed.escalator_speed_mps == 0  # standing: belt only
    assert relaxed.escalator_s(15) == pytest.approx(3 + 15 / 0.5)
    assert running.stairs_s(-6) == pytest.approx(10) and running.stairs_s(5.5) == pytest.approx(10)
