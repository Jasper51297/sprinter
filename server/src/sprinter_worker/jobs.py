"""Worker jobs: nightly timetable snapshot, archive housekeeping, monthly delay-model refits.

Each job is a plain function (run in a thread by the scheduler) so it can be tested and run by
hand. Upstream etiquette: every download sends an identifying User-Agent, and the GTFS download
is a conditional GET.

The snapshot build reads NS's standard change times from the committed file
(``DataPaths.change_times``, decision D28); the worker never downloads them. When that file is
missing or invalid, it logs a warning and builds the timetable with every station's change time
unknown, so pass 1 uses the defaults of ``config/modes.yaml``.

Archive housekeeping also writes the line delay summary of each of the last ``WINDOW_DAYS``
service days whose summary is missing or older than its archive files, one day at a time, with
the GTFS feed the nightly job downloaded. The monthly refit fits the rail model from Rijden de
Treinen and the metro, tram and bus model from those summaries (decision R5).
"""

from __future__ import annotations

import json
import logging
import shutil
import time
from contextlib import AbstractContextManager, nullcontext
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final

import httpx

from sprinter_contracts.modes import load_mode_config
from sprinter_data.delays.download import archive_path, ensure_recent_months
from sprinter_data.delays.fit import build_model, write_model
from sprinter_data.delays.line_file import write_line_model
from sprinter_data.delays.line_fit import (
    build_line_model,
    coverage,
    ensure_summaries,
    read_feed_lines,
    window,
)
from sprinter_data.ns.change_times import ChangeTimes, ChangeTimesError, load_change_times
from sprinter_data.realtime.archive import compact_day
from sprinter_data.realtime.poller import user_agent
from sprinter_data.settings import DataPaths
from sprinter_data.snapshot.build import BUILDER_VERSION, build_snapshot, file_sha256

GTFS_URL: Final = "https://gtfs.ovapi.nl/nl/gtfs-nl.zip"
FEED_NAME: Final = "gtfs-nl.zip"
DEFAULT_SNAPSHOT_DAYS: Final = 5
KEEP_SNAPSHOTS: Final = 2

log = logging.getLogger("sprinter.worker")


def download_feed(
    paths: DataPaths,
    contact: str,
    *,
    url: str = GTFS_URL,
    transport: httpx.BaseTransport | None = None,
) -> Path:
    """Fetch the national GTFS feed if it changed (If-Modified-Since / If-None-Match from the
    previous download). Returns the local zip."""
    paths.feeds.mkdir(parents=True, exist_ok=True)
    target = paths.feeds / FEED_NAME
    meta_path = paths.feeds / "gtfs-nl.meta.json"
    headers = {"User-Agent": user_agent(contact)}
    if target.is_file() and meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("last_modified"):
            headers["If-Modified-Since"] = str(meta["last_modified"])
        if meta.get("etag"):
            headers["If-None-Match"] = str(meta["etag"])
    part = target.with_suffix(".zip.part")
    with (
        httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0), transport=transport) as client,
        client.stream("GET", url, headers=headers) as response,
    ):
        if response.status_code == 304:
            log.info("GTFS feed unchanged")
            return target
        response.raise_for_status()
        with part.open("wb") as fh:
            for chunk in response.iter_bytes(1 << 20):
                fh.write(chunk)
        meta = {
            "etag": response.headers.get("ETag"),
            "last_modified": response.headers.get("Last-Modified"),
        }
    part.replace(target)
    meta_path.write_text(json.dumps(meta) + "\n", encoding="utf-8")
    log.info("GTFS feed downloaded")
    return target


def write_current_pointer(paths: DataPaths, snapshot_id: str) -> None:
    tmp = paths.current_snapshot.with_suffix(".tmp")
    tmp.write_text(json.dumps({"snapshot_id": snapshot_id, "dir": snapshot_id}) + "\n", "utf-8")
    tmp.replace(paths.current_snapshot)


def current_snapshot_dir(paths: DataPaths) -> Path | None:
    try:
        pointer = json.loads(paths.current_snapshot.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    folder = paths.snapshots / str(pointer.get("dir", ""))
    return folder if (folder / "manifest.json").is_file() else None


def official_change_times(paths: DataPaths) -> ChangeTimes | None:
    """The committed change-times file, or None (with a warning) when it is missing or invalid."""
    try:
        return load_change_times(paths.change_times)
    except (ChangeTimesError, OSError) as exc:
        log.warning("official change times not used; pass 1 uses the mode defaults: %s", exc)
        return None


def change_times_tag(change_times: ChangeTimes | None) -> str:
    """The last part of a snapshot id: which change-times file the snapshot was built with."""
    return "ctnone" if change_times is None else f"ct{change_times.sha256[:8]}"


def modes_tag(modes: Path) -> str:
    """The part of a snapshot id that names the mode configuration it was built with: ``m`` and
    the first 8 hex digits of the file's sha256. Raises OSError when the file cannot be read."""
    return f"m{file_sha256(modes)[:8]}"


def build_tag(change_times: ChangeTimes | None, modes: Path) -> str:
    """The end of a snapshot id: the snapshot builder's version, the mode configuration file and
    the change-times file (``b7-m1a2b3c4d-ct1a2b3c4d``)."""
    return f"b{BUILDER_VERSION}-{modes_tag(modes)}-{change_times_tag(change_times)}"


def needs_snapshot(paths: DataPaths) -> bool:
    """True when there is no current snapshot, or the current one was built by another version
    of the snapshot builder, with another mode configuration than ``paths.modes`` holds, or with
    another change-times file than ``paths.change_times`` holds (e.g. after a new image). Also
    True when the mode configuration cannot be read: the build then fails and logs why."""
    folder = current_snapshot_dir(paths)
    if folder is None:
        return True
    try:
        tag = build_tag(official_change_times(paths), paths.modes)
    except OSError:
        return True
    return not folder.name.endswith(f"-{tag}")


def build_daily_snapshot(
    paths: DataPaths, feed_zip: Path, today: date, *, days: int = DEFAULT_SNAPSHOT_DAYS
) -> str:
    """Build the snapshot for ``days`` service days from today (if not built yet), make it
    current. The day count, the feed's sha256, the builder's version and the sha256 of the mode
    configuration and of the change-times file are part of the id, so a change in any of them
    builds a new one."""
    sha = file_sha256(feed_zip)
    change_times = official_change_times(paths)
    snapshot_id = f"nl-{today:%Y%m%d}-{days}d-{sha[:12]}-{build_tag(change_times, paths.modes)}"
    out = paths.snapshots / snapshot_id
    if not (out / "manifest.json").is_file():
        work = paths.runtime / "tmp"
        work.mkdir(parents=True, exist_ok=True)
        staging = paths.snapshots / f".{snapshot_id}.building"
        shutil.rmtree(staging, ignore_errors=True)
        build_snapshot(
            feed_zip,
            staging,
            modes=load_mode_config(paths.modes),
            dates=[today + timedelta(days=i) for i in range(days)],
            snapshot_id=snapshot_id,
            created_at=int(time.time()),
            workdir=work,
            change_times=change_times,
        )
        staging.replace(out)
    write_current_pointer(paths, snapshot_id)
    prune_snapshots(paths, keep=snapshot_id)
    log.info("snapshot %s is current", snapshot_id)
    return snapshot_id


def prune_snapshots(paths: DataPaths, *, keep: str) -> None:
    """Keep the current snapshot and the most recent previous one; delete older ones."""
    dirs = sorted(
        (p for p in paths.snapshots.iterdir() if p.is_dir() and not p.name.startswith(".")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    others = [p.name for p in dirs if p.name != keep][: KEEP_SNAPSHOTS - 1]
    survivors = {keep, *others}
    for p in dirs:
        if p.name not in survivors:
            shutil.rmtree(p, ignore_errors=True)


def archive_housekeeping(paths: DataPaths, today: date, *, feed: Path | None = None) -> None:
    """Compact the realtime archive partitions of the two days before ``today``; with the GTFS
    ``feed``, then write the missing or outdated line delay summaries of the fit's window. A
    failure there is logged and leaves them for the next night (or the monthly fit)."""
    for back in (1, 2):
        compact_day(paths.archive, today - timedelta(days=back))
    if feed is None:
        return
    try:
        done = ensure_summaries(paths.archive, window(today), read_feed_lines(feed))
    except Exception as exc:  # e.g. an unreadable feed: the timetable job must still finish
        log.warning("line delay summaries not written (%s)", type(exc).__name__)
        return
    if done:
        log.info("line delays summarised for %d service days", len(done))


def refit_delay_model(
    paths: DataPaths,
    today: date,
    *,
    months: int = 3,
    heavy: AbstractContextManager[object] | None = None,
) -> None:
    """Download the Rijden de Treinen months that are missing (network, outside ``heavy``),
    then fit and write the rail model while holding ``heavy`` (the worker's heavy-job lock)."""
    found = ensure_recent_months(paths.rdt, today, count=months)
    with heavy if heavy is not None else nullcontext():
        model = build_model(
            [archive_path(paths.rdt, m) for m in found],
            built_at=int(datetime.now(UTC).timestamp()),
        )
        write_model(model, paths.delay_model)
    log.info("delay model refitted for %s", ", ".join(found))


def refit_line_delay_model(paths: DataPaths, today: date) -> None:
    """Fit the metro, tram and bus model from the archive's summaries of the ``WINDOW_DAYS``
    service days before ``today`` (writing missing ones first when the GTFS feed is there) and
    replace ``paths.line_delay_model`` atomically."""
    feed = paths.feeds / FEED_NAME
    header, entries = build_line_model(
        paths.archive,
        today,
        built_at=int(datetime.now(UTC).timestamp()),
        feed_zip=feed if feed.is_file() else None,
    )
    write_line_model(paths.line_delay_model, header, entries)
    modes = coverage(header, entries)["modes"]
    log.info(
        "line delay model refitted from %d service days: %s",
        header.days,
        ", ".join(f"{mode} {info['lines']} lines" for mode, info in modes.items()),
    )
