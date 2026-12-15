"""NS IFF via NDOV Loket (decision D28): the stations.dat parser, the zip reader, the download,
the agreement guard and the maintainer command. No network: httpx runs on MockTransport."""

from __future__ import annotations

import hashlib
import io
import lzma
import struct
import zipfile
from collections.abc import Iterator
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
    record("ah", "Arnhem Centraal", 5),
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


@pytest.mark.parametrize(
    ("description", "cleaned", "reported"),
    [
        ("IFF Standaard uit RIF", "IFF Standaard uit RIF", False),
        ("IFF  Standaard\tuit RIF", "IFF Standaard uit RIF", False),  # whitespace only
        ("IFF Standaard;=1+1", "IFF Standaard 1 1", True),  # ; splits cells in Dutch Excel
        (
            'IFF,=HYPERLINK("https://evil.example","x")',
            "IFF HYPERLINK( https //evil.example x )",
            True,
        ),
        ("@SUM(1)", "SUM(1)", True),
        ("x" * 100, "x" * 80, True),
        (";;;", "(none)", True),
    ],
)
def test_descriptions_keep_only_name_characters(
    description: str, cleaned: str, reported: bool
) -> None:
    """The description reaches a comment line: other characters become spaces, the refresh
    goes on, and the summary says so."""
    header = iff.parse_stations_dat(
        stations_dat(filler_records(), header=f"@100,07122026,11122027,16,{description}")
    ).header
    assert header.description == cleaned
    assert header.description_cleaned is reported


def test_undecodable_and_empty_files_are_refused() -> None:
    with pytest.raises(iff.IffError, match="cp1252"):
        iff.parse_stations_dat(_dat() + b"1,zz,02,02,NL  ,0000,  ,0,0,\x81\r\n")
    # A file that turned into UTF-8 would decode as cp1252 too, into mojibake: refused.
    utf8 = _dat().decode("cp1252").encode("utf-8")
    with pytest.raises(iff.IffError, match="is UTF-8, not cp1252"):
        iff.parse_stations_dat(utf8)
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


@pytest.mark.parametrize("method", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_members_compressed_other_than_deflate_are_refused(method: int) -> None:
    """zipfile decompresses whole bzip2 and LZMA blocks before a read limit applies."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=method) as zf:
        zf.writestr("stations.dat", _dat())
    with pytest.raises(iff.IffError, match=f"compression method {method}, not deflate"):
        iff.read_member(buf.getvalue())


def test_a_member_that_compresses_implausibly_well_is_refused() -> None:
    with pytest.raises(iff.IffError, match="more than 100 to 1"):
        iff.read_member(iff_zip({"stations.dat": b"\0" * (1024 * 1024)}))


def test_a_member_that_lies_about_its_size_stops_at_the_declared_size() -> None:
    """A deflate member declaring 1000 bytes but holding 4 MiB: reading stops at the declared
    size and the checksum fails; at no point is more than the limit inflated."""
    data = bytearray(iff_zip({"stations.dat": b"\0" * (4 * 1024 * 1024)}))
    for signature, offset in ((b"PK\x03\x04", 22), (b"PK\x01\x02", 24)):
        struct.pack_into("<I", data, data.index(signature) + offset, 1000)
    with pytest.raises(iff.IffError, match="can't be read: BadZipFile"):
        iff.read_member(bytes(data))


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


LAST_MODIFIED = datetime(2026, 12, 8, 13, 20, 7, tzinfo=UTC)


def test_download_is_conditional_and_identifies_itself() -> None:
    seen: list[httpx.Request] = []
    got = iff.download(URL, transport=_serve(b"zip", seen))
    assert got == iff.Download(b"zip", '"v1"', LAST_MODIFIED)
    assert seen[0].headers["User-Agent"] == iff.GENERIC_USER_AGENT
    assert seen[0].headers["Accept-Encoding"] == "identity"
    assert "If-None-Match" not in seen[0].headers
    again = iff.download(URL, etag='"v1"', last_modified=LAST_MODIFIED, transport=_serve(b"", seen))
    assert again is None
    assert seen[1].headers["If-Modified-Since"] == "Tue, 08 Dec 2026 13:20:07 GMT"
    # A validator that is not a plain ETag (here: one read back from a tampered file) is not sent.
    iff.download(URL, etag='"é"', transport=_serve(b"zip", seen))
    assert "If-None-Match" not in seen[2].headers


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


def test_download_refuses_compressed_transfer_encodings() -> None:
    def gzipped(request: httpx.Request) -> httpx.Response:
        # A stream, so httpx does not decode the body before the check.
        return httpx.Response(
            200, headers={"Content-Encoding": "gzip"}, stream=httpx.ByteStream(b"\x1f\x8b")
        )

    with pytest.raises(iff.IffError, match="Content-Encoding 'gzip'"):
        iff.download(URL, transport=httpx.MockTransport(gzipped))


class _Clock:
    """A clock that moves ``step`` seconds every time it is read."""

    def __init__(self, step: float) -> None:
        self.now, self.step, self.reads = 0.0, step, 0

    def __call__(self) -> float:
        self.reads += 1
        self.now += self.step
        return self.now


def test_the_deadline_stops_a_server_that_sends_a_byte_at_a_time() -> None:
    sent: list[int] = []

    class Drip(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            for _ in range(10_000):  # 10 kB, one byte per network read
                sent.append(1)
                yield b"x"

    clock = _Clock(1.0)  # each read of the clock: one more second
    with pytest.raises(iff.IffError, match="longer than 300 s"):
        iff.download(
            URL,
            clock=clock,
            transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=Drip())),
        )
    assert len(sent) < 300  # stopped long before the body was complete


def test_the_deadline_covers_redirects_and_the_time_to_the_headers() -> None:
    hops: list[str] = []

    def hop(request: httpx.Request) -> httpx.Response:
        hops.append(request.url.path)
        return httpx.Response(302, headers={"Location": f"https://ndov.example/{len(hops)}"})

    with pytest.raises(iff.IffError, match="longer than 300 s"):
        iff.download(URL, clock=_Clock(50.0), transport=httpx.MockTransport(hop))
    assert len(hops) <= 4  # not the 20 redirects httpx would follow
    headers_late = _Clock(400.0)  # the first response's headers arrive after the deadline
    with pytest.raises(iff.IffError, match="longer than 300 s"):
        iff.download(URL, clock=headers_late, transport=_serve(b"zip"))


@pytest.mark.parametrize(
    ("value", "kept"),
    [
        (None, None),
        ("  ", None),
        ('"v1"', '"v1"'),
        (' W/"v-1" ', 'W/"v-1"'),
        ('"a",=1+1', None),  # a comma would start a new cell in the file
        ('"x;=1+1"', None),  # so would a semicolon (Excel in Dutch splits on ;)
        ('"a"b"', None),
        ('"é"', None),
        ("v1", None),
        ('"' + "x" * 200 + '"', None),
    ],
)
def test_only_plain_etags_are_kept(value: str | None, kept: str | None) -> None:
    assert iff.etag_or_none(value) == kept


def test_last_modified_is_parsed_and_stored_in_a_fixed_format() -> None:
    assert iff.last_modified_or_none("Tue, 08 Dec 2026 13:20:07 GMT") == LAST_MODIFIED
    assert iff.last_modified_or_none("Tue, 08 Dec 2026 14:20:07 +0100") == LAST_MODIFIED
    for odd in (None, "yesterday", "Tue, 08 Dec 2026 13:20:07", "x" * 100, "Dï, 08 Dec 2026"):
        assert iff.last_modified_or_none(odd) is None
    assert iff.stored_time_or_none("2026-12-08T13:20:07Z") == LAST_MODIFIED
    for odd in (None, "Tue, 08 Dec 2026 13:20:07 GMT", "2026-12-08 13:20:07"):
        assert iff.stored_time_or_none(odd) is None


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


def test_no_contact_details_go_to_ndov(tmp_path: Path) -> None:
    """OVAPI_USER_AGENT_CONTACT is for OVapi only: NDOV gets the generic client name."""
    seen: list[httpx.Request] = []
    settings = _settings(
        sprinter_ndov_agreement="signed", ovapi_user_agent_contact="ops@example.org"
    )
    zip_bytes = iff_zip({"stations.dat": _dat()})
    iff.refresh(tmp_path / "ct.csv", settings, url=URL, now=NOW, transport=_serve(zip_bytes, seen))
    assert seen[0].headers["User-Agent"] == iff.GENERIC_USER_AGENT
    assert "example.org" not in str(seen[0].headers)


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
    assert times.comment_value("Last-Modified") == "2026-12-08T13:20:07Z"
    assert all("," not in line for line in times.comments)
    assert all(";" not in line and "\t" not in line for line in times.comments)
    assert times.comment_value("IFF validity") == (
        "2026-12-07 to 2027-12-11 | version 16 | company 100 | IFF Standaard uit RIF"
    )
    assert times.comment_value("Licence") == (
        "CC0 1.0 (NS IFF via NDOV Loket under GOVI agreement art. 3.1)"
    )
    assert "  transfer stations under 2 min, not written (mode default): ehst (0 min)" in lines
    assert "no previous file: every station is new" in lines
    # The next run sends the file's ETag and writes nothing on 304.
    before = out.read_bytes()
    lines = iff.refresh(out, SIGNED, url=URL, now=NOW, transport=_serve(zip_bytes, seen))
    assert seen[-1].headers["If-None-Match"] == '"v1"'
    assert seen[-1].headers["If-Modified-Since"] == "Tue, 08 Dec 2026 13:20:07 GMT"
    assert "HTTP 304" in lines[0]
    assert out.read_bytes() == before
    assert not any("WARNING" in line for line in lines)


def test_refresh_warns_when_the_iff_is_not_valid_today(tmp_path: Path) -> None:
    zip_bytes = iff_zip({"stations.dat": _dat()})
    later = datetime(2028, 1, 1, tzinfo=UTC)
    lines = iff.refresh(
        tmp_path / "ct.csv", SIGNED, url=URL, now=later, transport=_serve(zip_bytes)
    )
    assert "WARNING: this IFF is not valid today (2028-01-01); check NDOV's file" in lines
    assert load_change_times(tmp_path / "ct.csv").seconds_by_code()["ut"] == 300  # still written


def test_refresh_reports_differences_shorter_times_first(tmp_path: Path) -> None:
    out = write_change_times(tmp_path / "ct.csv", {"ah": 300, "fwd": 240, "ut": 240, "zl": 300})
    zip_bytes = iff_zip({"stations.dat": _dat()})
    plain = httpx.MockTransport(lambda _: httpx.Response(200, content=zip_bytes))
    lines = iff.refresh(out, SIGNED, url=URL, now=NOW, transport=plain)
    text = "\n".join(lines)
    assert "SHORTER change times at 1 stations: pass 1 and every fallback" in text
    assert "  SHORTER  fwd (Feanwâlden) 240 s → 120 s" in lines
    assert text.index("SHORTER") < text.index("removed") < text.index("longer")
    assert "longer   ut (Utrecht Centraal) 240 s → 300 s" in text
    assert "removed  zl (ZL) 300 s" in text
    assert "renamed  ah AH → Arnhem Centraal" in text
    assert "added 0, removed 1, shorter 1, longer 1, renamed 1" in text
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
    formula = iff_zip({"stations.dat": _dat([record("ut", "=1+1", 5)])})
    with pytest.raises(ChangeTimesError, match="station name of 'ut'"):
        iff.refresh(out, SIGNED, url=URL, now=NOW, transport=_serve(formula))
    with pytest.raises(iff.IffError, match="missing"):
        iff.refresh(out, SIGNED, url=URL, now=NOW, transport=_serve(iff_zip({"x.dat": b""})))
    assert out.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ct.csv"]  # no temporary files left


def test_a_one_minute_station_is_left_out_not_fatal(tmp_path: Path) -> None:
    """Under the file's 2-minute floor: listed, left out (the mode default applies), and the
    refresh still writes every other station."""
    data = _dat([*EXTRA, record("ac", "Abcoude", 1)])
    lines = iff.refresh(
        tmp_path / "ct.csv",
        SIGNED,
        url=URL,
        now=NOW,
        transport=_serve(iff_zip({"stations.dat": data})),
    )
    assert (
        "  transfer stations under 2 min, not written (mode default): ac (1 min), ehst (0 min)"
        in lines
    )
    times = load_change_times(tmp_path / "ct.csv").seconds_by_code()
    assert "ac" not in times and times["ut"] == 300


def test_a_description_with_separators_is_cleaned_and_reported(tmp_path: Path) -> None:
    header = '@100,07122026,11122027,16,IFF Standaard;=1+1\t"x"'
    data = stations_dat([*filler_records(), *EXTRA], header=header)
    lines = iff.refresh(
        tmp_path / "ct.csv",
        SIGNED,
        url=URL,
        now=NOW,
        transport=_serve(iff_zip({"stations.dat": data})),
    )
    assert (
        "  the IFF description was cleaned: characters a station name may not hold became "
        "spaces (and it is cut at 80)"
    ) in lines
    text = (tmp_path / "ct.csv").read_text(encoding="utf-8")
    assert ";" not in text and "=" not in text and "\t" not in text and '"x"' not in text
    assert "| IFF Standaard 1 1 x" in text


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


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError("no route"),
        httpx.InvalidURL("bad host"),
        UnicodeEncodeError("ascii", "é", 0, 1, "not ascii"),
        lzma.LZMAError("corrupt"),
        MemoryError(),
        OSError("disk full"),
    ],
)
def test_main_turns_every_failure_into_a_message(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error: BaseException,
) -> None:
    def fail(*args: object, **kwargs: object) -> list[str]:
        raise error

    monkeypatch.setattr(iff, "load_settings", lambda: SIGNED)
    monkeypatch.setattr(iff, "refresh", fail)
    assert iff.main(["--out", str(tmp_path / "ct.csv")]) == 1
    assert "nothing written" in capsys.readouterr().err
