"""Synthetic NS Reisinformatie answers, shaped after real responses (field names confirmed
with `make ns-check` on 2026-12-11). Values are invented."""

from __future__ import annotations

from typing import Any


def leg(
    number: str | None,
    origin: str,
    dep: str,
    destination: str,
    arr: str,
    *,
    travel_type: str = "PUBLIC_TRANSIT",
    product_type: str = "TRAIN",
    cancelled: bool = False,
) -> dict[str, Any]:
    product: dict[str, Any] = {"type": product_type, "categoryCode": "IC"}
    if number is not None:
        product["number"] = number
    return {
        "idx": "0",
        "travelType": travel_type,
        "cancelled": cancelled,
        "product": product,
        "origin": {"stationCode": origin, "plannedDateTime": dep, "plannedTrack": "5"},
        "destination": {"stationCode": destination, "plannedDateTime": arr},
    }


def trip(
    legs: list[dict[str, Any]], *, status: str = "NORMAL", transfers: int | None = None
) -> dict[str, Any]:
    body: dict[str, Any] = {"idx": 0, "status": status, "legs": legs}
    if transfers is not None:
        body["transfers"] = transfers
    return body


TRIPS_BODY: dict[str, Any] = {
    "source": "HARP",
    "trips": [
        # Direct train.
        trip(
            [leg("2820", "UT", "2026-12-14T08:09:00+0100", "ASD", "2026-12-14T08:35:00+0100")],
            transfers=0,
        ),
        # One change, with a walking leg in between (ignored), offset written with a colon.
        trip(
            [
                leg("3520", "UT", "2026-12-14T08:12:00+01:00", "ASB", "2026-12-14T08:40:00+01:00"),
                leg(None, "ASB", "x", "ASB", "x", travel_type="WALK", product_type="WALK"),
                leg("4020", "ASB", "2026-12-14T08:45:00+01:00", "ASD", "2026-12-14T08:58:00+01:00"),
            ],
            transfers=1,
        ),
        # Duplicate of the first: dropped.
        trip(
            [leg("2820", "UT", "2026-12-14T08:09:00+0100", "ASD", "2026-12-14T08:35:00+0100")],
            transfers=0,
        ),
        # NS itself says the change is impossible: dropped.
        trip(
            [leg("2822", "UT", "2026-12-14T08:39:00+0100", "ASD", "2026-12-14T09:05:00+0100")],
            status="CHANGE_NOT_POSSIBLE",
        ),
        # Replacement bus: not train-only, dropped.
        trip(
            [
                leg(
                    "900",
                    "UT",
                    "2026-12-14T08:20:00+0100",
                    "ASD",
                    "2026-12-14T09:20:00+0100",
                    product_type="BUS",
                )
            ]
        ),
        # Cancelled leg: dropped.
        trip(
            [
                leg(
                    "2824",
                    "UT",
                    "2026-12-14T08:49:00+0100",
                    "ASD",
                    "2026-12-14T09:15:00+0100",
                    cancelled=True,
                )
            ]
        ),
        # Unparseable time: dropped.
        trip([leg("2826", "UT", "garbage", "ASD", "2026-12-14T09:25:00+0100")]),
        # Missing transfers field: derived from the leg count.
        trip(
            [
                leg("1", "UT", "2026-12-14T07:00:00+0100", "GD", "2026-12-14T07:20:00+0100"),
                leg("2", "GD", "2026-12-14T07:25:00+0100", "ASD", "2026-12-14T08:00:00+0100"),
            ]
        ),
        "not a trip",
    ],
}

DEPARTURES_BODY: dict[str, Any] = {
    "links": {"disruptions": {"uri": "/x"}},
    "payload": {
        "source": "PPV",
        "departures": [
            {"product": {"number": "abc"}},
            {"product": {"number": "2820", "type": "TRAIN"}, "plannedTrack": "5"},
        ],
    },
}

JOURNEY_BODY: dict[str, Any] = {
    "payload": {
        "productNumbers": ["2820"],
        "stops": [
            {
                "id": "UT_0",
                "stop": {"name": "Utrecht Centraal", "uicCode": "8400621"},
                "status": "ORIGIN",
                "arrivals": [],
                "departures": [
                    {
                        "plannedTime": "2026-12-14T08:09:00+0100",
                        "actualTime": "2026-12-14T08:11:00+0100",
                        "plannedTrack": "5",
                        "actualTrack": "7",
                        "cancelled": False,
                    }
                ],
            },
            {
                "id": "PASS_1",
                "stop": {"name": "Passing", "uicCode": "8400000"},
                "status": "PASSING",
                "arrivals": [],
                "departures": [],
            },
            {
                "id": "ASD_2",
                "stop": {"name": "Amsterdam Centraal", "uicCode": "8400058"},
                "status": "DESTINATION",
                "arrivals": [
                    {
                        "plannedTime": "2026-12-14T08:35:00+0100",
                        "plannedTrack": "4b",
                        "cancelled": True,
                    }
                ],
                "departures": [],
            },
        ],
    }
}

STATIONS_BODY: dict[str, Any] = {
    "payload": [
        {"code": "UT", "UICCode": "8400621", "land": "NL"},
        {"code": "ASD", "UICCode": "8400058", "land": "NL"},
        {"code": "GD", "UICCode": "8400258", "land": "NL"},
        {"code": "BHF", "UICCode": "8000000", "land": "D"},
        {"land": "NL"},
    ]
}


# NS Virtual Train (field names confirmed live on 2026-12-15; values invented). Utrecht track 7,
# train 2734: a 6-coach VIRM of 161 m drawn as 3376 px, travelling to the right, with its
# platform items at these left edges (px).
UTRECHT_ITEMS_PX = (
    ("TRAP", 847),
    ("ROLTRAP", 1103),
    ("LIFT", 1810),
    ("ROLTRAP", 2311),
    ("TRAP", 2674),
    ("TRAP", 3139),
)


def virtual_train(
    units: tuple[tuple[int, float, str], ...] = ((6, 3376, "9501"),),
    *,
    length_m: float = 161,
    pixels: float = 3376,
    rijrichting: str | None = "RECHTS",
    items: tuple[tuple[str, float], ...] = UTRECHT_ITEMS_PX,
    track: str | None = "7",
    **over: Any,
) -> dict[str, Any]:
    """An answer of ``/virtual-train-api/api/v1/trein/{number}/{station}``: units as (coaches,
    drawn width in px, unit number)."""
    body: dict[str, Any] = {
        "bron": "DVS",
        "ritnummer": 2734,
        "station": "UT",
        "type": "VIRM",
        "vervoerder": "NS",
        "ingekort": False,
        "lengte": sum(c for c, _, _ in units),
        "lengteInMeters": length_m,
        "lengteInPixels": pixels,
        "rijrichting": rijrichting,
        "bakbord": None,
        "materieeldelen": [
            {
                "materieelnummer": number,
                "type": "VIRMm2 VI",
                "faciliteiten": ["TOILET"],
                "breedte": width,
                "hoogte": 80,
                "zitplaatsen": {"zitplaatsEersteKlas": 70, "zitplaatsTweedeKlas": 400},
                "bakken": [{} for _ in range(coaches)],
                "afbeelding": "https://example.invalid/never-read.png",
            }
            for coaches, width, number in units
        ],
        "perronVoorzieningen": [
            {"type": kind, "paddingLeft": left, "width": 40, "description": ""}
            for kind, left in items
        ]
        + [{"type": "PERRONLETTER", "paddingLeft": 100, "width": 20, "description": "A"}],
    }
    if track is not None:
        body["spoor"] = track
    body.update(over)
    return body
