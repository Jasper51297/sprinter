"""``make coach-check`` against a mocked NS (never the real API): it compares NS's position
with the stop-board rule and prints numbers only."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from engine.test_vehicle import _access_points, _items, line, station
from ns_samples import SAMPLE_ITEMS_PX, virtual_train
from sprinter_data.ns import coach_check
from sprinter_data.ns.client import NsClient
from test_ns import KEY

TODAY = "20261211"


def _station() -> Any:
    """Station B with NS-matching access points (front at 130 m travelling east) and a stop
    board for 5 coaches at 134 m."""
    points = [p.model_dump(mode="json") for p in _access_points(0.0, 1, jitter=0)]
    board = {"position_m": 134, "carriages": [5], "direction": "increasing"}
    return station(**{"1": {"access_points": points, "stop_boards": [board]}})


def _handler(calls: list[str], train: str = "1001") -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/departures"):
            deps = [
                {"product": {"number": train}, "plannedTrack": "1"},
                {"product": {"number": "x"}},
                "junk",
                {"product": {"number": "9999"}, "plannedTrack": "1"},
                {"product": {"number": "8888"}, "plannedTrack": "1"},
            ]
            return httpx.Response(200, json={"payload": {"departures": deps}})
        if "/9999/" in request.url.path:
            return httpx.Response(404, json={})
        if "/8888/" in request.url.path:
            return httpx.Response(200, json={"lengteInMeters": 0})
        return httpx.Response(200, json=virtual_train(track="1"))

    return handler


def test_compares_ns_and_the_stop_boards() -> None:
    net = line()
    calls: list[str] = []

    async def go() -> coach_check.Tally:
        client = NsClient(KEY, transport=httpx.MockTransport(_handler(calls)))
        async with client:
            return await coach_check.check_station(
                client, net.snapshot, {"stoparea:b": _station()}, "b", 4, TODAY
            )

    tally = asyncio.run(go())
    assert (tally.trains, tally.composition, tally.ns_position, tally.board_position) == (
        3,
        1,
        1,
        1,
    )
    assert tally.differences == [pytest.approx(4.0, abs=0.5)]
    lines = coach_check.report({"b": tally})
    assert "median 4.0 m, 100% within 10 m (n = 1)" in lines[-1]
    assert not any("1001" in line_ for line_ in lines)
    assert calls[0].endswith("/departures")
    assert len(SAMPLE_ITEMS_PX) == len(_items())
    assert (tally.ns_items, tally.rejected_few, tally.rejected_ambiguous) == (1, 0, 0)
    detail = coach_check.report({"b": tally}, detail=True)
    assert detail[2] == "station  difference (m)  coaches  direction  NS items agreeing"
    assert detail[3].split() == ["b", "4.0", "5", "+1", "6"]


def test_station_without_a_map_or_complex() -> None:
    net = line()
    calls: list[str] = []

    async def go(code: str, stations: dict[str, Any]) -> coach_check.Tally:
        client = NsClient(KEY, transport=httpx.MockTransport(_handler(calls)))
        async with client:
            return await coach_check.check_station(client, net.snapshot, stations, code, 4, TODAY)

    assert asyncio.run(go("nowhere", {})).trains == 0
    no_map = asyncio.run(go("b", {}))
    assert (no_map.composition, no_map.ns_position) == (1, 0)
    assert coach_check.report({"b": no_map})[-1] == (
        "no train had both positions: nothing to compare"
    )


def test_departures_and_snapshot_lookup(tmp_path: Path) -> None:
    assert coach_check.departures_of(None) == []
    assert coach_check.departures_of({"payload": {"departures": [{"product": {}}]}}) == []
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "manifest.json").write_text("not json", encoding="utf-8")
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "manifest.json").write_text(
        json.dumps({"service_dates": [TODAY]}), encoding="utf-8"
    )
    assert coach_check.snapshot_for(tmp_path, TODAY) == tmp_path / "b"
    assert coach_check.snapshot_for(tmp_path, "20000101") is None
    # The worker's snapshot in service comes first, when current.json names a real one.
    assert coach_check.current_snapshot(tmp_path) is None
    for pointer in ("not json", '{"dir": "../b"}', '{"dir": "c"}', "[1]"):
        (tmp_path / "current.json").write_text(pointer, encoding="utf-8")
        assert coach_check.current_snapshot(tmp_path) is None
    (tmp_path / "current.json").write_text('{"dir": "b"}', encoding="utf-8")
    assert coach_check.current_snapshot(tmp_path) == tmp_path / "b"


def test_main_refuses_bad_arguments_and_a_missing_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert coach_check.main(["--stations", "u/t"]) == 2
    assert coach_check.main(["--trains", "0"]) == 2
    monkeypatch.setenv("SPRINTER_ENV_FILE", "/nonexistent/.env")
    monkeypatch.delenv("NS_API_KEY", raising=False)
    assert coach_check.main([]) == 2
    err = capsys.readouterr().err
    assert "NS_API_KEY" in err


def test_counts_refused_alignments() -> None:
    net = line()
    calls: list[str] = []

    async def go(points: list[Any]) -> coach_check.Tally:
        art = station(**{"1": {"access_points": points}})
        client = NsClient(KEY, transport=httpx.MockTransport(_handler(calls)))
        async with client:
            return await coach_check.check_station(
                client, net.snapshot, {"stoparea:b": art}, "b", 1, TODAY
            )

    # One staircase only: too few items agree.
    few = asyncio.run(go([{"id": "s", "position_m": 10, "lat": 52, "lon": 5, "kind": "stairs"}]))
    assert (few.ns_items, few.rejected_few, few.rejected_ambiguous) == (1, 1, 0)
    # Stairs every 10 m: many offsets fit as well.
    many = [
        {"id": f"s{i}", "position_m": 10 * i, "lat": 52, "lon": 5, "kind": kind}
        for i in range(30)
        for kind in ("stairs", "escalator", "lift")
    ]
    ambiguous = asyncio.run(go(many))
    assert (ambiguous.rejected_few, ambiguous.rejected_ambiguous) == (0, 1)
