"""Download the Geofabrik Netherlands extract once and record what was downloaded.

The extract (~1.4 GB) goes to ``data/raw/osm/`` (gitignored). Next to it, ``<file>.json``
records the source URL, size, sha256 and the OSM replication timestamp from the PBF header;
station artefacts copy the sha256 and timestamp so every path can be traced to its map data.

An existing file is never re-downloaded: delete it to refresh. Geofabrik is a free service, so
this fetches one file, once, with an identifying User-Agent (no contact details). An
interrupted transfer continues where ``<file>.part`` ends (an HTTP range request), up to
``ATTEMPTS`` times with a growing pause; the md5 check against Geofabrik's ``.md5`` file covers
the joined result.

Usage:
    uv run python -m sprinter_data.osm.download [--out-dir data/raw/osm]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import osmium
from pydantic import BaseModel, ConfigDict

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_DIR = REPO_ROOT / "data" / "raw" / "osm"
GEOFABRIK_URL = "https://download.geofabrik.de/europe/netherlands/netherlands-latest.osm.pbf"
PBF_NAME = "netherlands-latest.osm.pbf"
USER_AGENT = "sprinter-station-builder/1 (offline research tool)"
CHUNK = 8 * 1024 * 1024
TIMEOUT_S = 60
ATTEMPTS = 5
PAUSE_S = 10  # before attempt n + 1: n × PAUSE_S


class OsmSource(BaseModel):
    """Provenance of the OSM extract, stored as ``<pbf>.json``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    file: str
    url: str | None
    bytes: int
    sha256: str
    md5: str
    osm_timestamp: str | None


class DownloadError(RuntimeError):
    pass


def _open(url: str, headers: dict[str, str] | None = None) -> urllib.request.Request:
    if not url.startswith("https://"):
        raise DownloadError(f"refusing non-https URL {url!r}")
    return urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})  # noqa: S310 - https only


def _fetch_text(url: str) -> str:
    with urllib.request.urlopen(_open(url), timeout=TIMEOUT_S) as resp:  # noqa: S310 - https only
        return bytes(resp.read()).decode("ascii", errors="replace")


def _stream_to(url: str, dest: Path) -> None:
    """Write ``url`` to ``<dest>.part``, then rename it to ``dest``. A part file left by an
    interrupted transfer is continued with a range request; a server that answers the range
    with the whole file restarts it."""
    part = dest.with_name(dest.name + ".part")
    for attempt in range(1, ATTEMPTS + 1):
        have = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={have}-"} if have else {}
        try:
            with urllib.request.urlopen(_open(url, headers), timeout=TIMEOUT_S) as resp:  # noqa: S310 - https only
                resumed = (
                    have > 0
                    and resp.status == 206
                    and str(resp.headers.get("Content-Range", "")).startswith(f"bytes {have}-")
                )
                with part.open("ab" if resumed else "wb") as fh:
                    while chunk := resp.read(CHUNK):
                        fh.write(chunk)
            part.replace(dest)
            return
        except urllib.error.HTTPError as exc:
            if exc.code != 416 or not have:  # 416: the range starts at or beyond the end
                raise DownloadError(f"HTTP {exc.code} for {url}") from exc
            part.unlink()
        except OSError as exc:  # timeouts and dropped connections
            if attempt == ATTEMPTS:
                raise DownloadError(f"transfer interrupted {ATTEMPTS} times: {exc}") from exc
        time.sleep(attempt * PAUSE_S)
    raise DownloadError(f"no complete transfer of {url} in {ATTEMPTS} attempts")


def file_digests(path: Path) -> tuple[str, str]:
    """(sha256, md5) of a file, streamed. md5 only to compare with Geofabrik's .md5 file."""
    sha = hashlib.sha256()
    md5 = hashlib.md5(usedforsecurity=False)
    with path.open("rb") as fh:
        while chunk := fh.read(CHUNK):
            sha.update(chunk)
            md5.update(chunk)
    return sha.hexdigest(), md5.hexdigest()


def osm_timestamp(path: Path) -> str | None:
    """Replication timestamp from the file header (Geofabrik sets it), e.g. 2026-12-10T21:21:52Z."""
    reader = osmium.io.Reader(str(path), osmium.osm.osm_entity_bits.NOTHING)
    try:
        value = reader.header().get("osmosis_replication_timestamp")
    finally:
        reader.close()
    return value or None


def describe(path: Path, url: str | None) -> OsmSource:
    sha, md5 = file_digests(path)
    return OsmSource(
        file=path.name,
        url=url,
        bytes=path.stat().st_size,
        sha256=sha,
        md5=md5,
        osm_timestamp=osm_timestamp(path),
    )


def source_info_path(pbf: Path) -> Path:
    return pbf.with_name(pbf.name + ".json")


def read_source_info(pbf: Path) -> OsmSource:
    meta = source_info_path(pbf)
    if not meta.exists():
        raise DownloadError(f"{meta} is missing: run `make osm-download` (records the sha256)")
    return OsmSource.model_validate_json(meta.read_text(encoding="utf-8"))


def ensure_download(out_dir: Path = DEFAULT_DIR, url: str = GEOFABRIK_URL) -> OsmSource:
    """Download the extract unless it is already there; (re)write its provenance record."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pbf = out_dir / PBF_NAME
    meta = source_info_path(pbf)
    if pbf.exists() and meta.exists():
        info = OsmSource.model_validate_json(meta.read_text(encoding="utf-8"))
        if info.bytes == pbf.stat().st_size:
            return info
    expected_md5: str | None = None
    if not pbf.exists():
        expected_md5 = _fetch_text(url + ".md5").split()[0].lower()
        _stream_to(url, pbf)
    info = describe(pbf, url)
    if expected_md5 is not None and expected_md5 != info.md5:
        pbf.unlink()
        raise DownloadError(
            f"md5 mismatch: Geofabrik says {expected_md5}, got {info.md5} (the extract may have "
            "changed during an interrupted transfer: run again for a fresh one)"
        )
    meta.write_text(json.dumps(info.model_dump(), indent=2, sort_keys=True) + "\n", "utf-8")
    return info


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download the Geofabrik Netherlands extract.")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--url", default=GEOFABRIK_URL)
    args = parser.parse_args(argv)
    try:
        info = ensure_download(args.out_dir, args.url)
    except (DownloadError, OSError) as exc:
        print(f"osm download failed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(info.model_dump(), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
