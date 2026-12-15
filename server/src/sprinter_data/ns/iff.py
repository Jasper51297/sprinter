"""Refresh ``data/official/ns-change-times.csv`` from NS IFF on NDOV Loket (decision D28).

For maintainers who signed the GOVI/NDOV agreement only: the command refuses to run unless
``SPRINTER_NDOV_AGREEMENT=signed`` is set in the environment or in the server's ``.env``. Nothing
else in Sprinter (worker, API, image build, CI) contacts NDOV; they read the committed file.

What it does:

1. Downloads ``ns-latest.zip`` into memory: HTTPS only (redirects too), ``Accept-Encoding:
   identity`` (any other ``Content-Encoding`` is refused), at most ``MAX_ZIP_BYTES``. It sends
   ``If-None-Match`` / ``If-Modified-Since`` from the existing file's comment lines, so an
   unchanged IFF answers 304 and nothing is written. The User-Agent is the generic
   ``GENERIC_USER_AGENT``: no contact details go to NDOV. The client ignores proxy, ``.netrc``
   and ``SSL_CERT_*`` settings from the environment (``trust_env=False``) and verifies TLS with
   certifi's certificates.
   ``DOWNLOAD_DEADLINE_S`` bounds the download: it is checked before every request (redirects
   included), when each response's headers have arrived and after every chunk of the body as it
   comes off the network. While a status line and headers arrive, only the read timeout
   (``READ_TIMEOUT_S`` per read) applies: httpx has no overall timeout.
2. Reads the ``stations.dat`` member only, in memory: stored or deflated (other compression
   methods are refused), at most ``MAX_MEMBER_BYTES`` uncompressed and at most
   ``MAX_RATIO`` times its compressed size. Nothing is extracted to disk.
3. Parses the ``@`` header (company, valid from, valid until, version, description) and every
   record, and keeps the stations NS marks as transfer stations with a standard change time of
   at least two minutes. Transfer stations with less are left out (their changes use the mode
   default) and listed in the summary. Characters of the description outside the name
   allowlist become spaces, and the summary says so.
4. Writes the file (atomically, synced to disk) and prints what changed against the previous
   file, shorter change times first.

On any failure it writes nothing and exits non-zero.

``stations.dat`` (code page 1252, ``\\r\\n`` line ends): the header line
``@company,DDMMYYYY,DDMMYYYY,version,description``, then one record per station with ten
comma-separated, space-padded fields. The parser reads field 1 (transfer station: 0 or 1),
field 2 (station code), field 3 (standard change time in minutes), field 4 (maximum change time in
minutes), field 5 (country code) and field 10 (name); it does not read fields 6-9. A file that
decodes as UTF-8 and holds non-ASCII bytes is refused: its encoding is no longer code page 1252.

Usage:
    make ns-change-times            # = uv run python -m sprinter_data.ns.iff
    uv run python -m sprinter_data.ns.iff [--out PATH] [--force]
"""

from __future__ import annotations

import argparse
import email.utils
import hashlib
import io
import lzma
import os
import re
import sys
import tempfile
import time
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final
from zoneinfo import ZoneInfo

import httpx

from sprinter_data.ns.change_times import (
    IFF_CODE,
    LICENCE,
    MIN_CHANGE_S,
    ChangeTime,
    ChangeTimes,
    ChangeTimesError,
    diff_change_times,
    load_change_times,
    render_change_times,
)
from sprinter_data.settings import CHANGE_TIMES_FILE, Settings, load_settings

IFF_URL: Final = "https://data.ndovloket.nl/ns/ns-latest.zip"
STATIONS_MEMBER: Final = "stations.dat"
ENCODING: Final = "cp1252"
MAX_ZIP_BYTES: Final = 64 * 1024 * 1024
MAX_MEMBER_BYTES: Final = 2 * 1024 * 1024
MAX_RATIO: Final = 100
"""Uncompressed size over compressed size; ``stations.dat`` compresses about 4 to 1."""
DOWNLOAD_DEADLINE_S: Final = 300.0
READ_TIMEOUT_S: Final = 30.0
MAX_CHANGE_MIN: Final = 15
GENERIC_USER_AGENT: Final = "sprinter/0.1 (self-hosted journey planner; NS change times)"
AGREEMENT_VAR: Final = "SPRINTER_NDOV_AGREEMENT"
SOURCE_LICENCE: Final = f"{LICENCE} (NS IFF via NDOV Loket under GOVI agreement art. 3.1)"
AMS: Final = ZoneInfo("Europe/Amsterdam")
_ALLOWED_COMPRESSION: Final = frozenset({zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})
_ETAG: Final = re.compile(r'^(W/)?"[\x21\x23-\x2b\x2d-\x3a\x3c-\x7e]{0,120}"$')
"""An ETag as RFC 9110 writes it, without , or ; (the file's comment lines hold neither)."""
_NOT_IN_DESCRIPTION: Final = re.compile(r"[^A-Za-zÀ-ÿ0-9 .()/-]")
MAX_DESCRIPTION_CHARS: Final = 80
_STORED_TIME: Final = "%Y-%m-%dT%H:%M:%SZ"


class IffError(RuntimeError):
    """The download or ``stations.dat`` can't be trusted; nothing is written."""


class AgreementError(RuntimeError):
    """``SPRINTER_NDOV_AGREEMENT`` is not ``signed``."""


@dataclass(frozen=True)
class IffHeader:
    company: str
    valid_from: date
    valid_until: date
    version: str
    description: str
    description_cleaned: bool = False
    """Characters outside the allowlist were replaced by spaces."""


@dataclass(frozen=True)
class IffStation:
    code: str
    name: str
    transfer: bool
    change_min: int
    max_change_min: int
    country: str


@dataclass(frozen=True)
class IffStations:
    header: IffHeader
    stations: tuple[IffStation, ...]


@dataclass(frozen=True)
class Download:
    content: bytes
    etag: str | None
    last_modified: datetime | None


# ---- the zip and stations.dat ----------------------------------------------------------------


def read_member(
    zip_bytes: bytes, name: str = STATIONS_MEMBER, *, limit: int = MAX_MEMBER_BYTES
) -> bytes:
    """The bytes of the one member called exactly ``name`` (no path), read in memory."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except (zipfile.BadZipFile, ValueError) as exc:
        raise IffError("the download is not a zip file") from exc
    with zf:
        matches = [info for info in zf.infolist() if info.filename == name]
        if not matches:
            raise IffError(f"{name} is missing from the zip")
        if len(matches) > 1:
            raise IffError(f"{name} appears {len(matches)} times in the zip")
        info = matches[0]
        if info.is_dir() or info.flag_bits & 0x1:
            raise IffError(f"{name} is a directory or encrypted")
        # Only stored and deflated members: zipfile inflates deflate in bounded steps, but it
        # decompresses whole bzip2 and LZMA blocks before any read limit applies.
        if info.compress_type not in _ALLOWED_COMPRESSION:
            raise IffError(f"{name} uses compression method {info.compress_type}, not deflate")
        if info.file_size > limit:
            raise IffError(f"{name} is {info.file_size} bytes uncompressed; the limit is {limit}")
        if info.file_size > MAX_RATIO * max(info.compress_size, 1):
            raise IffError(f"{name} claims to compress more than {MAX_RATIO} to 1")
        try:
            with zf.open(info) as fh:
                data = fh.read(limit + 1)
        except (
            zipfile.BadZipFile,
            NotImplementedError,
            RuntimeError,
            EOFError,
            zlib.error,
            lzma.LZMAError,
            MemoryError,
        ) as exc:
            raise IffError(f"{name} can't be read: {type(exc).__name__}: {exc}") from exc
    if len(data) > limit:
        raise IffError(f"{name} is larger than {limit} bytes uncompressed")
    return data


def _minutes(value: str, at: str, what: str) -> int:
    text = value.strip()
    if not text.isascii() or not text.isdigit() or not 0 <= int(text) <= MAX_CHANGE_MIN:
        raise IffError(f"{at}: {what} {value.strip()[:8]!r} is not 0-{MAX_CHANGE_MIN} minutes")
    return int(text)


def _date(value: str, at: str) -> date:
    text = value.strip()
    try:
        if len(text) != 8 or not text.isascii() or not text.isdigit():
            raise ValueError(text)
        return date(int(text[4:]), int(text[2:4]), int(text[:2]))
    except ValueError as exc:
        raise IffError(f"{at}: {value.strip()[:10]!r} is not a DDMMYYYY date") from exc


def _header(line: str) -> IffHeader:
    fields = line.split(",", 4)
    if not line.startswith("@") or len(fields) != 5:
        raise IffError("line 1: expected the header @company,from,until,version,description")
    company, version = fields[0][1:].strip(), fields[3].strip()
    if not (company.isascii() and company.isdigit() and version.isascii() and version.isdigit()):
        raise IffError("line 1: company and version must be numbers")
    raw = " ".join(fields[4].split())
    # The description goes into a comment line of the published file: only the characters a
    # station name may hold, so no spreadsheet separator (, ; tab) and no quote reach it.
    description = " ".join(_NOT_IN_DESCRIPTION.sub(" ", raw).split())[:MAX_DESCRIPTION_CHARS]
    header = IffHeader(
        company=company,
        valid_from=_date(fields[1], "line 1"),
        valid_until=_date(fields[2], "line 1"),
        version=str(int(version)),
        description=description.strip() or "(none)",
        description_cleaned=description != raw,
    )
    if header.valid_until < header.valid_from:
        raise IffError("line 1: the validity ends before it starts")
    return header


def parse_stations_dat(data: bytes) -> IffStations:
    """Parse and validate ``stations.dat``. Raises IffError naming the line on any doubt."""
    if not data.isascii():
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            pass
        else:
            raise IffError(f"{STATIONS_MEMBER} is UTF-8, not {ENCODING}: check its encoding")
    lines = [line.removesuffix(b"\r") for line in data.split(b"\n")]
    while lines and not lines[-1]:
        lines.pop()
    if not lines:
        raise IffError(f"{STATIONS_MEMBER} is empty")
    try:
        text = [line.decode(ENCODING) for line in lines]
    except UnicodeDecodeError as exc:
        raise IffError(f"{STATIONS_MEMBER} is not {ENCODING} text") from exc
    header = _header(text[0])
    stations: list[IffStation] = []
    seen: set[str] = set()
    for number, line in enumerate(text[1:], start=2):
        at = f"line {number}"
        fields = line.split(",", 9)
        if len(fields) != 10:
            raise IffError(f"{at}: expected 10 fields, found {len(fields)}")
        flag, code, name = fields[0].strip(), fields[1].strip(), fields[9].strip()
        if flag not in {"0", "1"}:
            raise IffError(f"{at}: transfer flag {flag[:4]!r} is not 0 or 1")
        if not IFF_CODE.fullmatch(code):
            raise IffError(f"{at}: station code {code[:12]!r} is not 1-8 of a-z 0-9")
        if code in seen:
            raise IffError(f"{at}: station code {code!r} appears twice")
        seen.add(code)
        change, longest = _minutes(fields[2], at, "change time"), _minutes(fields[3], at, "maximum")
        if longest < change:
            raise IffError(f"{at}: maximum change time is below the standard change time")
        if not name or len(name) > 64 or not name.isprintable():
            raise IffError(f"{at}: station name of {code!r} is empty or not plain text")
        stations.append(IffStation(code, name, flag == "1", change, longest, fields[4].strip()[:8]))
    return IffStations(header, tuple(stations))


def change_times_from_iff(iff: IffStations) -> list[ChangeTime]:
    """The file's rows: transfer stations with a standard change time of at least
    ``MIN_CHANGE_S``. Transfer stations with less are left out (``too_short``); their changes use
    the mode default."""
    return sorted(
        (
            ChangeTime(s.code, s.name, s.change_min * 60)
            for s in iff.stations
            if s.transfer and s.change_min * 60 >= MIN_CHANGE_S
        ),
        key=lambda r: r.code,
    )


def too_short(iff: IffStations) -> list[IffStation]:
    """Transfer stations left out of the file: a standard change time under ``MIN_CHANGE_S``."""
    return sorted(
        (s for s in iff.stations if s.transfer and s.change_min * 60 < MIN_CHANGE_S),
        key=lambda s: s.code,
    )


# ---- download ------------------------------------------------------------------------------


def _https_only(request: httpx.Request) -> None:
    if request.url.scheme != "https":
        raise IffError(f"refusing a non-https URL ({request.url.scheme})")


def etag_or_none(value: str | None) -> str | None:
    """An ETag safe to send and to keep in a comment line, or None."""
    if value is None:
        return None
    value = value.strip()
    return value if _ETAG.fullmatch(value) else None


def last_modified_or_none(value: str | None) -> datetime | None:
    """An HTTP date (``Tue, 08 Dec 2026 13:20:07 GMT``) as an aware UTC datetime, or None."""
    if value is None or len(value) > 64 or not value.isascii():
        return None
    try:
        parsed = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def stored_time_or_none(value: str | None) -> datetime | None:
    """A time as the file's comment lines store it (``2026-12-08T13:20:07Z``), or None."""
    if value is None:
        return None
    try:
        return datetime.strptime(value, _STORED_TIME).replace(tzinfo=UTC)
    except ValueError:
        return None


def download(
    url: str = IFF_URL,
    *,
    etag: str | None = None,
    last_modified: datetime | None = None,
    limit: int = MAX_ZIP_BYTES,
    deadline_s: float = DOWNLOAD_DEADLINE_S,
    clock: Callable[[], float] = time.monotonic,
    transport: httpx.BaseTransport | None = None,
) -> Download | None:
    """GET ``url`` into memory; None when the server answers 304 Not Modified."""
    if not url.startswith("https://"):
        raise IffError("refusing a non-https URL")
    headers = {"Accept-Encoding": "identity"}
    valid_etag = etag_or_none(etag)
    if valid_etag:
        headers["If-None-Match"] = valid_etag
    if last_modified is not None:
        headers["If-Modified-Since"] = email.utils.format_datetime(
            last_modified.astimezone(UTC), usegmt=True
        )
    started = clock()

    def in_time(_: object = None) -> None:
        if clock() - started > deadline_s:
            raise IffError(f"the download took longer than {deadline_s:.0f} s")

    with (
        httpx.Client(
            headers={"User-Agent": GENERIC_USER_AGENT},
            timeout=httpx.Timeout(READ_TIMEOUT_S, connect=15.0),
            follow_redirects=True,
            trust_env=False,
            # Before every request (redirects too) and when each response's headers arrive.
            event_hooks={"request": [_https_only, in_time], "response": [in_time]},
            transport=transport,
        ) as client,
        client.stream("GET", url, headers=headers) as response,
    ):
        if response.status_code == 304:
            return None
        if response.status_code != 200:
            raise IffError(f"NDOV answered HTTP {response.status_code}")
        encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
        if encoding != "identity":
            raise IffError(f"NDOV sent Content-Encoding {encoding[:20]!r}; only identity is read")
        declared = response.headers.get("Content-Length", "")
        if declared.isascii() and declared.isdigit() and int(declared) > limit:
            raise IffError(f"the download is {declared} bytes; the limit is {limit}")
        buf = bytearray()
        # Only identity is accepted above, so iter_bytes decodes nothing, and without a chunk
        # size it yields every chunk as it comes off the network: the deadline is checked after
        # each of them, however small.
        for chunk in response.iter_bytes():
            buf += chunk
            if len(buf) > limit:
                raise IffError(f"the download is larger than {limit} bytes")
            in_time()
        return Download(
            bytes(buf),
            etag_or_none(response.headers.get("ETag")),
            last_modified_or_none(response.headers.get("Last-Modified")),
        )


# ---- the command ---------------------------------------------------------------------------


def require_agreement(settings: Settings) -> None:
    value = (settings.sprinter_ndov_agreement or "").strip().lower()
    if value != "signed":
        raise AgreementError(
            f"{AGREEMENT_VAR} is not 'signed'. This command downloads NS IFF from NDOV Loket, "
            "which needs a signed GOVI/NDOV agreement; self-hosting does not need it "
            "(data/official/README.md)."
        )


def comment_lines(iff: IffHeader, dl: Download, sha256: str, url: str, now: datetime) -> list[str]:
    """The file's comment lines. None holds a comma (``check_comment``)."""
    lines = [
        "NS standard change time per station (IFF stations.dat) in seconds: transfer stations",
        "with a change time of at least two minutes. Refresh: make ns-change-times.",
        f"Source: {url}",
        f"IFF validity: {iff.valid_from.isoformat()} to {iff.valid_until.isoformat()} | "
        f"version {iff.version} | company {iff.company} | {iff.description}",
        f"Retrieved: {now.astimezone(UTC).strftime(_STORED_TIME)}",
        f"Zip sha256: {sha256}",
    ]
    if dl.etag:
        lines.append(f"ETag: {dl.etag}")
    if dl.last_modified:
        lines.append(f"Last-Modified: {dl.last_modified.strftime(_STORED_TIME)}")
    lines.append(SOURCE_LICENCE)
    return lines


def _write_atomically(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)  # a committed, public file
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _existing(path: Path) -> ChangeTimes | None:
    if not path.exists():
        return None
    try:
        return load_change_times(path)
    except (ChangeTimesError, OSError) as exc:
        print(f"note: the existing file is not valid and will be replaced ({exc})")
        return None


def _summary(
    iff: IffStations, rows: list[ChangeTime], old: ChangeTimes | None, now: datetime
) -> list[str]:
    h = iff.header
    transfer = [s for s in iff.stations if s.transfer]
    skipped = too_short(iff)
    minutes: dict[int, int] = {}
    for r in rows:
        minutes[r.change_s // 60] = minutes.get(r.change_s // 60, 0) + 1
    out = [
        f"IFF version {h.version}, valid {h.valid_from} to {h.valid_until} ({h.description})",
        f"{len(iff.stations)} stations, {len(transfer)} transfer stations; {len(rows)} written",
        "  by change time: " + ", ".join(f"{m} min: {n}" for m, n in sorted(minutes.items())),
    ]
    today = now.astimezone(AMS).date()
    if not h.valid_from <= today <= h.valid_until:
        out.append(f"WARNING: this IFF is not valid today ({today}); check NDOV's file")
    if h.description_cleaned:
        out.append(
            "  the IFF description was cleaned: characters a station name may not hold became "
            "spaces (and it is cut at 80)"
        )
    if skipped:
        listed = ", ".join(f"{s.code} ({s.change_min} min)" for s in skipped)
        out.append(f"  transfer stations under 2 min, not written (mode default): {listed}")
    if old is None:
        out.append("no previous file: every station is new")
        return out
    d = diff_change_times(old.rows, rows)
    shorter = [(a, b) for a, b in d.changed if b.change_s < a.change_s]
    longer = [(a, b) for a, b in d.changed if b.change_s > a.change_s]
    if shorter:
        out.append(
            f"SHORTER change times at {len(shorter)} stations: pass 1 and every fallback will "
            "accept quicker changes there; review them"
        )
    out += [f"  SHORTER  {a.code} ({b.name}) {a.change_s} s → {b.change_s} s" for a, b in shorter]
    if d.empty:
        out.append("no differences against the previous file")
    out += [f"  added    {r.code} ({r.name}) {r.change_s} s" for r in d.added]
    out += [f"  removed  {r.code} ({r.name}) {r.change_s} s" for r in d.removed]
    out += [f"  longer   {a.code} ({b.name}) {a.change_s} s → {b.change_s} s" for a, b in longer]
    out += [f"  renamed  {a.code} {a.name} → {b.name}" for a, b in d.renamed]
    out.append(
        f"added {len(d.added)}, removed {len(d.removed)}, shorter {len(shorter)}, "
        f"longer {len(longer)}, renamed {len(d.renamed)}"
    )
    return out


def refresh(
    out: Path,
    settings: Settings,
    *,
    url: str = IFF_URL,
    force: bool = False,
    now: datetime,
    transport: httpx.BaseTransport | None = None,
) -> list[str]:
    """Download, check and write the file; returns the summary lines. Raises AgreementError,
    IffError, ChangeTimesError or httpx.HTTPError, and then writes nothing."""
    require_agreement(settings)
    old = _existing(out)
    etag: str | None = None
    last_modified: datetime | None = None
    if old is not None and not force:
        # Read back from the file: download() checks the ETag again, and a Last-Modified that is
        # not in the stored format is not sent.
        etag = old.comment_value("ETag")
        last_modified = stored_time_or_none(old.comment_value("Last-Modified"))
    dl = download(url, etag=etag, last_modified=last_modified, transport=transport)
    if dl is None:
        return ["NS IFF is unchanged since the file was written (HTTP 304); nothing written"]
    sha256 = hashlib.sha256(dl.content).hexdigest()
    if old is not None and not force and old.comment_value("Zip sha256") == sha256:
        return ["NS IFF is the zip the file was written from; nothing written"]
    iff = parse_stations_dat(read_member(dl.content))
    rows = change_times_from_iff(iff)
    data = render_change_times(rows, comment_lines(iff.header, dl, sha256, url, now))
    _write_atomically(out, data)
    return [*_summary(iff, rows, old, now), f"wrote {out}"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Refresh NS's standard change time per station from NS IFF (NDOV Loket)."
    )
    parser.add_argument("--out", type=Path, default=CHANGE_TIMES_FILE)
    parser.add_argument("--url", default=IFF_URL)
    parser.add_argument(
        "--force", action="store_true", help="download and write even if NDOV reports no change"
    )
    args = parser.parse_args(argv)
    try:
        lines = refresh(args.out, load_settings(), url=args.url, force=args.force, now=_now())
    except AgreementError as exc:
        print(f"ns-change-times refused: {exc}", file=sys.stderr)
        return 2
    except (IffError, ChangeTimesError, OSError) as exc:
        print(f"ns-change-times failed, nothing written: {exc}", file=sys.stderr)
        return 1
    except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError) as exc:
        print(f"ns-change-times failed, nothing written: HTTP: {exc}", file=sys.stderr)
        return 1
    except (UnicodeError, lzma.LZMAError, MemoryError) as exc:
        print(
            f"ns-change-times failed, nothing written: {type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1
    print("\n".join(lines))
    return 0


def _now() -> datetime:
    return datetime.now(UTC)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
