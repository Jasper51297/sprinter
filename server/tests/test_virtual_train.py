"""NS Virtual Train: the client call and the defensive parser (synthetic answers only)."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from ns_samples import SAMPLE_ITEMS_PX, virtual_train
from sprinter_data.ns.client import NsApiError, NsClient
from sprinter_data.ns.virtual_train import MAX_ITEMS, parse_virtual_train
from test_ns import KEY, FakeClock, make_client


async def _call(client: NsClient, *args: Any, **kw: Any) -> Any:
    async with client:
        return await client.virtual_train(*args, **kw)


def test_client_calls_the_virtual_train_api(caplog: pytest.LogCaptureFixture) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=virtual_train())

    caplog.set_level("INFO", logger="sprinter.ns")
    r = asyncio.run(_call(make_client(handler), "9876", "ut"))
    assert r.status == 200
    url = seen[0].url
    assert url.host == "gateway.apiportal.ns.nl"
    assert url.path == "/virtual-train-api/api/v1/trein/9876/UT"
    assert url.params["features"] == "zitplaats,platformitems"
    assert seen[0].headers["Ocp-Apim-Subscription-Key"] == KEY.get_secret_value()
    # Logs name the route template, never the train or the station.
    text = caplog.text
    assert "{number}/{station}" in text and "9876" not in text and "/UT" not in text


def test_client_refuses_odd_numbers_and_codes() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - never called
        raise AssertionError("no call")

    for number, station in (
        ("98a6", "ut"),
        ("1234567", "ut"),
        ("9876", "u/t"),
        ("9876", ""),
        ("9876\n", "ut"),  # a trailing newline (``$`` would match before it)
        ("٩٨٧٦", "ut"),  # Arabic-Indic digits are digits to ``\d``, not to Sprinter
        ("9876", "ut\n"),
    ):
        with pytest.raises(ValueError):
            asyncio.run(_call(make_client(handler), number, station))


def test_client_errors_name_the_template_and_retry_once() -> None:
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(429, headers={"Retry-After": "1"})

    clock = FakeClock()
    with pytest.raises(NsApiError) as err:
        asyncio.run(_call(make_client(handler, clock), "9876", "ut"))
    assert err.value.status == 429 and "{number}" in str(err.value) and "9876" not in str(err.value)
    assert len(calls) == 2 and clock.sleeps == [1.0]


def test_parse_an_answer_with_a_position() -> None:
    vt = parse_virtual_train(virtual_train())
    assert vt is not None
    c = vt.composition
    assert (c.length_m, c.rijrichting, vt.track) == (130, "RECHTS", "3")
    assert [(u.coaches, u.length_m, u.unit_id) for u in c.units] == [(5, 130, "4321")]
    kinds = [i.kind for i in vt.items]
    assert kinds == ["stairs", "escalator", "lift", "stairs", "escalator", "stairs"]
    first = vt.items[0]
    assert first.x_m == pytest.approx((SAMPLE_ITEMS_PX[0][1] + 20) * 130 / 2600)


def test_unit_lengths_from_drawn_widths_or_coaches() -> None:
    two = virtual_train(((4, 100, "a"), (6, 300, "b")), length_m=200, pixels=400)
    vt = parse_virtual_train(two)
    assert vt is not None
    assert [u.length_m for u in vt.composition.units] == [50, 150]
    no_width = virtual_train(((4, 100, "a"), (6, 300, "b")), length_m=200)
    no_width["materieeldelen"][0]["breedte"] = None
    vt = parse_virtual_train(no_width)
    assert vt is not None
    assert [u.length_m for u in vt.composition.units] == [80, 120]
    odd_id = virtual_train(((4, 100, "a b"),))
    vt = parse_virtual_train(odd_id)
    assert vt is not None and vt.composition.units[0].unit_id is None
    numeric = virtual_train(((4, 100, "a"),))
    numeric["materieeldelen"][0]["materieelnummer"] = 8712
    vt = parse_virtual_train(numeric)
    assert vt is not None and vt.composition.units[0].unit_id == "8712"


def test_composition_without_position() -> None:
    # Most stations: no drawing direction and no items (or the keys are missing).
    vt = parse_virtual_train(virtual_train(rijrichting=None))
    assert vt is not None and vt.composition.rijrichting is None and vt.items == ()
    bare = virtual_train(track=None)
    for key in ("rijrichting", "perronVoorzieningen", "bakbord", "lengteInPixels"):
        del bare[key]
    vt = parse_virtual_train(bare)
    assert vt is not None and vt.items == () and vt.track is None
    sideways = virtual_train(rijrichting="OMHOOG")
    vt = parse_virtual_train(sideways)
    assert vt is not None and vt.composition.rijrichting is None and vt.items == ()


@pytest.mark.parametrize(
    "change",
    [
        {"lengteInMeters": 0},  # planned answers for another day have no length
        {"lengteInMeters": 501},
        {"lengteInMeters": "161"},
        {"lengteInMeters": True},
        {"lengteInMeters": float("nan")},
        {"materieeldelen": []},
        {"materieeldelen": "VIRM"},
        {"materieeldelen": [{"bakken": []}]},
        {"materieeldelen": [{"bakken": "6"}]},
        {"materieeldelen": ["unit"]},
        {"materieeldelen": [{"bakken": [{}] * 31}]},
        {"materieeldelen": [{"bakken": [{}]}] * 21},
        {"materieeldelen": [{"bakken": [{}] * 16}, {"bakken": [{}] * 15}], "lengte": 31},
        {"lengte": 7},
        {"lengte": "6"},
        {"lengte": True},
    ],
)
def test_refuses_answers_off_limits(change: dict[str, Any]) -> None:
    assert parse_virtual_train(virtual_train(**change)) is None


@pytest.mark.parametrize("body", [None, [], "x", 3])
def test_refuses_non_objects(body: Any) -> None:
    assert parse_virtual_train(body) is None


def test_drops_items_that_are_off() -> None:
    many = virtual_train(items=tuple(("TRAP", 10 * i) for i in range(MAX_ITEMS + 1)))
    vt = parse_virtual_train(many)
    assert vt is not None and vt.items == ()
    for pixels in (0, -5, "2600", None, 1e-320):
        vt = parse_virtual_train(virtual_train(pixels=pixels))  # type: ignore[arg-type]
        assert vt is not None and vt.items == ()
    odd = virtual_train()
    odd["perronVoorzieningen"] += [
        "TRAP",
        {"type": "TRAP", "paddingLeft": "10", "width": 40},
        {"type": "TRAP", "paddingLeft": 10, "width": -1},
        {"type": "WC", "paddingLeft": 10, "width": 4},
        {"type": "TRAP", "paddingLeft": 100_000, "width": 4},
    ]
    vt = parse_virtual_train(odd)
    assert vt is not None and len(vt.items) == len(SAMPLE_ITEMS_PX)
    not_a_list = virtual_train(perronVoorzieningen={"type": "TRAP"})
    vt = parse_virtual_train(not_a_list)
    assert vt is not None and vt.items == ()


def test_track_must_be_a_plain_code() -> None:
    for track, expected in (("5b", "5b"), ("14", "14"), ("<b>", None), (7, None)):
        vt = parse_virtual_train(virtual_train(spoor=track))
        assert vt is not None and vt.track == expected


def test_odd_values_are_refused_not_raised() -> None:
    # A type that is not text, an integer too large for a float, a subnormal drawn width.
    odd = virtual_train()
    odd["perronVoorzieningen"] += [{"type": ["TRAP"], "paddingLeft": 1, "width": 1}]
    vt = parse_virtual_train(odd)
    assert vt is not None and len(vt.items) == len(SAMPLE_ITEMS_PX)
    assert parse_virtual_train(virtual_train(lengteInMeters=10**400)) is None
    tiny = virtual_train(((2, 1e-310, "a"), (3, 1e-310, "b")), length_m=100)
    vt = parse_virtual_train(tiny)
    assert vt is not None
    assert [u.length_m for u in vt.composition.units] == [40, 60]  # shared by coaches
    huge_id = virtual_train()
    huge_id["materieeldelen"][0]["materieelnummer"] = 10**30
    vt = parse_virtual_train(huge_id)
    assert vt is not None and vt.composition.units[0].unit_id is None
    assert parse_virtual_train(virtual_train(spoor="3\n")).track is None  # type: ignore[union-attr]


def test_client_refuses_deep_and_large_answers() -> None:
    deep = b"[" * 100_000 + b"]" * 100_000

    def nested(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=deep, headers={"Content-Type": "application/json"})

    with pytest.raises(NsApiError) as err:
        asyncio.run(_call(make_client(nested), "9876", "ut"))
    assert err.value.code in ("invalid-json", "too-large")

    big = b'{"x": "' + b"a" * (300 * 1024) + b'"}'

    def large(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=big)

    with pytest.raises(NsApiError) as err:
        asyncio.run(_call(make_client(large), "9876", "ut"))
    assert err.value.code == "too-large"

    deep_small = b"[" * 50_000 + b"]" * 50_000  # 100 KB: under the cap, too deep to read

    def nested_small(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=deep_small)

    with pytest.raises(NsApiError) as err:
        asyncio.run(_call(make_client(nested_small), "9876", "ut"))
    assert err.value.code == "invalid-json"
