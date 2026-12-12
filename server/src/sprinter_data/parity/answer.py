"""The Python engine's answers to a parity corpus, in the TypeScript engine's JSON shape."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sprinter_contracts.delay_model import DelayModel
from sprinter_contracts.realtime import RealtimeOverlay
from sprinter_contracts.station import StationArtefact
from sprinter_engine.engine import create_engine
from sprinter_engine.risk import create_risk_model
from sprinter_engine.serialize import (
    calibration_from_json,
    context_from_json,
    expected_from_json,
    query_from_json,
    to_json,
)
from sprinter_engine.transfer import ConservativeModel, PersonalModel, create_transfer_models
from sprinter_engine.types import LiveInput, RiskInput, TimetableSnapshot


def answer_group(
    snap: TimetableSnapshot,
    stations: Mapping[str, StationArtefact],
    delay_model: DelayModel | None,
    group: Mapping[str, Any],
) -> list[Any]:
    """The Python engine's JSON answers to a corpus group's items, in item order. The group's
    calibration applies to every item, its realtime overlay to searches, explanations and
    fallbacks."""
    calibration = calibration_from_json(group.get("calibration"))
    models = create_transfer_models(snap, stations, calibration)
    personal = models.aggressive
    conservative = models.conservative
    if not isinstance(personal, PersonalModel) or not isinstance(conservative, ConservativeModel):
        raise TypeError("parity needs the engine's own transfer models")
    risk = create_risk_model(snap, delay_model, calibration)
    overlay = (
        None if group.get("overlay") is None else RealtimeOverlay.model_validate(group["overlay"])
    )
    engine = (
        _engine(snap, models, risk)
        if any(i["kind"] in ("search", "explain", "fallbackFrom") for i in group["items"])
        else None
    )
    out: list[Any] = []
    for item in group["items"]:
        kind = item["kind"]
        if kind == "estimate":
            ctx = context_from_json(item["ctx"])
            out.append(
                to_json(
                    {
                        "personal": personal.estimate(ctx),
                        "personalSeconds": personal.needed_seconds(ctx),
                        "conservative": conservative.estimate(ctx),
                        "conservativeSeconds": conservative.needed_seconds(ctx),
                        "pace": personal.required_pace_mps(ctx, item["availableS"]),
                    }
                )
            )
        elif kind == "risk":
            ctx = context_from_json(item["ctx"])
            needed = personal.estimate(ctx) or conservative.estimate(ctx)
            if needed is None:
                out.append(None)
                continue
            live = item.get("live")
            out.append(
                to_json(
                    risk.assess(
                        RiskInput(
                            slack_s=item["slackS"],
                            needed=needed,
                            complex_idx=ctx.complex_idx,
                            inbound_trip_idx=ctx.inbound_trip_idx,
                            onward_trip_idx=ctx.onward_trip_idx,
                            at=ctx.at,
                            live=None
                            if live is None
                            else LiveInput(live["inboundDelayS"], live["ageS"]),
                            from_platform_idx=ctx.from_platform_idx if item["withPair"] else None,
                            to_platform_idx=ctx.to_platform_idx if item["withPair"] else None,
                            platform_confirmed=item.get("platformConfirmed"),
                        )
                    )
                )
            )
        else:
            if engine is None:
                raise ValueError(f"unknown corpus item kind {kind!r}")
            out.append(engine(item, overlay))
    return out


def hidden_bet_explains(
    snap: TimetableSnapshot,
    stations: Mapping[str, StationArtefact],
    delay_model: DelayModel | None,
    group: Mapping[str, Any],
    limit: int,
) -> list[dict[str, Any]]:
    """Explain items, with the same query, for the first transfer of each pass-2 journey of the
    group's searches that the result does not show (no shown itinerary has its departure,
    arrival and number of transfers: a bet that saves no time, one below the profile's
    confidence floor, or a journey another option beats); at most ``limit``."""
    searches = [i for i in group["items"] if i["kind"] == "search"]
    if not searches or limit <= 0:
        return []
    calibration = calibration_from_json(group.get("calibration"))
    engine = create_engine(
        snap,
        create_transfer_models(snap, stations, calibration),
        create_risk_model(snap, delay_model, calibration),
    )
    overlay = (
        None if group.get("overlay") is None else RealtimeOverlay.model_validate(group["overlay"])
    )
    out: list[dict[str, Any]] = []
    for item in searches:
        plan = engine.plan(query_from_json(item["query"]), overlay)
        result = plan.result
        shown = {
            (it.departure, it.arrival, it.transfers)
            for it in (*result.aggressive, *result.baseline)
        }
        for j in plan.pass2:
            if len(j.rides) < 2 or (j.dep, j.arr, j.transfers) in shown:
                continue
            inbound, onward = j.rides[0], j.rides[1]
            platform = int(plan.tt.ev.platform_idx[inbound.alight_event])
            complex_id = snap.complexes[snap.platforms[platform].complex_idx].id
            expected = {
                "complexId": complex_id,
                "arriveTripId": snap.trips[inbound.trip].id,
                "departTripId": snap.trips[onward.trip].id,
            }
            out.append({"kind": "explain", "query": item["query"], "expected": expected})
            if len(out) >= limit:
                return out
    return out


def _engine(snap: TimetableSnapshot, models: Any, risk: Any) -> Any:
    """A function that answers the search, explain and fallbackFrom items of a group."""
    engine = create_engine(snap, models, risk)

    def answer(item: Mapping[str, Any], overlay: RealtimeOverlay | None) -> Any:
        kind = item["kind"]
        if kind == "search":
            return to_json(engine.search(query_from_json(item["query"]), overlay))
        if kind == "explain":
            return to_json(
                engine.explain_transfer(
                    query_from_json(item["query"]), expected_from_json(item["expected"]), overlay
                )
            )
        f = item["from"]
        return to_json(
            engine.fallback_from(
                f["complexId"],
                f["platformId"],
                f["time"],
                item["to"],
                list(item["exclude"]),
                overlay,
            )
        )

    return answer
