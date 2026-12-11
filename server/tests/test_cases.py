"""Case resolution: every way a hand-written case can be wrong gets a useful message."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from feeds import NETWORK, write_feed
from sprinter_contracts.cases import TrainRef
from sprinter_contracts.modes import load_mode_config
from sprinter_data.cases import lookup, resolve
from sprinter_data.cases.index import ResolveError

REPO = Path(__file__).resolve().parents[2]
MODES = load_mode_config(REPO / "config" / "modes.yaml")

GOLDEN = """
id: {id}
description: Schiedam to Utrecht via Rotterdam
fixture: fx
date: 2026-12-14
query:
  from: Schiedam Centrum
  to: ut
  depart_after: 7:59
transfer:
  station: Rotterdam Centraal
  arrive: {{ train: 5015, time: 8:03, platform: 6 }}
  depart: {{ time: 8:05, platform: {platform} }}
observed: {{ outcome: just, spare_s: 10 }}
"""

NEGATIVE = """
id: rtd-impossible
description: Rotterdam 6 to 13 (made up)
fixture: fx
date: 2026-12-14
transfer:
  station: rtd
  arrive: {{ time: 8:03 }}
  depart: {{ train: 999 }}
reason: {reason}
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    write_feed(tmp_path / "fixtures" / "fx" / "gtfs.zip", NETWORK)
    (tmp_path / "data" / "golden").mkdir(parents=True)
    (tmp_path / "data" / "negative").mkdir(parents=True)
    return tmp_path


def _write(repo: Path, kind: str, name: str, text: str) -> None:
    (repo / "data" / kind / f"{name}.yaml").write_text(text)


def _run(repo: Path) -> resolve.ResolvedCaseSet:
    return resolve.resolve_all(repo / "data", repo / "fixtures", repo / "snapshots", MODES)


def _errors(repo: Path) -> list[str]:
    return [e.message for e in _run(repo).errors]


def test_resolves_golden_and_negative(repo: Path) -> None:
    _write(repo, "golden", "g1", GOLDEN.format(id="g1", platform=14))
    _write(repo, "negative", "rtd-impossible", NEGATIVE.format(reason="far"))
    result = _run(repo)
    assert result.errors == []
    golden, negative = result.cases
    assert golden.transfer.complex_id == "stoparea:rtd"
    assert golden.transfer.arrive.trip_id == "T5015@20261214"
    assert golden.transfer.depart.trip_id == "T28527@20261214"
    assert golden.transfer.depart.time - golden.transfer.arrive.time == 120
    assert golden.query is not None and golden.query.to_complex_id == "stoparea:ut"
    assert golden.profiles == ["running"]
    assert negative.query is None and negative.transfer.depart.trip_id == "T999@20261214"
    assert len(negative.profiles) == 4


def test_ambiguous_time_needs_platform_or_train(repo: Path) -> None:
    text = GOLDEN.format(id="g1", platform=14).replace(
        "depart: { time: 8:05, platform: 14 }", "depart: { time: 8:05 }"
    )
    _write(repo, "golden", "g1", text)
    (msg,) = _errors(repo)
    assert "matches several trains" in msg and "Add the train number or the platform" in msg


def test_wrong_platform_shows_the_real_one(repo: Path) -> None:
    _write(repo, "golden", "g1", GOLDEN.format(id="g1", platform=15))
    (msg,) = _errors(repo)
    assert "not on platform 15" in msg and "platform 14" in msg


def test_unknown_station_suggests_names(repo: Path) -> None:
    _write(
        repo,
        "golden",
        "g1",
        GOLDEN.format(id="g1", platform=14).replace("Schiedam Centrum", "Schiedam Centraal"),
    )
    (msg,) = _errors(repo)
    assert "Did you mean: Schiedam Centrum" in msg


def test_ambiguous_station_name_asks_for_code(repo: Path) -> None:
    _write(
        repo,
        "golden",
        "g1",
        GOLDEN.format(id="g1", platform=14).replace("from: Schiedam Centrum", "from: Onbekend"),
    )
    (msg,) = _errors(repo)
    assert "ambiguous" in msg


def test_date_outside_fixture(repo: Path) -> None:
    _write(
        repo,
        "golden",
        "g1",
        GOLDEN.format(id="g1", platform=14).replace("2026-12-14", "2026-12-07"),
    )
    (msg,) = _errors(repo)
    assert msg == "date 2026-12-07 is not in fixture 'fx' (it covers 2026-12-14, 2026-12-15)"


def test_unknown_fixture(repo: Path) -> None:
    _write(
        repo,
        "golden",
        "g1",
        GOLDEN.format(id="g1", platform=14).replace("fixture: fx", "fixture: nope"),
    )
    (msg,) = _errors(repo)
    assert "fixture 'nope' not found (available: ['fx'])" in msg


def test_nearby_trains_are_listed_when_nothing_matches(repo: Path) -> None:
    _write(
        repo,
        "golden",
        "g1",
        GOLDEN.format(id="g1", platform=14).replace("train: 5015, time: 8:03", "time: 8:01"),
    )
    (msg,) = _errors(repo)
    assert "no train matches 'arrive 8:01'" in msg and "Nearby: Sprinter 5015" in msg


def test_train_not_at_station(repo: Path) -> None:
    _write(
        repo,
        "golden",
        "g1",
        GOLDEN.format(id="g1", platform=14).replace("train: 5015, time: 8:03", "train: 4242"),
    )
    (msg,) = _errors(repo)
    assert "Train 4242 does not arrive at Rotterdam Centraal" in msg


def test_after_midnight_hint(repo: Path) -> None:
    _write(
        repo,
        "golden",
        "g1",
        GOLDEN.format(id="g1", platform=14).replace("train: 5015, time: 8:03", "time: 0:15"),
    )
    (msg,) = _errors(repo)
    assert "Use e.g. 24:15 on the previous date" in msg


def test_same_train_is_not_a_transfer(repo: Path) -> None:
    text = NEGATIVE.format(reason="x").replace("depart: { train: 999 }", "depart: { train: 5015 }")
    _write(repo, "negative", "rtd-impossible", text)
    (msg,) = _errors(repo)
    assert "same train" in msg


def test_query_after_the_transfer_is_rejected(repo: Path) -> None:
    _write(
        repo,
        "golden",
        "g1",
        GOLDEN.format(id="g1", platform=14).replace("depart_after: 7:59", "depart_after: 9:00"),
    )
    (msg,) = _errors(repo)
    assert "later than the arrival" in msg


def test_schema_errors_name_the_field(repo: Path) -> None:
    _write(
        repo,
        "golden",
        "g1",
        GOLDEN.format(id="g1", platform=14).replace("depart_after:", "depart_aftr:"),
    )
    (msg,) = _errors(repo)
    assert "query.depart_aftr: Extra inputs are not permitted" in msg


def test_malformed_yaml_is_one_case_error_not_a_crash(repo: Path) -> None:
    _write(repo, "golden", "g1", GOLDEN.format(id="g1", platform=14))
    _write(repo, "golden", "g2", "id: g2\nfrom: [Utrecht Centraal\n")
    result = _run(repo)
    assert [c.id for c in result.cases] == ["g1"]
    (err,) = result.errors
    assert err.source_file == "golden/g2.yaml"
    assert err.message.startswith("YAML syntax at line 3:")


def test_duplicate_ids_and_file_names(repo: Path) -> None:
    _write(repo, "golden", "g1", GOLDEN.format(id="g1", platform=14))
    _write(repo, "golden", "g2", GOLDEN.format(id="g1", platform=14))
    _write(repo, "golden", "g3", GOLDEN.format(id="other-name", platform=14))
    msgs = _errors(repo)
    assert "id 'g1' also used in golden/g1.yaml" in msgs
    assert "file name should be 'other-name.yaml'" in msgs


def test_platform_section_matching() -> None:
    assert resolve._platform_matches("14", "14") == "exact"
    assert resolve._platform_matches("14", "14a") == "section"
    assert resolve._platform_matches("1", "14") == "no"
    assert resolve._platform_matches("6", None) == "no"


def test_cli_writes_resolved_json_and_strict_exit(repo: Path) -> None:
    _write(repo, "golden", "g1", GOLDEN.format(id="g1", platform=15))
    out = repo / "out.json"
    args = ["--data", str(repo / "data"), "--fixtures", str(repo / "fixtures"),
            "--snapshots", str(repo / "snapshots"), "--out", str(out)]  # fmt: skip
    assert resolve.main(args) == 0
    assert resolve.main([*args, "--strict"]) == 1
    payload = json.loads(out.read_text())
    assert payload["errors"][0]["source_file"] == "golden/g1.yaml"


def test_lookup_lists_calls(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    resolver = resolve.Resolver(repo / "fixtures", repo / "snapshots", MODES)
    index = resolver.index("fx")
    import datetime as dt

    name, calls = lookup.find_calls(index, "rtd", dt.date(2026, 12, 14), "fx", "8:04", 3)
    assert name == "Rotterdam Centraal"
    assert [c.train_number for c in calls] == ["5015", "999", "28527"]  # 08:05: platform 13 < 14
    text = lookup.format_calls(name, calls)
    assert "08:03  08:05  6     5015" in text
    _, only = lookup.find_calls(index, "rtd", dt.date(2026, 12, 14), "fx", train="999")
    assert len(only) == 1
    fx, snaps = str(repo / "fixtures"), str(repo / "snapshots")
    args = ["--fixture", "fx", "--date", "2026-12-14", "--station", "rtd",
            "--fixtures", fx, "--snapshots", snaps]  # fmt: skip
    assert lookup.main(args) == 0
    assert "Rotterdam Centraal" in capsys.readouterr().out
    assert lookup.main([*args[:4], "--station", "Nowhere", *args[6:]]) == 1


def test_resolve_train_direct_errors(repo: Path) -> None:
    resolver = resolve.Resolver(repo / "fixtures", repo / "snapshots", MODES)
    index = resolver.index("fx")
    import datetime as dt

    with pytest.raises(ResolveError, match="no train matches"):
        resolve.resolve_train(
            index, index.station("ut"), dt.date(2026, 12, 14), TrainRef(time="3:00"), "depart"
        )


def test_recordings_get_their_fixture_snapshot_built(repo: Path) -> None:
    rec_dir = repo / "data" / "baseline-recordings"
    rec_dir.mkdir()
    (rec_dir / "a-b.json").write_text(json.dumps({"fixture": "fx"}))
    (rec_dir / "missing.json").write_text(json.dumps({"fixture": "not-a-fixture"}))
    built = resolve.ensure_recording_snapshots(
        repo / "data", repo / "fixtures", repo / "snapshots", MODES
    )
    assert built == ["fx"]
    assert (repo / "snapshots" / "fx" / "manifest.json").exists()
