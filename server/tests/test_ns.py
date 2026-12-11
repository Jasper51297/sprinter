"""NS client, ns-check and baseline recording, against mocked transports (never the real API)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from pydantic import SecretStr

from ns_samples import DEPARTURES_BODY, JOURNEY_BODY, STATIONS_BODY, TRIPS_BODY
from sprinter_contracts.baseline import BaselineRecording
from sprinter_data.ns import baseline, check
from sprinter_data.ns.client import (
    KEY_HEADER,
    NsApiError,
    NsClient,
    format_ns_datetime,
    ns_epoch,
    parse_ns_datetime,
    retry_after_seconds,
)
from sprinter_data.snapshot.arrow_io import read_snapshot

AMS = ZoneInfo("Europe/Amsterdam")
REPO = Path(__file__).resolve().parents[2]
KEY = SecretStr("test-key-not-real")
Handler = Callable[[httpx.Request], httpx.Response]


class FakeClock:
    def __init__(self) -> None:
        self.t = 100.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


def make_client(handler: Handler, clock: FakeClock | None = None, **kw: Any) -> NsClient:
    clock = clock or FakeClock()
    return NsClient(
        KEY,
        transport=httpx.MockTransport(handler),
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        **kw,
    )


def routes(bodies: dict[str, Any]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers[KEY_HEADER] == "test-key-not-real"
        for suffix, body in bodies.items():
            if request.url.path.endswith(suffix):
                return httpx.Response(200, json=body, headers={"X-RateLimit-Remaining": "99"})
        return httpx.Response(404, json={"code": "NOT_FOUND"})

    return handler


# ---- time helpers -------------------------------------------------------------------------------


def test_parse_ns_datetime_accepts_both_offset_styles() -> None:
    a = parse_ns_datetime("2026-12-14T08:03:00+0100")
    b = parse_ns_datetime("2026-12-14T08:03:00+01:00")
    assert a == b
    assert ns_epoch("2026-12-14T08:03:00+0100") == int(
        datetime(2026, 12, 14, 7, 3, tzinfo=UTC).timestamp()
    )


def test_naive_times_are_refused() -> None:
    with pytest.raises(ValueError, match="offset"):
        parse_ns_datetime("2026-12-14T08:03:00")
    with pytest.raises(ValueError, match="timezone-aware"):
        format_ns_datetime(datetime(2026, 12, 14, 8, 3))  # noqa: DTZ001 - the point of the test
    assert format_ns_datetime(datetime(2026, 12, 14, 8, 3, tzinfo=AMS)) == (
        "2026-12-14T08:03:00+01:00"
    )


def test_retry_after_parsing() -> None:
    now = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    assert retry_after_seconds("7") == 7.0
    assert retry_after_seconds("Fri, 11 Dec 2026 12:00:30 GMT", now) == 30.0
    assert retry_after_seconds("Fri, 11 Dec 2026 11:00:00 GMT", now) == 0.0
    assert retry_after_seconds("soon") is None
    assert retry_after_seconds("") is None
    assert retry_after_seconds(None) is None


# ---- client -------------------------------------------------------------------------------------


def test_client_sends_key_and_params() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"trips": []})

    async def go() -> None:
        async with make_client(handler) as ns:
            await ns.trips("UT", "ASD", datetime(2026, 12, 14, 8, 3, tzinfo=AMS))
            await ns.trips("UT", "ASD", datetime(2026, 12, 14, 8, 3, tzinfo=AMS), train_only=False)
            await ns.journey("2820", date_time=datetime(2026, 12, 14, 8, 0, tzinfo=AMS))
            await ns.journey("2820")
            await ns.departures("UT")

    asyncio.run(go())
    first = seen[0].url.params
    assert seen[0].url.path == "/reisinformatie-api/api/v3/trips"
    assert first["fromStation"] == "UT"
    assert first["dateTime"] == "2026-12-14T08:03:00+01:00"
    assert first["disabledTransportModalities"] == "BUS,TRAM,METRO,FERRY"
    assert "disabledTransportModalities" not in seen[1].url.params
    assert seen[2].url.params["train"] == "2820"
    assert "dateTime" in seen[2].url.params
    assert "dateTime" not in seen[3].url.params
    assert seen[4].url.params["station"] == "UT"
    assert all(r.headers[KEY_HEADER] == "test-key-not-real" for r in seen)


def test_client_paces_requests() -> None:
    clock = FakeClock()

    async def go() -> None:
        async with make_client(routes({"departures": {}}), clock, min_interval_s=1.5) as ns:
            await ns.departures("UT")
            await ns.departures("UT")

    asyncio.run(go())
    assert clock.sleeps == [1.5]


def test_client_retries_429_honouring_retry_after() -> None:
    clock = FakeClock()
    answers = iter(
        [
            httpx.Response(429, headers={"Retry-After": "3"}),
            httpx.Response(429),
            httpx.Response(200, json={"ok": True}),
        ]
    )

    async def go() -> Any:
        async with make_client(lambda _: next(answers), clock) as ns:
            return (await ns.departures("UT")).json

    assert asyncio.run(go()) == {"ok": True}
    assert clock.sleeps == [3.0, 4.0]


def test_client_gives_up_after_max_retries() -> None:
    clock = FakeClock()

    async def go() -> None:
        async with make_client(lambda _: httpx.Response(429), clock, max_retries=1) as ns:
            await ns.departures("UT")

    with pytest.raises(NsApiError) as err:
        asyncio.run(go())
    assert err.value.status == 429


@pytest.mark.parametrize(
    ("response", "code"),
    [
        (httpx.Response(400, json={"code": "INVALID_STATION"}), "INVALID_STATION"),
        (httpx.Response(400, json={"errors": [{"code": 7, "message": "x"}]}), "7"),
        (httpx.Response(401, json={"message": "no"}), None),
        (httpx.Response(500, text="<html>"), None),
        (httpx.Response(200, text="not json"), "invalid-json"),
    ],
)
def test_client_errors_carry_status_and_code(response: httpx.Response, code: str | None) -> None:
    async def go() -> None:
        async with make_client(lambda _: response) as ns:
            await ns.departures("UT")

    with pytest.raises(NsApiError) as err:
        asyncio.run(go())
    assert err.value.code == code
    assert "test-key" not in str(err.value)


# ---- ns-check -----------------------------------------------------------------------------------


def test_field_paths_lists_names_not_values() -> None:
    paths = check.field_paths({"a": [{"b": 1}, {"c": {"d": "secret"}}], "e": None})
    assert paths == {"a", "a[].b", "a[].c", "a[].c.d", "e"}


def test_first_train_number() -> None:
    assert check.first_train_number(DEPARTURES_BODY) == "2820"
    assert check.first_train_number({"payload": {"departures": []}}) is None
    assert check.first_train_number([]) is None


def test_check_run_prints_only_names_and_statuses() -> None:
    handler = routes({"departures": DEPARTURES_BODY, "journey": JOURNEY_BODY, "trips": TRIPS_BODY})

    async def go() -> list[str]:
        async with make_client(handler) as ns:
            return await check.run(ns, datetime(2026, 12, 11, 12, 0, tzinfo=UTC))

    text = "\n".join(asyncio.run(go()))
    assert "== departures station=UT: HTTP 200" in text
    assert "x-ratelimit-remaining=99" in text
    assert "  payload.departures[].product.number" in text
    assert "trips[].legs[].product.number" in text
    assert "2820" not in text  # values never printed
    assert "test-key" not in text


def test_check_skips_journey_without_train() -> None:
    handler = routes({"departures": {"payload": {"departures": []}}, "trips": TRIPS_BODY})

    async def go() -> list[str]:
        async with make_client(handler) as ns:
            return await check.run(ns, datetime(2026, 12, 11, 12, 0, tzinfo=UTC))

    assert any("journey: skipped" in line for line in asyncio.run(go()))


def no_key_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("SPRINTER_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.delenv("NS_API_KEY", raising=False)


def test_check_main_without_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    no_key_env(monkeypatch, tmp_path)
    assert check.main([]) == 2
    assert "NS_API_KEY is not set" in capsys.readouterr().err


def patch_client(monkeypatch: pytest.MonkeyPatch, module: Any, handler: Handler) -> None:
    real = NsClient

    def factory(key: SecretStr, **kw: Any) -> NsClient:
        clock = FakeClock()
        return real(
            key,
            transport=httpx.MockTransport(handler),
            sleep=clock.sleep,
            monotonic=clock.monotonic,
            **kw,
        )

    monkeypatch.setattr(module, "NsClient", factory)


def test_check_main_with_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env = tmp_path / ".env"
    env.write_text("NS_API_KEY=test-key-not-real\n", encoding="utf-8")
    monkeypatch.setenv("SPRINTER_ENV_FILE", str(env))
    monkeypatch.delenv("NS_API_KEY", raising=False)
    handler = routes({"departures": DEPARTURES_BODY, "journey": JOURNEY_BODY, "trips": TRIPS_BODY})
    patch_client(monkeypatch, check, handler)
    assert check.main([]) == 0
    out = capsys.readouterr().out
    assert "HTTP 200" in out
    assert "test-key" not in out

    patch_client(monkeypatch, check, lambda _: httpx.Response(401))
    assert check.main([]) == 1

    def boom(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    patch_client(monkeypatch, check, boom)
    assert check.main([]) == 1
    assert "ConnectError" in capsys.readouterr().err


# ---- baseline recording -------------------------------------------------------------------------


def test_normalise_trips_keeps_planned_train_only_itineraries() -> None:
    items = baseline.normalise_trips(TRIPS_BODY)
    assert [i.train_numbers for i in items] == [["1", "2"], ["2820"], ["3520", "4020"]]
    assert [i.transfers for i in items] == [1, 0, 1]
    direct = items[1]
    assert direct.departure == ns_epoch("2026-12-14T08:09:00+0100")
    assert direct.arrival - direct.departure == 26 * 60
    assert baseline.normalise_trips({"trips": [{"legs": []}]}) == []
    assert baseline.normalise_trips(None) == []


def test_draw_queries_is_deterministic_and_in_range() -> None:
    stations = ["asd", "gd", "rtd", "ut"]
    dates = [date(2026, 12, 14), date(2026, 12, 15)]
    a = [q for q, _ in zip(baseline.draw_queries(stations, dates, 7), range(10), strict=False)]
    b = [q for q, _ in zip(baseline.draw_queries(stations, dates, 7), range(10), strict=False)]
    assert a == b
    assert len({(q.from_station, q.to_station) for q in a}) == 10
    for q in a:
        assert q.from_station != q.to_station
        assert q.departure.date() in dates
        assert 6 * 60 <= q.departure.hour * 60 + q.departure.minute <= 21 * 60
        assert q.departure.tzinfo is AMS
    assert a[0].file_name.endswith(f"{a[0].departure:%Y%m%d%H%M}.json")
    with pytest.raises(ValueError, match="two stations"):
        next(baseline.draw_queries(["ut"], dates, 1))


def test_station_codes_from_snapshot_and_ns() -> None:
    _, tables = read_snapshot(REPO / "data/fixtures/snapshots/contract-sample")
    codes = baseline.rail_station_codes(tables)
    assert codes == sorted(codes)
    assert all(c == c.lower() for c in codes)
    assert baseline.dutch_ns_codes(STATIONS_BODY) == {"ut", "asd", "gd"}
    assert baseline.dutch_ns_codes([]) == set()


def _query(a: str, b: str, minute: int = 0) -> baseline.Query:
    return baseline.Query(a, b, datetime(2026, 12, 14, 8, minute, tzinfo=AMS))


def test_record_writes_valid_recordings(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if params["fromStation"] == "XX":
            return httpx.Response(400, json={"code": "UNKNOWN_STATION"})
        if params["fromStation"] == "GD":
            return httpx.Response(200, json={"trips": []})
        return httpx.Response(200, json=TRIPS_BODY)

    queries = iter(
        [_query("ut", "asd"), _query("xx", "asd"), _query("gd", "ut"), _query("ut", "gd")]
    )
    (tmp_path / _query("ut", "gd").file_name).write_text("{}", encoding="utf-8")

    async def go() -> baseline.RecordResult:
        async with make_client(handler) as ns:
            return await baseline.record(
                ns,
                queries,
                fixture="tt2027_20261214",
                out_dir=tmp_path,
                count=2,
                max_attempts=10,
                now=lambda: 1_797_000_000,
            )

    result = asyncio.run(go())
    assert (result.written, result.already_present, result.empty, result.errors) == (1, 1, 1, 1)
    written = tmp_path / "ut-asd-202612140800.json"
    rec = BaselineRecording.model_validate_json(written.read_text(encoding="utf-8"))
    assert rec.from_station == "ut"
    assert rec.to_station == "asd"
    assert rec.recorded_at == 1_797_000_000
    assert rec.query_time == int(datetime(2026, 12, 14, 7, 0, tzinfo=UTC).timestamp())
    assert len(rec.itineraries) == 3


def test_record_aborts_on_auth_errors(tmp_path: Path) -> None:
    async def go() -> None:
        async with make_client(lambda _: httpx.Response(401)) as ns:
            await baseline.record(
                ns,
                iter([_query("ut", "asd")]),
                fixture="f",
                out_dir=tmp_path,
                count=1,
                max_attempts=5,
            )

    with pytest.raises(NsApiError):
        asyncio.run(go())


def test_record_aborts_after_repeated_errors(tmp_path: Path) -> None:
    queries = iter([_query("ut", "asd", m) for m in range(10)])

    async def go() -> None:
        async with make_client(lambda _: httpx.Response(503)) as ns:
            await baseline.record(
                ns, queries, fixture="f", out_dir=tmp_path, count=10, max_attempts=10
            )

    with pytest.raises(NsApiError):
        asyncio.run(go())


def _fake_snapshot(monkeypatch: pytest.MonkeyPatch, dates: list[str]) -> None:
    _, tables = read_snapshot(REPO / "data/fixtures/snapshots/contract-sample")
    manifest = SimpleNamespace(service_dates=dates)
    monkeypatch.setattr(baseline, "ensure_snapshot", lambda *a, **k: None)
    monkeypatch.setattr(baseline, "read_snapshot", lambda _: (manifest, tables))


def test_baseline_main_end_to_end(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env = tmp_path / ".env"
    env.write_text("NS_API_KEY=test-key-not-real\n", encoding="utf-8")
    monkeypatch.setenv("SPRINTER_ENV_FILE", str(env))
    monkeypatch.delenv("NS_API_KEY", raising=False)
    future = (datetime.now(AMS) + timedelta(days=3)).strftime("%Y%m%d")
    _fake_snapshot(monkeypatch, [future])
    _, tables = read_snapshot(REPO / "data/fixtures/snapshots/contract-sample")
    codes = baseline.rail_station_codes(tables)
    stations = {"payload": [{"code": c.upper(), "land": "NL"} for c in codes]}
    patch_client(monkeypatch, baseline, routes({"stations": stations, "trips": TRIPS_BODY}))
    out = tmp_path / "rec"
    assert baseline.main(["--count", "1", "--out", str(out)]) == 0
    files = list(out.glob("*.json"))
    assert len(files) == 1
    assert json.loads(files[0].read_text(encoding="utf-8"))["source"] == "ns-trips-v3"
    assert "recordings: 1 new" in capsys.readouterr().out


def test_baseline_main_refuses_past_fixtures_and_missing_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    no_key_env(monkeypatch, tmp_path)
    assert baseline.main([]) == 2
    env = tmp_path / ".env"
    env.write_text("NS_API_KEY=test-key-not-real\n", encoding="utf-8")
    monkeypatch.setenv("SPRINTER_ENV_FILE", str(env))
    _fake_snapshot(monkeypatch, ["20200101"])
    assert baseline.main([]) == 2


def test_baseline_main_reports_upstream_failures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env = tmp_path / ".env"
    env.write_text("NS_API_KEY=test-key-not-real\n", encoding="utf-8")
    monkeypatch.setenv("SPRINTER_ENV_FILE", str(env))
    future = (datetime.now(AMS) + timedelta(days=3)).strftime("%Y%m%d")
    _fake_snapshot(monkeypatch, [future])
    patch_client(monkeypatch, baseline, lambda _: httpx.Response(403))
    assert baseline.main(["--out", str(tmp_path)]) == 1

    def boom(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    patch_client(monkeypatch, baseline, boom)
    assert baseline.main(["--out", str(tmp_path)]) == 1
