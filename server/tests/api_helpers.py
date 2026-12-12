"""Shared setup for the API tests: settings, data directories with snapshots, and an app whose
engine has finished loading."""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from pydantic import SecretStr

from sprinter_api.app import create_app
from sprinter_api.engine_host import EngineHost, HostOptions, Loaded, default_warmup
from sprinter_api.limits import RateLimiter
from sprinter_data.settings import Settings

REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "data/fixtures/snapshots/contract-sample"
SAMPLE_ID = "contract-sample-v1"
FIXTURE_GTFS = REPO / "data/fixtures/timetables/tt2027_20261214/gtfs.zip"
STATIONS = REPO / "data/stations"
DELAY_MODEL = REPO / "data/models/delay-model.json"
TOKEN = "device-token-for-tests"  # noqa: S105 - test fixture, not a secret
TOKEN_SHA = hashlib.sha256(TOKEN.encode()).hexdigest()
AUTH = {"Authorization": f"Bearer {TOKEN}"}
ORIGIN = "https://sprinter.example.org"
NOW = 1_797_250_000  # 2026-12-14 12:26:40 UTC, inside the fixture snapshot's days


def settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "ns_api_key": None,
        "sprinter_device_token_sha256": SecretStr(TOKEN_SHA),
        "sprinter_public_origin": ORIGIN,
        "sprinter_data_dir": tmp_path,
        "sprinter_stations_dir": tmp_path / "no-stations",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def install_snapshot(
    data_dir: Path, source: Path, name: str, snapshot_id: str | None = None
) -> Path:
    """Copy a snapshot directory into the data dir and point ``current.json`` at it. With
    ``snapshot_id``, the copy's manifest carries that id."""
    snapshots = data_dir / "runtime" / "snapshots"
    target = snapshots / name
    if not target.exists():
        shutil.copytree(source, target, ignore=shutil.ignore_patterns("expected.json"))
    if snapshot_id is not None:
        manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
        manifest["snapshot_id"] = snapshot_id
        (target / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (snapshots / "current.json").write_text(
        json.dumps({"snapshot_id": snapshot_id or name, "dir": name}), encoding="utf-8"
    )
    return target


def install_delay_model(data_dir: Path) -> None:
    target = data_dir / "models" / "delay-model.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DELAY_MODEL, target)


_overlay_writes = itertools.count(1)


def write_overlay(data_dir: Path, body: str | dict[str, Any]) -> Path:
    """Write ``overlay.json`` with a modification time no earlier write had (file systems with
    coarse timestamps would otherwise hide quick successive writes)."""
    path = data_dir / "runtime" / "overlay.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")
    stamp = 1_700_000_000_000_000_000 + next(_overlay_writes) * 1_000_000
    os.utime(path, ns=(stamp, stamp))
    return path


@contextmanager
def running_app(
    tmp_path: Path,
    *,
    options: HostOptions | None = None,
    warmup: Callable[[Loaded], None] = default_warmup,
    clock: Callable[[], float] = lambda: NOW,
    limiter: RateLimiter | None = None,
    wait: bool = True,
    **overrides: Any,
) -> Iterator[tuple[TestClient, EngineHost]]:
    """The app on ``tmp_path`` as data dir; with ``wait``, after its first engine load."""
    s = settings(tmp_path, **overrides)
    host = EngineHost(s.paths, options or HostOptions(), clock=clock, warmup=warmup)
    app = create_app(s, engine_host=host, rate_limiter=limiter, clock=clock)
    with TestClient(app, base_url=ORIGIN) as client:
        if wait:
            host.wait_idle(120)
        yield client, host
