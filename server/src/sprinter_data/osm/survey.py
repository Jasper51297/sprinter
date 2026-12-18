"""OSM coverage survey of the target complexes, as Markdown (input to docs/station-coverage.md).

Per complex: which OSM platforms exist and how their refs look, how GTFS platforms map onto
them, what the pedestrian network contains (footways, corridors, steps with incline / level /
step_count, escalators via ``conveying``, lifts, tunnels, bridges, indoor tagging), whether
the graph connects the platforms, and the gaps found.

Usage:
    uv run python -m sprinter_data.osm.survey [--stations rtd,ut] > survey.md
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from .build import OVERRIDES_DIR, StationReport, build_station, overrides_for
from .download import DEFAULT_DIR, PBF_NAME
from .extract import DEFAULT_CLIP_DIR, ensure_clips
from .model import OsmData, load_osm
from .quality import parse_gate_note, routed_pair_count
from .targets import TARGETS_FILE, choose_targets, parse_stations


def _count(c: Counter[str | None]) -> str:
    return ", ".join(f"{k if k is not None else '(none)'}: {v}" for k, v in c.most_common()) or "-"


def network_stats(d: OsmData) -> dict[str, str]:
    ways = list(d.ways.values())
    hw: Counter[str | None] = Counter(w.tags.get("highway") for w in ways if "highway" in w.tags)
    steps = [w for w in ways if w.tags.get("highway") == "steps"]
    stairs = [w for w in steps if w.tags.get("conveying") in (None, "no")]
    esc = [w for w in steps if w.tags.get("conveying") not in (None, "no")]
    lifts_n = sum(1 for n in d.nodes.values() if n.tags.get("highway") == "elevator")
    lifts_w = sum(1 for w in ways if w.tags.get("highway") == "elevator")
    walk = [w for w in ways if "highway" in w.tags]
    return {
        "highway": _count(hw),
        "stairs": (
            f"{len(stairs)} (incline: {sum('incline' in w.tags for w in stairs)}, "
            f"step_count: {sum('step_count' in w.tags for w in stairs)}, "
            f"level: {sum('level' in w.tags for w in stairs)})"
        ),
        "escalators": (
            f"{len(esc)} (conveying: "
            f"{_count(Counter(w.tags.get('conveying') for w in esc))}; "
            f"incline: {sum('incline' in w.tags for w in esc)})"
        ),
        "lifts": f"{lifts_n} elevator nodes, {lifts_w} elevator ways",
        "tunnel/bridge": (
            f"{sum(w.tags.get('tunnel') not in (None, 'no') for w in walk)} tunnel, "
            f"{sum(w.tags.get('bridge') not in (None, 'no') for w in walk)} bridge walkways"
        ),
        "level tags": f"{sum('level' in w.tags for w in walk)} walkways with level=*",
        "indoor": _count(Counter(w.tags.get("indoor") for w in ways if "indoor" in w.tags)),
        "crossings": (
            f"{sum(n.tags.get('railway') == 'crossing' for n in d.nodes.values())} "
            "railway=crossing nodes"
        ),
        "gates": _count(
            Counter(
                n.tags.get("barrier")
                for n in d.nodes.values()
                if n.tags.get("barrier") in ("turnstile", "gate", "full-height_turnstile")
            )
        ),
    }


def survey_markdown(r: StationReport, data: OsmData) -> str:
    a, g = r.artefact, r.graph
    n = len(a.platforms)
    lines = [
        f"### {a.name} ({r.target.iff_code}, `{a.complex_id}`)",
        "",
        f"- **Verdict:** `{a.coverage.value}`; {n - len(a.unmapped_platforms)}/{n} GTFS platforms "
        f"mapped; {len(a.pairs)}/{routed_pair_count([p.mode for p in a.platforms])} ordered "
        "pairs routed.",
        f"- Clip: {len(data.nodes)} nodes, {len(data.ways)} ways, {len(data.relations)} relations; "
        f"graph {g.stats.get('graph_nodes', 0)} nodes / {g.stats.get('graph_edges', 0)} edges.",
        "",
        "OSM platforms:",
        "",
        "| OSM | ref | mode | form | level / layer | name |",
        "|---|---|---|---|---|---|",
    ]
    for f in sorted(g.platforms, key=lambda f: (f.tags.get("ref") or "~", f.key)):
        t = f.tags
        lines.append(
            f"| `{f.key}` | {t.get('ref') or t.get('local_ref') or '-'} | "
            f"{f.mode.value if f.mode else '?'} | {'area' if f.area else 'line'} | "
            f"{t.get('level', '-')} / {t.get('layer', '-')} | {t.get('name', '-')} |"
        )
    lines += ["", "GTFS -> OSM:", "", "| GTFS stop | code | mode | OSM | how | access points |"]
    lines.append("|---|---|---|---|---|---|")
    aps = {p.platform_id: len(p.access_points) for p in a.platforms}
    for m in r.matches:
        lines.append(
            f"| {m.platform.platform_id} | {m.platform.code or '-'} | {m.platform.mode.value} | "
            f"{', '.join(f'`{f.key}`' for f in m.features) or '-'} | {m.how} | "
            f"{aps.get(m.platform.platform_id, 0)} |"
        )
    lines += ["", "Pedestrian network in the clip:", ""]
    lines += [f"- {k}: {v}" for k, v in network_stats(data).items()]
    issues = Counter(i.split(": ", 1)[1] if ": " in i else i for i in g.issues)
    gate_notes = [n for n in a.notes if parse_gate_note(n) is not None]
    if gate_notes:
        lines += ["", "Rejected by the plausibility gates (left to the engine's heuristic):", ""]
        lines += [f"- {n}" for n in gate_notes[:20]]
        if len(gate_notes) > 20:
            lines.append(f"- … {len(gate_notes) - 20} more")
    flagged = [n for n in a.notes if "best running path" in n or "only connected by a lift" in n]
    if flagged:
        lines += ["", "Flagged (kept):", ""]
        lines += [f"- {n}" for n in flagged]
    if issues or r.missing_pairs or r.rejected_paths:
        lines += ["", "Gaps:", ""]
        for msg, k in issues.most_common(8):
            lines.append(f"- {k}x {msg}")
        if r.missing_pairs:
            labels = {m.platform.platform_id: m.platform.label for m in r.matches}
            shown = ", ".join(f"{labels[x]}->{labels[y]}" for x, y in r.missing_pairs[:20])
            lines.append(f"- {len(r.missing_pairs)} pairs without a path: {shown}")
        if r.rejected_paths:
            lines.append(f"- rejected by sanity checks: {'; '.join(r.rejected_paths[:6])}")
    unknown = sum(1 for e in g.edges() if e.note and "direction unknown" in e.note)
    estimated = sum(1 for e in g.edges() if e.note and "estimated" in e.note)
    lines.append(
        f"- vertical edges with unknown direction: {unknown}; with estimated rise: {estimated}"
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OSM coverage survey of target stations.")
    parser.add_argument(
        "--stations", default="", help="IFF codes or complex ids; default: every target"
    )
    parser.add_argument("--targets", type=Path, default=TARGETS_FILE, help="targets file")
    parser.add_argument(
        "--fixture", default=None, help="take the targets from this fixture's snapshot instead"
    )
    parser.add_argument("--pbf", type=Path, default=DEFAULT_DIR / PBF_NAME)
    parser.add_argument("--clips", type=Path, default=DEFAULT_CLIP_DIR)
    parser.add_argument("--overrides", type=Path, default=OVERRIDES_DIR)
    args = parser.parse_args(argv)
    targets = choose_targets(args.fixture, args.targets, parse_stations(args.stations))
    manifest = ensure_clips(targets, pbf=args.pbf, clip_dir=args.clips)
    print(f"Source: {manifest.source.file}, OSM timestamp {manifest.source.osm_timestamp}\n")
    for t in targets:
        data = load_osm(args.clips / manifest.clips[t.complex_id].file)
        report = build_station(
            t, data, source=manifest.source, overrides=overrides_for(t, args.overrides)
        )
        print(survey_markdown(report, data))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
