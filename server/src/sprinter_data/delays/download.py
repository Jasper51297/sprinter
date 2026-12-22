"""Download monthly Rijden de Treinen train-archive files (CC BY 4.0) into ``data/raw/rdt/``.

Files: ``https://opendata.rijdendetreinen.nl/public/services/services-YYYY-MM.csv.gz`` (about
30 MB each), listed on https://www.rijdendetreinen.nl/en/open-data/train-archive. A month is
"complete" once its file is published (around the 4th of the next month), so we start at the
previous month and step back past months that are not published yet (HTTP 404).

Existing files are kept (the archive of a past month does not change); downloads go to a
``.part`` file first so an interrupted run never leaves a truncated archive behind. Every read
has a timeout, and all downloads of one call together have a deadline (``DEADLINE_S``), so a
connection that trickles never holds the monthly job for ever.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Final

import httpx

BASE_URL: Final = "https://opendata.rijdendetreinen.nl/public/services"
USER_AGENT: Final = "sprinter/0.1 (self-hosted journey planner; monthly delay-model fit)"
DEADLINE_S: Final = 1800.0
"""All downloads of one ``ensure_recent_months`` call (about 30 MB a month) end within this."""


def month_before(month: str) -> str:
    year, mon = (int(x) for x in month.split("-"))
    return f"{year - 1}-12" if mon == 1 else f"{year}-{mon - 1:02d}"


def previous_months(today: date, count: int) -> list[str]:
    """``count`` months before ``today``'s month, most recent first."""
    months: list[str] = []
    current = f"{today.year}-{today.month:02d}"
    for _ in range(count):
        current = month_before(current)
        months.append(current)
    return months


def archive_url(month: str) -> str:
    return f"{BASE_URL}/services-{month}.csv.gz"


def archive_path(raw_dir: Path, month: str) -> Path:
    return raw_dir / f"services-{month}.csv.gz"


def _past(deadline: float, clock: Callable[[], float]) -> None:
    if clock() > deadline:
        raise TimeoutError("Rijden de Treinen download took longer than its deadline")


def _download(
    client: httpx.Client,
    url: str,
    target: Path,
    deadline: float,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    """Stream ``url`` into ``target``. Returns False on 404 (not published yet). Raises
    ``TimeoutError`` when ``clock`` passes ``deadline`` (the ``.part`` file stays behind and is
    written anew by the next run)."""
    part = target.with_suffix(target.suffix + ".part")
    _past(deadline, clock)
    with client.stream("GET", url) as response:
        if response.status_code == 404:
            return False
        response.raise_for_status()
        with part.open("wb") as fh:
            for chunk in response.iter_bytes(1 << 20):
                _past(deadline, clock)
                fh.write(chunk)
    part.replace(target)
    return True


def ensure_recent_months(
    raw_dir: Path,
    today: date,
    *,
    count: int = 3,
    max_lookback: int = 3,
    transport: httpx.BaseTransport | None = None,
    deadline_s: float = DEADLINE_S,
    clock: Callable[[], float] = time.monotonic,
) -> list[str]:
    """Make sure the ``count`` most recent published months are in ``raw_dir``.

    Returns the months (oldest first). Raises if fewer than ``count`` can be found within
    ``count + max_lookback`` months, or if a month is missing (HTTP 404) after a more recent
    published one, and ``TimeoutError`` when the downloads take longer than ``deadline_s``.
    """
    deadline = clock() + deadline_s
    raw_dir.mkdir(parents=True, exist_ok=True)
    found: list[str] = []
    candidates = previous_months(today, count + max_lookback)
    with httpx.Client(
        headers={"User-Agent": USER_AGENT},
        timeout=httpx.Timeout(60.0, connect=15.0),
        follow_redirects=True,
        transport=transport,
    ) as client:
        for month in candidates:
            if len(found) == count:
                break
            target = archive_path(raw_dir, month)
            if target.exists() or _download(client, archive_url(month), target, deadline, clock):
                found.append(month)
            elif found:
                # A gap after a published month would mean a hole in the archive, not "not yet".
                raise RuntimeError(f"archive month {month} is missing (HTTP 404)")
    if len(found) < count:
        raise RuntimeError(f"only {len(found)} published months found: {sorted(found)}")
    return sorted(found)
