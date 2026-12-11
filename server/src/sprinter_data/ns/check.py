"""``make ns-check``: one call each to departures, journey and trips v3, to confirm our
assumptions about the NS API with the real key.

Prints only HTTP statuses, response header *names*, the values of rate-limit headers, and the
JSON field *names* (as paths). Never the key, never response values.

Usage: SPRINTER_ENV_FILE=/path/to/.env uv run python -m sprinter_data.ns.check
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from sprinter_data.settings import SettingsError, load_settings

from .client import NsApiError, NsClient, NsResponse

AMS = ZoneInfo("Europe/Amsterdam")
RATE_HINTS = ("ratelimit", "rate-limit", "retry-after", "quota", "remaining")


def field_paths(value: Any, prefix: str = "") -> set[str]:
    """Every JSON field path in ``value`` (``a.b[].c``); list items are merged under ``[]``."""
    paths: set[str] = set()
    if isinstance(value, dict):
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            paths.add(path)
            paths |= field_paths(child, path)
    elif isinstance(value, list):
        for item in value:
            paths |= field_paths(item, f"{prefix}[]")
    return paths


def rate_limit_headers(headers: httpx.Headers) -> dict[str, str]:
    return {k: v for k, v in headers.items() if any(h in k.lower() for h in RATE_HINTS)}


def describe(label: str, response: NsResponse) -> list[str]:
    lines = [f"== {label}: HTTP {response.status}"]
    lines.append("header names: " + ", ".join(sorted({k.lower() for k in response.headers})))
    limits = rate_limit_headers(response.headers)
    lines.append(
        "rate-limit headers: "
        + (", ".join(f"{k}={v}" for k, v in sorted(limits.items())) or "(none)")
    )
    lines.append("fields:")
    lines.extend(f"  {p}" for p in sorted(field_paths(response.json)))
    return lines


def first_train_number(departures: Any) -> str | None:
    payload = departures.get("payload", {}) if isinstance(departures, dict) else {}
    for dep in payload.get("departures", []) if isinstance(payload, dict) else []:
        product = dep.get("product") if isinstance(dep, dict) else None
        number = product.get("number") if isinstance(product, dict) else None
        if isinstance(number, str) and number.isdigit():
            return number
    return None


async def run(client: NsClient, now: datetime) -> list[str]:
    out: list[str] = []
    deps = await client.departures("UT")
    out += describe("departures station=UT", deps)
    train = first_train_number(deps.json)
    if train is None:
        out.append("== journey: skipped (no train number in the departures answer)")
    else:
        out += describe("journey train=<first departure at UT>", await client.journey(train))
    when = (now + timedelta(hours=1)).astimezone(AMS).replace(second=0, microsecond=0)
    out += describe("trips v3 UT->ASD train-only", await client.trips("UT", "ASD", when))
    return out


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description="Check the NS API with the configured key.").parse_args(
        argv
    )
    try:
        key = load_settings().require_ns_key()
    except SettingsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    async def _go() -> list[str]:
        async with NsClient(key, min_interval_s=1.5) as client:
            return await run(client, datetime.now(UTC))

    try:
        lines = asyncio.run(_go())
    except NsApiError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except httpx.HTTPError as exc:
        print(f"error: {type(exc).__name__} talking to the NS API", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
