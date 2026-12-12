"""Load what the engine needs from disk (the engine itself does no I/O)."""

from __future__ import annotations

from pathlib import Path

from sprinter_contracts.delay_model import DelayModel
from sprinter_contracts.station import StationArtefact
from sprinter_engine.snapshot import snapshot_from_tables
from sprinter_engine.types import TimetableSnapshot

from ..snapshot.arrow_io import read_snapshot


def load_snapshot(directory: Path) -> TimetableSnapshot:
    """The snapshot in ``directory``; read_snapshot checks its hashes, schemas and references."""
    return snapshot_from_tables(*read_snapshot(directory))


def load_station_artefacts(directory: Path) -> dict[str, StationArtefact]:
    """Station artefacts (``*.json`` in ``directory``) by complex id; empty when the directory
    does not exist."""
    stations: dict[str, StationArtefact] = {}
    if not directory.exists():
        return stations
    for file in sorted(directory.glob("*.json")):
        artefact = StationArtefact.model_validate_json(file.read_text(encoding="utf-8"))
        stations[artefact.complex_id] = artefact
    return stations


def load_delay_model(file: Path) -> DelayModel | None:
    """The delay model, or None when the file does not exist."""
    if not file.exists():
        return None
    return DelayModel.model_validate_json(file.read_text(encoding="utf-8"))
