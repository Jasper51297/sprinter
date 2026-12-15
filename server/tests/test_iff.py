"""NS IFF via NDOV Loket (decision D28): the stations.dat parser, the zip reader, the download,
the agreement guard and the maintainer command. No network: httpx runs on MockTransport."""

from __future__ import annotations

import hashlib
import io
import zipfile
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest

from change_time_files import (
    filler_records,
    iff_zip,
    record,
    stations_dat,
    write_change_times,
)
from sprinter_data.ns import iff
from sprinter_data.ns.change_times import ChangeTimesError, load_change_times
from sprinter_data.settings import Settings, load_settings

NOW = datetime(2026, 12, 15, 7, 30, tzinfo=UTC)
URL = "https://ndov.example/ns/ns-latest.zip"
EXTRA = [
    record("ut", "Utrecht Centraal", 5),
    record("fwd", "Feanwâlden", 2),
    record("ehst", "Eindhoven Stadion", 0),  # a transfer station without a time: not written
    record("aa", "Aarau", 0, flag="0", country="CH"),  # not a transfer station
    record("ddri", "Dordt in Stoom", 0, flag="0"),
]


def _dat(extra: list[str] | None = None) -> bytes:
    return stations_dat([*filler_records(), *(EXTRA if extra is None else extra)])


def _settings(**values: object) -> Settings:
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


SIGNED = _settings(sprinter_ndov_agreement="signed")


# ---- stations.dat ----------------------------------------------------------------------------


def test_parses_header_records_and_latin1_names() -> None:
    parsed = iff.parse_stations_dat(_dat())
    assert parsed.header == iff.IffHeader(
        "100", date(2026, 12, 7), date(2027, 12, 11), "16", "IFF Standaard uit RIF"
    )
    by_code = {s.code: s for s in parsed.stations}
    assert by_code["fwd"].name == "Feanwâlden"  # byte 0xE2 in the file
    assert by_code["ut"] == iff.IffStation("ut", "Utrecht Centraal", True, 5, 5, "NL")
    assert not by_code["aa"].transfer and by_code["aa"].country == "CH"
    rows = {r.code: r.change_s for r in iff.change_times_from_iff(parsed)}
    assert rows["ut"] == 300 and rows["fwd"] == 120
    assert "ehst" not in rows and "aa" not in rows and "ddri" not in rows


def test_lf_line_ends_and_trailing_blank_lines_are_fine() -> None:
    data = _dat().replace(b"\r\n", b"\n") + b"\n\n"
    assert len(iff.parse_stations_dat(data).stations) == len(filler_records()) + len(EXTRA)


@pytest.mark.parametrize(
    ("line", "message"),
    [
        (record("ut", "Utrecht", 16), "0-15 minutes"),
        (record("ut", "Utrecht", "x5"), "0-15 minutes"),
        (record("ut", "Utrecht", "-1"), "0-15 minutes"),
        (record("ut", "Utrecht", 5, longest=99), "0-15 minutes"),
        (record("ut", "Utrecht", 5, longest=3), "maximum change time is below"),
        (record("UT", "Utrecht", 5), "station code"),
        (record("utrechtc1", "Utrecht", 5), "station code"),
        (record("u-t", "Utrecht", 5), "station code"),
        (record("ut", "Utrecht", 5, flag="2"), "transfer flag"),
        (record("ut", "", 5), "station name"),
        ("1,ut     ,05,05,NL  ,0000,Utrecht", "expected 10 fields"),
        (record("zz000", "Again", 4), "appears twice"),
        ("", "expected 10 fields"),
    ],
)
def test_bad_records_are_refused_with_their_line(line: str, message: str) -> None:
    with pytest.raises(iff.IffError, match=message):
        iff.parse_stations_dat(_dat([record("ac", "Abcoude", 2), line, record("ah", "Arnhem", 5)]))


@pytest.mark.parametrize(
    ("header", "message"),
    [
        ("100,07122026,11122027,0016,no at sign", "header"),
        ("@100,07122026,11122027", "header"),
        ("@NS,07122026,11122027,0016,x", "numbers"),
        ("@100,31022026,11122027,0016,x", "DDMMYYYY"),
        ("@100,2026-12-07,11122027,0016,x", "DDMMYYYY"),
        ("@100,11122027,07122026,0016,x", "ends before it starts"),
    ],
)
def test_bad_headers_are_refused(header: str, message: str) -> None:
    with pytest.raises(iff.IffError, match=message):
        iff.parse_stations_dat(stations_dat(filler_records(), header=header))


def test_undecodable_and_empty_files_are_refused() -> None:
    with pytest.raises(iff.IffError, match="cp1252"):
        iff.parse_stations_dat(_dat() + b"1,zz,02,02,NL  ,0000,  ,0,0,\x81\r\n")
    with pytest.raises(iff.IffError, match="empty"):
        iff.parse_stations_dat(b"\r\n")


# ---- the zip --------------------------------------------------------------------------------


def test_reads_only_the_stations_member() -> None:
    body = _dat()
    data = iff_zip({"changes.dat": b"not read", "stations.dat": body, "sub/stations.dat": b"x"})
    assert iff.read_member(data) == body


def test_missing_duplicate_oversized_and_broken_members_are_refused() -> None:
    with pytest.raises(iff.IffError, match="missing"):
        iff.read_member(iff_zip({"sub/stations.dat": _dat(), "changes.dat": b""}))
    with pytest.raises(iff.IffError, match="limit"):
        iff.read_member(iff_zip({"stations.dat": b"x" * 2000}), limit=1000)
    with pytest.raises(iff.IffError, match="not a zip"):
        iff.read_member(b"PK\x03\x04 truncated")
    with pytest.warns(UserWarning, match="Duplicate name"):
        twice = _zip_with_duplicate()
    with pytest.raises(iff.IffError, match="2 times"):
        iff.read_member(twice)
    with pytest.raises(iff.IffError, match="directory"):
        iff.read_member(iff_zip({"stations.dat/": b""}), "stations.dat/")


def _zip_with_duplicate() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("stations.dat", b"one")
        zf.writestr("stations.dat", b"two")
    return buf.getvalue()


def test_a_member_whose_data_is_corrupt_is_refused() -> None:
    data = bytearray(iff_zip({"stations.dat": _dat()}))
    start = data.index(b"stations.dat") + len("stations.dat") + 10
    data[start : start + 20] = b"\x00" * 20  # damage the compressed stream
    with pytest.raises(iff.IffError, match="can't be read"):
        iff.read_member(bytes(data))


# ---- download --------------------------------------------------------------------------------


def _serve(body: bytes, seen: list[httpx.Request] | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if request.headers.get("If-None-Match") == '"v1"':
            return httpx.Response(304)
        return httpx.Response(
            200,
            content=body,
            headers={"ETag": '"v1"', "Last-Modified": "Tue, 08 Dec 2026 13:20:07 GMT"},
        )

    return httpx.MockTransport(handler)


def test_download_is_conditional_and_identifies_itself() -> None:
    seen: list[httpx.Request] = []
    got = iff.download(URL, transport=_serve(b"zip", seen))
    assert got == iff.Download(b"zip", '"v1"', "Tue, 08 Dec 2026 13:20:07 GMT")
    assert seen[0].headers["User-Agent"] == iff.GENERIC_USER_AGENT
    assert "If-None-Match" not in seen[0].headers
    again = iff.download(
        URL, agent="ua", etag='"v1"', last_modified="x", transport=_serve(b"zip", seen)
    )
    assert again is None
    assert seen[1].headers["If-Modified-Since"] == "x"


def test_download_refuses_plain_http_redirects_errors_and_size() -> None:
    with pytest.raises(iff.IffError, match="non-https"):
        iff.download("http://ndov.example/ns.zip", transport=_serve(b""))

    def redirect(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://ndov.example/plain.zip"})

    with pytest.raises(iff.IffError, match="non-https"):
        iff.download(URL, transport=httpx.MockTransport(redirect))
    with pytest.raises(iff.IffError, match="HTTP 403"):
        iff.download(URL, transport=httpx.MockTransport(lambda _: httpx.Response(403)))
    with pytest.raises(iff.IffError, match="limit is 10"):
        iff.download(URL, limit=10, transport=_serve(b"x" * 11))

    def chunked(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=httpx.ByteStream(b"x" * 11))  # no Content-Length

    with pytest.raises(iff.IffError, match="larger than 10"):
        iff.download(URL, limit=10, transport=httpx.MockTransport(chunked))


def test_odd_validators_are_not_kept() -> None:
    assert iff._validator(None) is None
    assert iff._validator("  ") is None
    assert iff._validator("x" * 200) is None
    assert iff._validator("tag\x01") is None
    assert iff._validator('W/"é"') is None
    assert iff._validator(' "v1" ') == '"v1"'


# ---- the agreement guard ---------------------------------------------------------------------


@pytest.mark.parametrize("value", [None, "", "yes", "true", "unsigned"])
def test_the_command_refuses_without_the_agreement(value: str | None) -> None:
    with pytest.raises(iff.AgreementError, match="SPRINTER_NDOV_AGREEMENT"):
        iff.require_agreement(_settings(sprinter_ndov_agreement=value))


def test_the_agreement_comes_from_the_environment_or_the_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SPRINTER_NDOV_AGREEMENT", raising=False)
    env = tmp_path / "maintainer.env"
    env.write_text("SPRINTER_NDOV_AGREEMENT=signed\n", encoding="utf-8")
    iff.require_agreement(load_settings(env))
    with pytest.raises(iff.AgreementError):
        iff.require_agreement(load_settings(tmp_path / "absent.env"))
    monkeypatch.setenv("SPRINTER_NDOV_AGREEMENT", " Signed ")
    iff.require_agreement(load_settings(tmp_path / "absent.env"))


def test_user_agent_names_the_contact_only_when_configured() -> None:
    assert iff.agent_for(_settings()) == iff.GENERIC_USER_AGENT
    assert "ops@example.org" in iff.agent_for(_settings(ovapi_user_agent_contact="ops@example.org"))


# ---- the command -----------------------------------------------------------------------------


def test_refresh_writes_the_file_then_asks_conditionally(tmp_path: Path) -> None:
    out = tmp_path / "official" / "ns-change-times.csv"
    zip_bytes = iff_zip({"stations.dat": _dat()})
    seen: list[httpx.Request] = []
    lines = iff.refresh(out, SIGNED, url=URL, now=NOW, transport=_serve(zip_bytes, seen))
    times = load_change_times(out)
    assert times.seconds_by_code()["ut"] == 300
    assert "ehst" not in times.seconds_by_code()
    assert times.comment_value("Source") == URL
    assert times.comment_value("Zip sha256") == hashlib.sha256(zip_bytes).hexdigest()
    assert times.comment_value("Retrieved") == "2026-12-15T07:30:00Z"
    assert times.comment_value("ETag") == '"v1"'
    assert times.comment_value("IFF validity") == (
        "2026-12-07 to 2027-12-11; version 16; company 100; IFF Standaard uit RIF"
    )
    assert times.comment_value("Licence") == (
        "CC0 1.0 (NS IFF via NDOV Loket; GOVI agreement art. 3.1)"
    )
    assert "transfer stations with 0 min, not written: ehst" in "\n".join(lines)
    assert "no previous file: every station is new" in lines
    # The next run sends the file's ETag and writes nothing on 304.
    before = out.read_bytes()
    lines = iff.refresh(out, SIGNED, url=URL, now=NOW, transport=_serve(zip_bytes, seen))
    assert seen[-1].headers["If-None-Match"] == '"v1"'
    assert "HTTP 304" in lines[0]
    assert out.read_bytes() == before


def test_refresh_reports_differences(tmp_path: Path) -> None:
    out = write_change_times(tmp_path / "ct.csv", {"ut": 240, "zl": 300, "fwd": 120})
    zip_bytes = iff_zip({"stations.dat": _dat()})
    plain = httpx.MockTransport(lambda _: httpx.Response(200, content=zip_bytes))
    lines = iff.refresh(out, SIGNED, url=URL, now=NOW, transport=plain)
    text = "\n".join(lines)
    assert "changed  ut (Utrecht Centraal) 240 s → 300 s" in text
    assert "removed  zl (ZL) 300 s" in text
    assert "renamed  fwd FWD → Feanwâlden" in text
    assert "added 0, removed 1, changed 1, renamed 1" in text
    assert load_change_times(out).comment_value("ETag") is None
    # The same zip again (a server without validators): nothing written.
    before = out.read_bytes()
    lines = iff.refresh(out, SIGNED, url=URL, now=NOW, transport=plain)
    assert lines == ["NS IFF is the zip the file was written from; nothing written"]
    assert out.read_bytes() == before
    # --force rewrites, and finds nothing to report.
    lines = iff.refresh(out, SIGNED, url=URL, now=NOW, force=True, transport=plain)
    assert "no differences against the previous file" in lines


def test_refresh_replaces_an_invalid_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "ct.csv"
    out.write_text("garbage\n", encoding="utf-8")
    zip_bytes = iff_zip({"stations.dat": _dat()})
    iff.refresh(out, SIGNED, url=URL, now=NOW, transport=_serve(zip_bytes))
    assert "not valid and will be replaced" in capsys.readouterr().out
    assert load_change_times(out).seconds_by_code()["ut"] == 300


def test_refresh_writes_nothing_on_bad_data(tmp_path: Path) -> None:
    out = write_change_times(tmp_path / "ct.csv")
    before = out.read_bytes()
    too_few = iff_zip({"stations.dat": stations_dat([record("ut", "Utrecht", 5)])})
    with pytest.raises(ChangeTimesError, match="at least 300"):
        iff.refresh(out, SIGNED, url=URL, now=NOW, transport=_serve(too_few))
    bad = iff_zip({"stations.dat": _dat([record("ut", "Utrecht", 20)])})
    with pytest.raises(iff.IffError, match="0-15 minutes"):
        iff.refresh(out, SIGNED, url=URL, now=NOW, transport=_serve(bad))
    with pytest.raises(iff.IffError, match="missing"):
        iff.refresh(out, SIGNED, url=URL, now=NOW, transport=_serve(iff_zip({"x.dat": b""})))
    assert out.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ct.csv"]  # no temporary files left


def test_refresh_asks_nothing_without_the_agreement(tmp_path: Path) -> None:
    seen: list[httpx.Request] = []
    with pytest.raises(iff.AgreementError):
        iff.refresh(tmp_path / "ct.csv", _settings(), url=URL, now=NOW, transport=_serve(b"", seen))
    assert seen == []
    assert not (tmp_path / "ct.csv").exists()


def test_main_exit_codes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    out = ["--out", str(tmp_path / "ct.csv")]
    monkeypatch.setattr(iff, "load_settings", lambda: _settings())
    assert iff.main(out) == 2
    assert "refused" in capsys.readouterr().err
    monkeypatch.setattr(iff, "load_settings", lambda: SIGNED)
    assert iff.main([*out, "--url", "http://ndov.example/ns.zip"]) == 1
    assert "nothing written" in capsys.readouterr().err
    monkeypatch.setattr(iff, "refresh", lambda *a, **k: ["done"])
    assert iff.main(out) == 0
    assert capsys.readouterr().out == "done\n"
    assert iff._now().tzinfo is UTC
