"""Load what the engine needs from disk (the engine itself does no I/O)."""

from __future__ import annotations

import json
from pathlib import Path

from sprinter_contracts.delay_model import DelayModel
from sprinter_contracts.station import PathSegment, PlatformPair, StationArtefact
from sprinter_engine.snapshot import snapshot_from_tables
from sprinter_engine.types import TimetableSnapshot

from ..snapshot.arrow_io import read_snapshot, release_arrow_memory


def load_snapshot(directory: Path) -> TimetableSnapshot:
    """The snapshot in ``directory``; read_snapshot checks its hashes, schemas and references."""
    snapshot = snapshot_from_tables(*read_snapshot(directory))
    release_arrow_memory()
    return snapshot


def load_station_artefacts(directory: Path) -> dict[str, StationArtefact]:
    """Station artefacts (``*.json`` in ``directory``) by complex id; empty when the directory
    does not exist. Equal path segments of one artefact share one instance (``read_artefact``)."""
    stations: dict[str, StationArtefact] = {}
    if not directory.exists():
        return stations
    for file in sorted(directory.glob("*.json")):
        artefact = read_artefact(file.read_text(encoding="utf-8"))
        stations[artefact.complex_id] = artefact
    return stations


def read_artefact(text: str) -> StationArtefact:
    """A station artefact from its JSON text, validated pair by pair, with equal path segments
    as one instance. The paths of one station repeat the same stairs and corridors many times
    (several candidate paths per pair), and contract models are immutable, so sharing them only
    saves memory."""
    raw = json.loads(text)
    if not isinstance(raw, dict) or not isinstance(raw.get("pairs"), list):
        return StationArtefact.model_validate(raw)  # reports what is wrong
    shared: dict[tuple[object, ...], PathSegment] = {}

    def one(s: PathSegment) -> PathSegment:
        key = (s.kind, s.length_m, s.rise_m, s.label, tuple(s.safety_flags))
        return shared.setdefault(key, s)

    pairs: list[PlatformPair] = []
    raw_pairs: list[object] = raw.pop("pairs")
    raw_pairs.reverse()
    while raw_pairs:  # each pair's JSON is dropped once it is validated
        pair = PlatformPair.model_validate(raw_pairs.pop())
        paths = [
            p.model_copy(update={"segments": [one(s) for s in p.segments]}) for p in pair.paths
        ]
        pairs.append(pair.model_copy(update={"paths": paths}))
    return StationArtefact.model_validate({**raw, "pairs": pairs})


def load_delay_model(file: Path) -> DelayModel | None:
    """The delay model, or None when the file does not exist."""
    if not file.exists():
        return None
    return DelayModel.model_validate_json(file.read_text(encoding="utf-8"))
