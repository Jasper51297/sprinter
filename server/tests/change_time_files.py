"""Synthetic NS change-times files and IFF ``stations.dat`` members for tests (no NS data)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from sprinter_data.ns.change_times import MIN_STATIONS, ChangeTime, render_change_times

# Enough made-up stations to pass the minimum row count; ``zz`` codes do not exist in NS IFF.
FILLER = [ChangeTime(f"zz{i:03d}", f"Station {i}", 240) for i in range(MIN_STATIONS)]
# The NS stations of the synthetic GTFS network in feeds.py.
NETWORK_TIMES = {"rtd": 300, "sdm": 300, "ut": 300}
HEADER = "@100,07122026,11122027,0016,IFF Standaard uit RIF         "


def change_time_rows(times: dict[str, int] | None = None) -> list[ChangeTime]:
    times = NETWORK_TIMES if times is None else times
    return [*FILLER, *(ChangeTime(code, code.upper(), s) for code, s in times.items())]


def write_change_times(path: Path, times: dict[str, int] | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    comments = ["Synthetic test file", "Licence: CC0 1.0 (test data)"]
    path.write_bytes(render_change_times(change_time_rows(times), comments))
    return path


def record(
    code: str,
    name: str,
    minutes: int | str,
    *,
    flag: str = "1",
    longest: int | str | None = None,
    country: str = "NL",
) -> str:
    """One stations.dat record, padded like NS's file."""
    longest = minutes if longest is None else longest
    m = f"{minutes:02d}" if isinstance(minutes, int) else minutes
    x = f"{longest:02d}" if isinstance(longest, int) else longest
    return f"{flag},{code:<7},{m},{x},{country:<4},0000,  ,000000,000000,{name:<30}"


def filler_records() -> list[str]:
    return [record(r.code, r.name, r.change_s // 60) for r in FILLER]


def stations_dat(records: list[str], header: str = HEADER) -> bytes:
    return ("\r\n".join([header, *records]) + "\r\n").encode("cp1252")


def iff_zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, body in members.items():
            zf.writestr(name, body)
    return buf.getvalue()
