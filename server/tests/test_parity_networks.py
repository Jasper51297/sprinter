"""Random networks for the parity harness."""

from __future__ import annotations

from sprinter_data.parity.networks import DST_DATES, random_network


def test_every_query_hint_leaves_at_or_before_a_trip_from_its_origin() -> None:
    """A hint starts 0, 1, 10 or 30 minutes before the first departure of the chain it targets."""
    for seed, dates in [(s, None) for s in range(12)] + [(20, DST_DATES[0]), (21, DST_DATES[1])]:
        net, hints = random_network(seed) if dates is None else random_network(seed, dates)
        snap = net.snapshot
        departures: dict[str, set[int]] = {}
        for t in snap.trips:
            platform = snap.platforms[int(snap.events.platform_idx[t.first_event])]
            departures.setdefault(snap.complexes[platform.complex_idx].id, set()).add(
                int(snap.events.departure[t.first_event])
            )
        assert hints
        for h in hints:
            leaving = departures[h.from_]
            assert any(h.depart_after + d in leaving for d in (0, 60, 600, 1800)), (seed, h)
