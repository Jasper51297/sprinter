"""Property tests of trains on the platform (decision D30, hypothesis): the nearest door is the
nearest, and NS's alignment follows the map when it is shifted or read the other way round."""

from __future__ import annotations

from typing import Any

from hypothesis import assume, example, given, settings
from hypothesis import strategies as st

from sprinter_contracts.station import AccessPoint
from sprinter_engine.transfer.vehicle import fit_published, nearest_door, train_doors
from sprinter_engine.types import Composition, PlatformItem, TrainUnit

KINDS = ("stairs", "escalator", "lift")

units = st.lists(
    st.tuples(st.integers(1, 6), st.floats(20, 200), st.sampled_from(["a", "b", "c", None])),
    min_size=1,
    max_size=4,
)


def composition(raw: list[tuple[int, float, str | None]], rijrichting: Any) -> Composition:
    return Composition(
        tuple(TrainUnit(c, m, i) for c, m, i in raw), sum(m for _, m, _ in raw), rijrichting
    )


@settings(max_examples=200, deadline=None)
@given(
    raw=units,
    rijrichting=st.sampled_from(["RECHTS", "LINKS", None]),
    front=st.floats(-200, 600),
    direction=st.sampled_from([1, -1]),
    at=st.floats(-300, 900),
    unit=st.one_of(st.none(), st.integers(1, 4)),
    coach=st.one_of(st.none(), st.integers(1, 24)),
)
def test_nearest_door_is_the_nearest(
    raw: Any, rijrichting: Any, front: float, direction: Any, at: float, unit: Any, coach: Any
) -> None:
    train = train_doors(front, direction, composition(raw, rijrichting), "stop-board")
    door = nearest_door(train, at, unit, coach)
    allowed = [
        d
        for d in train.doors
        if (unit is None or d.unit == unit) and (coach is None or d.coach == coach)
    ]
    if not allowed:
        assert door is None
        return
    assert door is not None and door in allowed
    assert all(abs(door.position_m - at) <= abs(d.position_m - at) for d in allowed)


def _points(positions: list[tuple[str, float]]) -> list[AccessPoint]:
    return [
        AccessPoint(id=f"n{i}", position_m=p, lat=52, lon=5, kind=k)  # type: ignore[arg-type]
        for i, (k, p) in enumerate(positions)
    ]


items = st.lists(st.tuples(st.sampled_from(KINDS), st.floats(0, 200)), min_size=2, max_size=8).map(
    lambda xs: [PlatformItem(k, x) for k, x in xs]
)  # type: ignore[arg-type]


@settings(max_examples=200, deadline=None)
@example(  # two access points that float rounding puts at the same spot after the shift
    published=[
        PlatformItem("stairs", 0.0),
        PlatformItem("stairs", 1.0),
        PlatformItem("stairs", 8.792165874759837e-14),
    ],
    length=50.0,
    rijrichting="RECHTS",
    direction=1,
    offset=500.0,
    shift=12.763675456659655,
)
@given(
    published=items,
    length=st.floats(50, 250),
    rijrichting=st.sampled_from(["RECHTS", "LINKS"]),
    direction=st.sampled_from([1, -1]),
    offset=st.floats(500, 800),
    shift=st.floats(-250, 250),
)
def test_alignment_follows_a_shift_and_a_flip(
    published: list[PlatformItem],
    length: float,
    rijrichting: Any,
    direction: Any,
    offset: float,
    shift: float,
) -> None:
    comp = Composition((TrainUnit(4, length, None),), length, rijrichting)
    s = direction if rijrichting == "RECHTS" else -direction
    positions = [(it.kind, offset + s * it.x_m) for it in published]
    fit = fit_published(published, comp, direction, _points(positions))
    assume(fit.front_m is not None)
    assert fit.front_m is not None
    # Shifted: the whole map moves along the axis, and so does the front.
    moved = fit_published(
        published, comp, direction, _points([(k, p + shift) for k, p in positions])
    )
    assert moved.front_m is not None
    assert abs(moved.front_m - (fit.front_m + shift)) < 1e-3
    assert moved.agreeing == fit.agreeing
    # Flipped: the axis read from its other end (position L − p) reverses the direction too.
    end = 2000.0
    flipped = fit_published(
        published,
        comp,
        -direction,
        _points([(k, end - p) for k, p in positions]),  # type: ignore[arg-type]
    )
    assert flipped.front_m is not None
    assert abs(flipped.front_m - (end - fit.front_m)) < 1e-3
    assert flipped.agreeing == fit.agreeing
