"""Export the contracts as JSON Schema.

Outputs (all deterministic and committed; ``--check``, run by ``make codegen-check`` within
``make check``, fails when one is out of date):
- ``contracts/schema/contracts.schema.json``: the data-file and API models in one schema; the
  TypeScript types in ``web/contracts/src/generated/contracts.ts`` are generated from it.
- ``contracts/schema/{golden-case,negative-case,mode-config,station-aliases}.schema.json``: for
  editor validation of the hand-written YAML files (yaml-language-server).

Usage: uv run python -m sprinter_contracts.export [--check]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from pydantic.json_schema import GenerateJsonSchema, JsonSchemaMode, models_json_schema
from pydantic_core import CoreSchema

from .account import (
    AccountEventsPage,
    AccountExport,
    AccountSettings,
    AccountSettingsUpdate,
    ActiveProfile,
    AdminAccountList,
    AuditPage,
    AuthState,
    BulkAction,
    BulkResult,
    ClaimFinish,
    ClaimStart,
    DeleteAccount,
    DisabledUpdate,
    FavouritesUpdate,
    FavouritesView,
    InviteCreate,
    LinkCreated,
    LinkList,
    PasskeyFinish,
    PasskeyOptions,
    PasskeyRename,
    PasskeyView,
    ProfilesUpdate,
    ProfilesView,
    RecoverWithCode,
    RecoverWithLink,
    RecoveryCodes,
    RoleUpdate,
    SessionView,
    SignUpResult,
    SignUpSettings,
    SignUpStart,
    SignUpView,
)
from .aliases import StationAliases
from .baseline import BaselineRecording
from .calibration import CalibrationSettings, CalibrationView
from .cases import GoldenCase, NegativeCase, ResolvedCaseSet
from .coach import CoachRequest, CoachView
from .delay_model import DelayModel
from .line_delay_model import LineDelayModel
from .modes import ModeConfig
from .outcome import ImportResult, OutcomeExport, SpareUpdate, StoredOutcome
from .realtime import LiveRequest, LiveResponse, OverlayHeader
from .search import (
    ApiError,
    ReestimateRequest,
    SearchRequest,
    SearchView,
    StationOption,
    StatusView,
    TransferEstimate,
)
from .snapshot import SnapshotManifest
from .station import StationArtefact

REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_DIR = REPO_ROOT / "contracts" / "schema"

# The models in the combined schema, each with the direction that matters: "serialization" =
# the shape Python writes; "validation" = the shape Python accepts.
BOUNDARY_MODELS: tuple[tuple[type[BaseModel], JsonSchemaMode], ...] = (
    (SnapshotManifest, "serialization"),
    (StationArtefact, "serialization"),
    (DelayModel, "serialization"),
    (LineDelayModel, "serialization"),
    (OverlayHeader, "serialization"),
    (LiveRequest, "validation"),
    (LiveResponse, "serialization"),
    (ResolvedCaseSet, "serialization"),
    (BaselineRecording, "serialization"),
    (OutcomeExport, "validation"),
    (ModeConfig, "serialization"),
    (SearchRequest, "validation"),
    (SearchView, "serialization"),
    (ReestimateRequest, "validation"),
    (TransferEstimate, "serialization"),
    # The request carries an itinerary as the search wrote it: one (serialization) shape.
    (CoachRequest, "serialization"),
    (CoachView, "serialization"),
    (StationOption, "serialization"),
    (StatusView, "serialization"),
    # The outcome log: the app writes and reads the same records, so one (validation) shape.
    (StoredOutcome, "validation"),
    (SpareUpdate, "validation"),
    (ImportResult, "serialization"),
    (CalibrationView, "serialization"),
    (CalibrationSettings, "validation"),
    (ApiError, "validation"),
    # Accounts (decisions D17-D20): requests the app sends, answers it reads.
    (AuthState, "serialization"),
    (SignUpStart, "validation"),
    (ClaimStart, "validation"),
    (PasskeyOptions, "serialization"),
    (PasskeyFinish, "validation"),
    (ClaimFinish, "validation"),
    (SignUpResult, "serialization"),
    (RecoverWithCode, "validation"),
    (RecoverWithLink, "validation"),
    (PasskeyView, "serialization"),
    (PasskeyRename, "validation"),
    (SessionView, "serialization"),
    (RecoveryCodes, "serialization"),
    (DeleteAccount, "validation"),
    (ProfilesView, "serialization"),
    (ProfilesUpdate, "validation"),
    (ActiveProfile, "validation"),
    (FavouritesView, "serialization"),
    (FavouritesUpdate, "validation"),
    (AccountSettings, "validation"),
    (AccountSettingsUpdate, "validation"),
    # Holds outcome records: the one (validation) shape the outcome log uses everywhere.
    (AccountExport, "validation"),
    (AdminAccountList, "serialization"),
    (RoleUpdate, "validation"),
    (DisabledUpdate, "validation"),
    (InviteCreate, "validation"),
    (LinkCreated, "serialization"),
    (LinkList, "serialization"),
    (SignUpSettings, "validation"),
    (SignUpView, "serialization"),
    (BulkAction, "validation"),
    (BulkResult, "serialization"),
    (AuditPage, "serialization"),
    (AccountEventsPage, "serialization"),
)

# Hand-written YAML files get their own standalone schema for editor support.
AUTHORING_MODELS: dict[str, type[BaseModel]] = {
    "golden-case": GoldenCase,
    "negative-case": NegativeCase,
    "mode-config": ModeConfig,
    "station-aliases": StationAliases,
}


class _NoFieldTitles(GenerateJsonSchema):
    """Keep model titles (they become TS type names) but drop per-field titles, which
    json-schema-to-typescript would otherwise turn into noise aliases like `ComplexId2`."""

    def field_title_should_be_set(self, schema: CoreSchema) -> bool:
        return False


def _dump(obj: Any) -> str:
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def render_outputs() -> dict[Path, str]:
    """Return every output file and its exact content."""
    outputs: dict[Path, str] = {}

    _, combined = models_json_schema(
        BOUNDARY_MODELS, title="SprinterContracts", schema_generator=_NoFieldTitles
    )
    combined["description"] = (
        "All Sprinter boundary contracts. Generated from pydantic models; do not edit."
    )
    outputs[SCHEMA_DIR / "contracts.schema.json"] = _dump(combined)

    for name, model in AUTHORING_MODELS.items():
        schema = model.model_json_schema(mode="validation", schema_generator=_NoFieldTitles)
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        outputs[SCHEMA_DIR / f"{name}.schema.json"] = _dump(schema)
    return outputs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export Sprinter contracts.")
    parser.add_argument("--check", action="store_true", help="fail if outputs are out of date")
    args = parser.parse_args(argv)

    stale: list[Path] = []
    for path, content in render_outputs().items():
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current == content:
            continue
        if args.check:
            stale.append(path)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
            print(f"wrote {path.relative_to(REPO_ROOT)}")

    if stale:
        for path in stale:
            print(f"out of date: {path.relative_to(REPO_ROOT)}", file=sys.stderr)
        print("run `make codegen` and commit the result", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
