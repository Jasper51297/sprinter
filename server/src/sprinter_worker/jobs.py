"""Worker jobs: nightly timetable snapshot, archive housekeeping, monthly delay-model refit.

Each job is a plain function (run in a thread by the scheduler) so it can be tested and run by
hand. Upstream etiquette: every download sends an identifying User-Agent, and the GTFS download
is a conditional GET.
"""

from __future__ import annotations

import json
import logging
import shutil
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final

import httpx

from sprinter_contracts.modes import load_mode_config
from sprinter_data.delays.download import archive_path, ensure_recent_months
from sprinter_data.delays.fit import build_model, write_model
from sprinter_data.realtime.archive import compact_day
from sprinter_data.realtime.poller import user_agent
from sprinter_data.settings import DataPaths
from sprinter_data.snapshot.build import build_snapshot, file_sha256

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


def build_daily_snapshot(
    paths: DataPaths, feed_zip: Path, today: date, *, days: int = DEFAULT_SNAPSHOT_DAYS
) -> str:
    """Build the snapshot for ``days`` service days from today (if not built yet), make it
    current. The day count is part of the id, so changing the setting builds a new one."""
    sha = file_sha256(feed_zip)
    snapshot_id = f"nl-{today:%Y%m%d}-{days}d-{sha[:12]}"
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
        )
        staging.replace(out)
    write_current_pointer(paths, snapshot_id)
    prune_snapshots(paths, keep=snapshot_id)
    log.info("snapshot %s is current", snapshot_id)
    return snapshot_id


def prune_snapshots(paths: DataPaths, *, keep: str) -> None:
    """Keep the current snapshot and the most recent previous one (phones may still load it)."""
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


def archive_housekeeping(paths: DataPaths, today: date) -> None:
    """Compact the realtime archive partitions of the two days before ``today``."""
    for back in (1, 2):
        compact_day(paths.archive, today - timedelta(days=back))


def refit_delay_model(paths: DataPaths, today: date, *, months: int = 3) -> None:
    found = ensure_recent_months(paths.rdt, today, count=months)
    model = build_model(
        [archive_path(paths.rdt, m) for m in found], built_at=int(datetime.now(UTC).timestamp())
    )
    write_model(model, paths.delay_model)
    log.info("delay model refitted for %s", ", ".join(found))
