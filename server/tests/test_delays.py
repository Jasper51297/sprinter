"""Delay model: fitting from a tiny synthetic Rijden de Treinen CSV, and the archive downloader."""

from __future__ import annotations

import gzip
import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from sprinter_contracts.delay_model import DelayLevel, DelayModel
from sprinter_data.delays import download, fit

HEADER = (
    "Service:RDT-ID,Service:Date,Service:Type,Service:Company,Service:Train number,"
    "Service:Completely cancelled,Service:Partly cancelled,Service:Maximum delay,Stop:RDT-ID,"
    "Stop:Station code,Stop:Station name,Stop:Arrival time,Stop:Arrival delay,"
    "Stop:Arrival cancelled,Stop:Departure time,Stop:Departure delay,Stop:Departure cancelled,"
    "Stop:Platform change,Stop:Planned platform,Stop:Actual platform"
)


def row(
    train: str,
    station: str,
    arrival: str,
    delay: str,
    *,
    cancelled: str = "false",
    change: str = "false",
) -> str:
    return (
        f"1,2026-11-02,Intercity,NS,{train},false,false,0,9,{station},Name,{arrival},{delay},"
        f"{cancelled},,,,{change},5,{'7' if change == 'true' else '5'}"
    )


# Mon 2026-11-02 is a weekday; Sat 2026-11-07 is weekend. Times are local (+01:00).
ROWS = [
    row("3567", "UT", "2026-11-02T08:00:00+01:00", "0"),  # weekday-peak, bin 2 [0,60)
    row("3567", "UT", "2026-11-02T08:59:00+01:00", "1"),  # weekday-peak, bin 3
    row("3567", "UT", "2026-11-02T09:00:00+01:00", "2", change="true"),  # offpeak (09:00 excl.)
    row("3567", "UT", "2026-11-02T16:00:00+01:00", "200"),  # peak; 12000 s clipped to last bin
    row("3567", "UT", "2026-11-07T08:00:00+01:00", "5"),  # weekend, 300 s -> bin [300,420)
    row("28527", "RTD", "2026-11-02T12:00:00+01:00", "0"),  # series 28500
    row("abc", "RTD", "2026-11-02T12:00:00+01:00", "0"),  # no series, still counted for station
    row("3567", "UT", "2026-11-02T10:00:00+01:00", "3", cancelled="true"),  # cancelled: skipped
    "1,2026-11-02,IC,NS,3567,false,false,0,9,ASD,Name,,,,2026-11-02T07:00:00+01:00,0,false,"
    "false,1,1",  # origin stop without arrival: skipped
]


def write_csv(path: Path, rows: list[str], *, gz: bool = True) -> Path:
    text = "\n".join([HEADER, *rows]) + "\n"
    if gz:
        path.write_bytes(gzip.compress(text.encode()))
    else:
        path.write_text(text, encoding="utf-8")
    return path


def test_samples_keys_buckets_and_bins(tmp_path: Path) -> None:
    raw = fit.read_archive(write_csv(tmp_path / "services-2026-11.csv.gz", ROWS))
    df = fit.samples(raw).sort("station", "bin")
    assert df.height == 7
    ut = df.filter(df["station"] == "ut").sort("bin")
    assert ut["bucket"].to_list() == [
        "weekday-peak",
        "weekday-peak",
        "weekday-offpeak",
        "weekend",
        "weekday-peak",
    ]
    assert ut["bin"].to_list() == [2, 3, 4, 7, 11]
    assert ut["platform_change"].to_list() == [False, False, True, False, False]
    rtd = df.filter(df["station"] == "rtd")
    assert set(rtd["series"].to_list()) == {"28500", None}


def test_fit_levels_and_min_n(tmp_path: Path) -> None:
    raw = fit.read_archive(write_csv(tmp_path / "services-2026-11.csv", ROWS, gz=False))
    df = fit.samples(raw)
    entries = fit.fit(df, min_n=1)
    by_level: dict[DelayLevel, list[fit.DelayEntry]] = {}
    for e in entries:
        by_level.setdefault(e.level, []).append(e)
    glob = by_level[DelayLevel.GLOBAL][0]
    assert glob.n == 7
    assert glob.p_platform_change is None
    station = {e.station: e for e in by_level[DelayLevel.STATION]}
    assert station["ut"].n == 5
    assert station["ut"].p_platform_change == 0.2
    assert station["rtd"].n == 2
    ssb = {(e.series, e.station, e.bucket) for e in by_level[DelayLevel.SERIES_STATION_BUCKET]}
    assert ("28500", "rtd", "weekday-offpeak") in ssb
    assert ("3500", "ut", "weekday-peak") in ssb
    assert all(e.p_platform_change is None for e in by_level[DelayLevel.SERIES_STATION_BUCKET])
    # With the real threshold only the global entry survives.
    strict = fit.fit(df)
    assert [e.level for e in strict] == [DelayLevel.GLOBAL]


def test_fit_without_samples_still_has_global(tmp_path: Path) -> None:
    empty = fit.samples(fit.read_archive(write_csv(tmp_path / "services-2026-11.csv.gz", [])))
    entries = fit.fit(empty)
    assert len(entries) == 1
    assert entries[0].level is DelayLevel.GLOBAL
    assert entries[0].n == 0


def test_dst_summer_offset_is_local_time(tmp_path: Path) -> None:
    rows = [row("3567", "UT", "2026-10-23T08:00:00+02:00", "0")]  # Friday, CEST
    df = fit.samples(fit.read_archive(write_csv(tmp_path / "services-2026-10.csv.gz", rows)))
    assert df["bucket"].to_list() == ["weekday-peak"]


def test_build_and_write_model(tmp_path: Path) -> None:
    a = write_csv(tmp_path / "services-2026-10.csv.gz", ROWS[:3])
    b = write_csv(tmp_path / "services-2026-11.csv.gz", ROWS[3:])
    model = fit.build_model([b, a], built_at=1_797_000_000, min_n=1)
    assert model.months == ["2026-10", "2026-11"]
    assert "CC BY 4.0" in model.source
    assert "Rijden de Treinen" in model.source
    out = tmp_path / "models" / "delay-model.json"
    fit.write_model(model, out)
    again = DelayModel.model_validate_json(out.read_text(encoding="utf-8"))
    assert again == model
    assert fit.summary(model)["entries"]["global"] == 1
    with pytest.raises(ValueError, match="services-YYYY-MM"):
        fit.month_of(tmp_path / "other.csv")


def test_main_fits_available_months(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    raw = tmp_path / "raw"
    raw.mkdir()
    write_csv(raw / "services-2026-09.csv.gz", ROWS)
    write_csv(raw / "services-2026-10.csv.gz", ROWS)
    (raw / "services-2026-11.csv.gz.part").write_bytes(b"partial")
    out = tmp_path / "model.json"
    assert fit.main(["--raw", str(raw), "--out", str(out), "--months", "1", "--min-n", "1"]) == 0
    model = DelayModel.model_validate_json(out.read_text(encoding="utf-8"))
    assert model.months == ["2026-10"]
    assert json.loads(capsys.readouterr().out)["global_n"] == 7

    assert fit.main(["--raw", str(raw), "--out", str(out), "--months", "3"]) == 2

    calls: list[int] = []

    def fake_download(raw_dir: Path, today: date, *, count: int) -> list[str]:
        calls.append(count)
        return ["2026-09", "2026-10"]

    monkeypatch.setattr(fit, "ensure_recent_months", fake_download)
    args = ["--raw", str(raw), "--out", str(out), "--months", "2", "--download"]
    assert fit.main(args) == 0
    assert calls == [2]


# ---- downloader ---------------------------------------------------------------------------------


def test_previous_months_crosses_the_year() -> None:
    assert download.previous_months(date(2026, 1, 15), 3) == ["2025-12", "2025-11", "2025-10"]
    assert download.month_before("2026-03") == "2026-02"
    assert download.archive_url("2026-11").endswith("/public/services/services-2026-11.csv.gz")


def test_ensure_recent_months_skips_unpublished_and_existing(tmp_path: Path) -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.path.rsplit("/", 1)[-1])
        assert request.headers["User-Agent"].startswith("sprinter/")
        if "2026-11" in request.url.path:
            return httpx.Response(404)
        return httpx.Response(200, content=b"gzdata")

    download.archive_path(tmp_path, "2026-09").write_bytes(b"already here")
    months = download.ensure_recent_months(
        tmp_path, date(2026, 12, 3), transport=httpx.MockTransport(handler)
    )
    assert months == ["2026-08", "2026-09", "2026-10"]
    assert requested == [
        "services-2026-11.csv.gz",
        "services-2026-10.csv.gz",
        "services-2026-08.csv.gz",
    ]
    assert download.archive_path(tmp_path, "2026-10").read_bytes() == b"gzdata"
    assert download.archive_path(tmp_path, "2026-09").read_bytes() == b"already here"
    assert not list(tmp_path.glob("*.part"))


def test_ensure_recent_months_ends_at_its_deadline(tmp_path: Path) -> None:
    """A download that goes on past the deadline (here a clock that moves 1,000 s per look)
    stops with TimeoutError; no archive file is written, and the next run starts again."""
    import itertools

    def slow(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"x" * (3 << 20))  # read in 1 MiB chunks

    clock = itertools.count(0, 1000).__next__
    with pytest.raises(TimeoutError, match="deadline"):
        download.ensure_recent_months(
            tmp_path,
            date(2026, 12, 3),
            transport=httpx.MockTransport(slow),
            deadline_s=1800,
            clock=lambda: float(clock()),
        )
    assert not list(tmp_path.glob("services-*.csv.gz"))
    # Within the deadline the same downloads complete.
    months = download.ensure_recent_months(
        tmp_path, date(2026, 12, 3), transport=httpx.MockTransport(slow)
    )
    assert months == ["2026-09", "2026-10", "2026-11"]
    assert download.DEADLINE_S == 1800


def test_ensure_recent_months_rejects_gaps_and_shortfalls(tmp_path: Path) -> None:
    def gap(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404 if "2026-10" in request.url.path else 200, content=b"x")

    with pytest.raises(RuntimeError, match="2026-10 is missing"):
        download.ensure_recent_months(
            tmp_path / "a", date(2026, 12, 11), transport=httpx.MockTransport(gap)
        )
    with pytest.raises(RuntimeError, match="only 0 published"):
        download.ensure_recent_months(
            tmp_path / "b",
            date(2026, 12, 11),
            transport=httpx.MockTransport(lambda _: httpx.Response(404)),
        )

    def broken(_: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    with pytest.raises(httpx.HTTPStatusError):
        download.ensure_recent_months(
            tmp_path / "c", date(2026, 12, 11), transport=httpx.MockTransport(broken)
        )
