"""Download bookkeeping for the OSM extract (no network: urlopen is monkeypatched)."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from typing import Any

import pytest

from osm_fixtures import OsmXml, to_pbf
from sprinter_data.osm import download


class _Resp(io.BytesIO):
    def __init__(self, body: bytes, status: int = 200, headers: dict[str, str] | None = None):
        super().__init__(body)
        self.status = status
        self.headers = headers or {}

    def __enter__(self) -> _Resp:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class _Dropping(_Resp):
    """A response whose connection drops after ``keep`` bytes."""

    def __init__(self, body: bytes, keep: int, **kw: Any) -> None:
        super().__init__(body, **kw)
        self.keep = keep

    def read(self, size: int | None = -1) -> bytes:
        if self.tell() >= self.keep:
            raise TimeoutError("The read operation timed out")
        return super().read(min(size if size and size > 0 else self.keep, self.keep - self.tell()))


def _fake_server(monkeypatch: pytest.MonkeyPatch, body: bytes, md5: str | None = None) -> list[str]:
    calls: list[str] = []

    def urlopen(req: Any, timeout: int) -> _Resp:
        calls.append(req.full_url)
        assert req.headers["User-agent"] == download.USER_AGENT
        if req.full_url.endswith(".md5"):
            digest = md5 or hashlib.md5(body, usedforsecurity=False).hexdigest()
            return _Resp(f"{digest}  netherlands-latest.osm.pbf\n".encode())
        return _Resp(body)

    monkeypatch.setattr(download.urllib.request, "urlopen", urlopen)
    return calls


def _osm_bytes(tmp_path: Path) -> bytes:
    o = OsmXml()
    o.node(0, 0, {"highway": "elevator"})
    return to_pbf(o.write(tmp_path / "src.osm"), tmp_path / "src.osm.pbf").read_bytes()


def test_downloads_once_and_records_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = _osm_bytes(tmp_path)
    calls = _fake_server(monkeypatch, body)
    out = tmp_path / "osm"
    info = download.ensure_download(out, url="https://example.test/nl.osm.pbf")
    assert calls == ["https://example.test/nl.osm.pbf.md5", "https://example.test/nl.osm.pbf"]
    assert info.sha256 == hashlib.sha256(body).hexdigest()
    assert info.bytes == len(body)
    assert info.osm_timestamp is None  # hand-written XML has no replication header
    meta = json.loads((out / "netherlands-latest.osm.pbf.json").read_text())
    assert meta["sha256"] == info.sha256
    assert download.read_source_info(out / download.PBF_NAME) == info
    # second call: nothing fetched
    assert download.ensure_download(out, url="https://example.test/nl.osm.pbf") == info
    assert len(calls) == 2


def test_md5_mismatch_deletes_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_server(monkeypatch, _osm_bytes(tmp_path), md5="0" * 32)
    out = tmp_path / "osm"
    with pytest.raises(download.DownloadError, match="md5 mismatch"):
        download.ensure_download(out, url="https://example.test/nl.osm.pbf")
    assert not (out / download.PBF_NAME).exists()


def test_refuses_plain_http(tmp_path: Path) -> None:
    with pytest.raises(download.DownloadError, match="non-https"):
        download.ensure_download(tmp_path, url="http://example.test/nl.osm.pbf")


def test_missing_provenance_is_explained(tmp_path: Path) -> None:
    with pytest.raises(download.DownloadError, match="make osm-download"):
        download.read_source_info(tmp_path / download.PBF_NAME)


def test_main_reports_failure(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert download.main(["--out-dir", str(tmp_path), "--url", "http://insecure.test/x.pbf"]) == 1
    assert "non-https" in capsys.readouterr().err


def test_main_prints_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    body = _osm_bytes(tmp_path)
    _fake_server(monkeypatch, body)
    args = ["--out-dir", str(tmp_path / "o"), "--url", "https://example.test/nl.osm.pbf"]
    assert download.main(args) == 0
    assert json.loads(capsys.readouterr().out)["sha256"] == hashlib.sha256(body).hexdigest()


def _ranged_server(
    monkeypatch: pytest.MonkeyPatch, body: bytes, *, drop_at: int, honour_range: bool = True
) -> list[str | None]:
    """Drops the first transfer after ``drop_at`` bytes; answers later range requests with 206."""
    ranges: list[str | None] = []
    monkeypatch.setattr(download.time, "sleep", lambda s: None)

    def urlopen(req: Any, timeout: int) -> _Resp:
        if req.full_url.endswith(".md5"):
            digest = hashlib.md5(body, usedforsecurity=False).hexdigest()
            return _Resp(f"{digest}  x\n".encode())
        rng = req.headers.get("Range")
        ranges.append(rng)
        if len(ranges) == 1:
            return _Dropping(body, drop_at)
        if rng and honour_range:
            start = int(rng.removeprefix("bytes=").removesuffix("-"))
            cr = f"bytes {start}-{len(body) - 1}/{len(body)}"
            return _Resp(body[start:], 206, {"Content-Range": cr})
        return _Resp(body)

    monkeypatch.setattr(download.urllib.request, "urlopen", urlopen)
    return ranges


@pytest.mark.parametrize("honour_range", [True, False])
def test_an_interrupted_transfer_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, honour_range: bool
) -> None:
    body = _osm_bytes(tmp_path)
    ranges = _ranged_server(monkeypatch, body, drop_at=len(body) // 2, honour_range=honour_range)
    monkeypatch.setattr(download, "CHUNK", 7)
    info = download.ensure_download(tmp_path / "osm", url="https://example.test/nl.osm.pbf")
    assert ranges == [None, f"bytes={len(body) // 2}-"]
    assert info.sha256 == hashlib.sha256(body).hexdigest()  # whole either way
    assert not (tmp_path / "osm" / f"{download.PBF_NAME}.part").exists()


def test_a_transfer_that_keeps_dropping_gives_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(download.time, "sleep", lambda s: None)
    monkeypatch.setattr(
        download.urllib.request,
        "urlopen",
        lambda req, timeout: (
            _Resp(b"0" * 32) if req.full_url.endswith(".md5") else _Dropping(b"x" * 100, 0)
        ),
    )
    with pytest.raises(download.DownloadError, match="interrupted 5 times"):
        download.ensure_download(tmp_path, url="https://example.test/nl.osm.pbf")
