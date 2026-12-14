"""Official change rules (GTFS transfers.txt, from NS IFF changes.dat), looked up most specific
first: trip + trip, then trip + any / any + trip, then platform pair only.

At one level of specificity:
- any type 3 → not allowed;
- type 0 or 1 that names a trip → allowed whenever available ≥ 0 (0 s needed);
- type 2 → its minimum change time;
- several rules → the most conservative (largest) time.
A rule that carries no time (type 0/1 without a trip, or type 2 without a minimum) is skipped
and the search continues at the next level, then at the mode defaults.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ..jsmath import num_str
from ..types import Assumption, ChangeRule, TimetableSnapshot


@dataclass(frozen=True, slots=True)
class RuleOutcome:
    kind: Literal["forbidden", "seconds", "none"]
    seconds: float = 0
    rule: ChangeRule | None = None


NONE = RuleOutcome(kind="none")


def _specificity(rule: ChangeRule) -> int:
    return int(rule.from_trip_idx is not None) + int(rule.to_trip_idx is not None)


def _fold(
    rules: list[ChangeRule] | None,
    level: int,
    to_idx: int,
    out_trip: int,
    best: RuleOutcome,
) -> RuleOutcome:
    """Fold the rules of one specificity level that match ``to_idx`` and ``out_trip``."""
    result = best
    for rule in rules or ():
        if result.kind == "forbidden":
            break
        if (
            rule.to_platform_idx != to_idx
            or _specificity(rule) != level
            or (rule.to_trip_idx is not None and rule.to_trip_idx != out_trip)
        ):
            continue
        if rule.transfer_type == 3:
            result = RuleOutcome(kind="forbidden", rule=rule)
            continue
        seconds: float | None
        if rule.transfer_type == 2:
            seconds = rule.min_transfer_time_s
        else:
            seconds = 0 if level > 0 else None
        if seconds is not None and (result.kind == "none" or seconds > result.seconds):
            result = RuleOutcome(kind="seconds", seconds=seconds, rule=rule)
    return result


class ChangeRuleIndex:
    """Rules by (inbound trip, from platform), and rules for any inbound trip by platform pair."""

    def __init__(self, snapshot: TimetableSnapshot) -> None:
        self.platform_count = len(snapshot.platforms)
        self._by_inbound: dict[int, list[ChangeRule]] = {}
        self._by_pair_any: dict[int, list[ChangeRule]] = {}
        self._named = bytearray(len(snapshot.trips))
        for rule in snapshot.change_rules:
            if rule.from_trip_idx is None:
                table = self._by_pair_any
                key = rule.from_platform_idx * self.platform_count + rule.to_platform_idx
            else:
                table = self._by_inbound
                key = rule.from_trip_idx * self.platform_count + rule.from_platform_idx
                self._named[rule.from_trip_idx] = 1
            table.setdefault(key, []).append(rule)

    def rules_for_inbound(self, in_trip: int, from_idx: int) -> list[ChangeRule] | None:
        if not (0 <= in_trip < len(self._named)) or self._named[in_trip] != 1:
            return None
        return self._by_inbound.get(in_trip * self.platform_count + from_idx)

    def rules_for_pair(self, from_idx: int, to_idx: int) -> list[ChangeRule] | None:
        if not self._by_pair_any:
            return None
        return self._by_pair_any.get(from_idx * self.platform_count + to_idx)

    def lookup(self, from_idx: int, to_idx: int, in_trip: int, out_trip: int) -> RuleOutcome:
        """The rule that decides this change. Trip index -1 = "unknown trip"."""
        named = self.rules_for_inbound(in_trip, from_idx)
        any_from = self.rules_for_pair(from_idx, to_idx)
        if named is None and any_from is None:
            return NONE
        for level in (2, 1, 0):
            outcome = _fold(
                any_from, level, to_idx, out_trip, _fold(named, level, to_idx, out_trip, NONE)
            )
            if outcome.kind != "none":
                return outcome
        return NONE


def describe_rule(rule: ChangeRule, seconds: float) -> Assumption:
    """The rule that set a conservative change time (the estimate's assumption)."""
    if rule.transfer_type == 0:
        return Assumption(
            "official.designated",
            {},
            "official NS-designated connection: allowed whenever the onward train has not left "
            "(change rule type 0)",
        )
    if rule.transfer_type == 1:
        return Assumption(
            "official.timed",
            {},
            "official timed connection: the onward train may wait (change rule type 1)",
        )
    return Assumption(
        "official.minimum",
        {"seconds": seconds},
        f"official minimum change time: {num_str(seconds)} s (change rule type 2)",
    )
