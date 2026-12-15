"""The committed change-times file (decision D28): strict loading, writing and diffs."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from change_time_files import FILLER, change_time_rows, write_change_times
from sprinter_data.ns.change_times import (
    MAX_FILE_BYTES,
    ChangeTime,
    ChangeTimesError,
    diff_change_times,
    load_change_times,
    parse_change_times,
    render_change_times,
)
from sprinter_data.settings import CHANGE_TIMES_FILE, DataPaths

GOOD_HEAD = "# Licence: CC0 1.0\ncode,name,change_s\n"


def _filler_csv() -> str:
    return "".join(f"{r.code},{r.name},{r.change_s}\n" for r in FILLER)


def test_the_committed_file_loads_and_is_cc0() -> None:
    """The file the snapshot builder reads ships valid, with its source and licence."""
    times = load_change_times(CHANGE_TIMES_FILE)
    assert DataPaths(Path("/data")).change_times == CHANGE_TIMES_FILE
    assert len(times.rows) >= 300
    assert (
        times.comment_value("Licence")
        == "CC0 1.0 (NS IFF via NDOV Loket under GOVI agreement art. 3.1)"
    )
    assert times.comment_value("Source") == "https://data.ndovloket.nl/ns/ns-latest.zip"
    assert times.comment_value("Zip sha256") is not None
    assert times.seconds_by_code()["ut"] in {120, 180, 240, 300}  # NS's planning, in minutes
    assert CHANGE_TIMES_FILE.parent.name == "official"  # never among the ODbL station maps


def test_round_trip_keeps_rows_comments_and_hash(tmp_path: Path) -> None:
    path = write_change_times(tmp_path / "ct.csv", {"ut": 300, "asd": 300, "ac": 120})
    times = load_change_times(path)
    assert times.seconds_by_code()["ac"] == 120
    assert [r.code for r in times.rows] == sorted(r.code for r in times.rows)
    assert times.comments == ("Synthetic test file", "Licence: CC0 1.0 (test data)")
    assert times.comment_value("Licence") == "CC0 1.0 (test data)"
    assert times.comment_value("ETag") is None
    assert times.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()


def test_names_with_accents_and_punctuation_round_trip() -> None:
    names = {"fwd": "Feanwâlden", "hde": "'t Harde", "kkdgl": "Köln Messe/De Gl.11-12"}
    rows = [*change_time_rows({}), *(ChangeTime(c, n, 120) for c, n in names.items())]
    times = parse_change_times(render_change_times(rows, ["Licence: CC0 1.0"]))
    assert {r.code: r.name for r in times.rows if r.code in names} == names


@pytest.mark.parametrize(
    "name",
    [
        '=HYPERLINK("https://evil.example","Utrecht")',
        "@SUM(1+1)",
        "+31 Station",
        "-2+3",
        "Utrecht, Centraal",
        'Utrecht "CS"',
        "A&B",
        "Abcoude ",  # trailing space
        "A;B",
        "Tab\there",
        " Leading space",
        "",
        "x" * 65,
    ],
)
def test_names_a_spreadsheet_could_misread_are_refused(name: str) -> None:
    """Formula injection: no cell may start with = + - @, and no name may hold , or quotes."""
    with pytest.raises(ChangeTimesError, match="station name of 'aa'"):
        render_change_times([ChangeTime("aa", name, 120), *FILLER], ["Licence: CC0 1.0"])


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("code,name,change_s\n" + _filler_csv(), "Licence"),
        ("# Licence: CC0 1.0\ncode,name,seconds\n" + _filler_csv(), "header"),
        ("# Licence: CC0 1.0\n", "header"),
        (GOOD_HEAD + "UT,Utrecht,300\n" + _filler_csv(), "station code"),
        (GOOD_HEAD + "utrechtcs,Utrecht,300\n" + _filler_csv(), "station code"),
        (GOOD_HEAD + "aa,A,150\n" + _filler_csv(), "whole minutes"),
        (GOOD_HEAD + "aa,A,60\n" + _filler_csv(), "whole minutes from 120"),
        (GOOD_HEAD + "aa,A,0\n" + _filler_csv(), "whole minutes"),
        (GOOD_HEAD + "aa,=1+1,120\n" + _filler_csv(), "station name"),
        ("# Licence: CC0 1.0\n# a,=1+1\ncode,name,change_s\n" + _filler_csv(), "line 2: comment"),
        ("# Licence: CC0 1.0\n# a;=1+1\ncode,name,change_s\n" + _filler_csv(), "line 2: comment"),
        (GOOD_HEAD + "aa,Abcoude ,120\n" + _filler_csv(), "station name"),
        (GOOD_HEAD + "aa,A,960\n" + _filler_csv(), "whole minutes"),
        (GOOD_HEAD + "aa,A,5m\n" + _filler_csv(), "not a number"),
        (GOOD_HEAD + "aa,A,-60\n" + _filler_csv(), "not a number"),
        (GOOD_HEAD + "aa,A,300,x\n" + _filler_csv(), "3 fields"),
        (GOOD_HEAD + "aa,,300\n" + _filler_csv(), "name"),
        (GOOD_HEAD + "aa, A,300\n" + _filler_csv(), "name"),
        (GOOD_HEAD + "aa,A\tB,300\n" + _filler_csv(), "name"),
        (GOOD_HEAD + 'aa,"A,300\n' + _filler_csv(), "line 3"),
        (GOOD_HEAD + "zz999,Z,300\n" + _filler_csv(), "not sorted"),
        (GOOD_HEAD + _filler_csv() + "zz299,Again,300\n", "duplicate"),
        (GOOD_HEAD + "aa,A,300\n\n" + _filler_csv(), "blank or comment"),
        (GOOD_HEAD + "aa,A,300\n# late\n" + _filler_csv(), "blank or comment"),
        (GOOD_HEAD + "aa,A,300\n", "at least 300"),
        ((GOOD_HEAD + _filler_csv()).replace("\n", "\r\n"), "line ends"),
    ],
)
def test_invalid_files_are_refused(text: str, message: str) -> None:
    with pytest.raises(ChangeTimesError, match=message):
        parse_change_times(text.encode("utf-8"))


def test_non_utf8_and_oversized_files_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ChangeTimesError, match="not UTF-8"):
        parse_change_times((GOOD_HEAD + "fwd,Feanw\xe2lden,120\n").encode("cp1252"))
    big = tmp_path / "big.csv"
    big.write_bytes(b"#" * (MAX_FILE_BYTES + 10))
    with pytest.raises(ChangeTimesError, match=r"big\.csv: file is larger"):
        load_change_times(big)
    with pytest.raises(FileNotFoundError):
        load_change_times(tmp_path / "missing.csv")


def test_render_validates_its_input() -> None:
    for comment in ("two\nlines", 'ETag: "a",=1+1', 'ETag: "x;=1+1"', "IFF;=1+1", "a\tb"):
        with pytest.raises(ChangeTimesError, match="without , ; or tab"):
            render_change_times(change_time_rows(), ["Licence: CC0 1.0", comment])
    with pytest.raises(ChangeTimesError, match="Licence"):
        render_change_times(change_time_rows(), ["no licence"])
    with pytest.raises(ChangeTimesError, match="duplicate"):
        render_change_times([*change_time_rows(), FILLER[0]], ["Licence: CC0 1.0"])
    with pytest.raises(ChangeTimesError, match="at least 300"):
        render_change_times(FILLER[:5], ["Licence: CC0 1.0"])


def test_diff_lists_added_removed_changed_and_renamed() -> None:
    old = [ChangeTime("a", "A", 120), ChangeTime("b", "B", 240), ChangeTime("c", "C", 300)]
    new = [ChangeTime("b", "B", 300), ChangeTime("c", "C2", 300), ChangeTime("d", "D", 120)]
    d = diff_change_times(old, new)
    assert [r.code for r in d.added] == ["d"]
    assert [r.code for r in d.removed] == ["a"]
    assert [(a.change_s, b.change_s) for a, b in d.changed] == [(240, 300)]
    assert [(a.name, b.name) for a, b in d.renamed] == [("C", "C2")]
    assert not d.empty
    assert diff_change_times(old, old).empty
