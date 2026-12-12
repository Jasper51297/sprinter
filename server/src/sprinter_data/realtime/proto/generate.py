"""Regenerate the Python bindings for GTFS-Realtime and the OVapi extension.

Sources (committed next to this file, verbatim):

- ``gtfs-realtime.proto``: https://raw.githubusercontent.com/google/transit/master/gtfs-realtime/proto/gtfs-realtime.proto
  (Apache-2.0), fetched 2026-12-11.
- ``gtfs-realtime-OVapi.proto``: https://gtfs.ovapi.nl/nl/gtfs-realtime-OVapi.proto
  (CC BY 3.0), fetched 2026-12-11.

protoc emits ``import gtfs_realtime_pb2`` (absolute) in the OVapi ``.py`` and ``.pyi``; that
line is rewritten to a relative import so the bindings live inside this package. Needs the dev
dependency ``grpcio-tools``.

Usage: uv run python -m sprinter_data.realtime.proto.generate
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROTOS = ("gtfs-realtime.proto", "gtfs-realtime-OVapi.proto")
FIXES = {
    "gtfs_realtime_OVapi_pb2.py": (
        "import gtfs_realtime_pb2 as gtfs__realtime__pb2",
        "from . import gtfs_realtime_pb2 as gtfs__realtime__pb2",
    ),
    "gtfs_realtime_OVapi_pb2.pyi": (
        "import gtfs_realtime_pb2 as _gtfs_realtime_pb2",
        "from . import gtfs_realtime_pb2 as _gtfs_realtime_pb2",
    ),
}


def main() -> int:
    from grpc_tools import protoc  # type: ignore[import-untyped]  # dev-only tool

    args = ["protoc", f"-I{HERE}", f"--python_out={HERE}", f"--pyi_out={HERE}"]
    if protoc.main([*args, *(str(HERE / p) for p in PROTOS)]) != 0:
        print("protoc failed", file=sys.stderr)
        return 1
    for name, (old, new) in FIXES.items():
        path = HERE / name
        text = path.read_text(encoding="utf-8")
        if old not in text:
            print(f"{name}: expected import line not found", file=sys.stderr)
            return 1
        path.write_text(text.replace(old, new), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
