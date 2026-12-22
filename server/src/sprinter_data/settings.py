"""Server settings, read from the environment and the server's ``.env`` file.

The ``.env`` file is gitignored and holds the secrets (NS API key, device-token hash). Its path
comes from ``SPRINTER_ENV_FILE`` (default: ``.env`` in the repository root), so a worktree or a
container can point at the one real file without copying it. Secrets are ``SecretStr`` so they
never show up in a ``repr``, a log line or a traceback, and an invalid setting is reported by its
name only (``SettingsError``), never with its value.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Annotated, Final, Literal

from pydantic import BeforeValidator, Field, SecretStr, StringConstraints, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from sprinter_contracts.account import OperatorText, OperatorTexts
from sprinter_contracts.common import PlainText
from sprinter_contracts.line_delay_model import LINE_DELAY_FILE
from sprinter_contracts.realtime import OVERLAY_FILE

REPO_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE_VAR = "SPRINTER_ENV_FILE"
# NS's standard change time per station (decision D28): committed, CC0, shipped in the image.
CHANGE_TIMES_FILE = REPO_ROOT / "data" / "official" / "ns-change-times.csv"


class SettingsError(RuntimeError):
    """A required setting is missing or invalid. The message names the setting, never its value."""


def _trimmed_or_unset(value: object) -> object:
    """An operator text without surrounding spaces; a blank one is unset."""
    if not isinstance(value, str):
        return value
    return value.strip() or None


MAX_OPERATOR_NAME: Final = 120
MAX_OPERATOR_TEXT: Final = 200
OperatorName = Annotated[
    Annotated[PlainText, StringConstraints(max_length=MAX_OPERATOR_NAME)] | None,
    BeforeValidator(_trimmed_or_unset),
]
"""A privacy-notice text of the operator: plain text (``plain_text``) once trimmed; unset when
blank."""
OperatorSetting = Annotated[
    Annotated[PlainText, StringConstraints(max_length=MAX_OPERATOR_TEXT)] | None,
    BeforeValidator(_trimmed_or_unset),
]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", env_file_encoding="utf-8")

    # Secrets / identity (from .env).
    ns_api_key: SecretStr | None = None
    sprinter_device_token_sha256: SecretStr | None = None
    ovapi_user_agent_contact: str | None = None
    sprinter_public_origin: str | None = None
    # "signed": this maintainer signed the GOVI/NDOV agreement, so `make ns-change-times` may
    # download NS IFF (decision D28). Not a secret; nothing else reads it.
    sprinter_ndov_agreement: str | None = None

    # Paths (overridable per environment; defaults suit a checkout).
    sprinter_data_dir: Path = REPO_ROOT / "data"
    sprinter_static_dir: Path | None = None  # built PWA (web/app/dist); served at / if present
    sprinter_stations_dir: Path | None = None  # station artefacts; default <data>/stations

    # Service days in each nightly snapshot (today first). More days: plan further ahead, at a
    # larger snapshot and a larger engine in the api container's memory.
    sprinter_snapshot_days: int = Field(default=5, ge=1, le=14)

    # Accounts (decisions D17-D20; docs/deploy.md lists them). Retention, in days.
    sprinter_inactive_days: int = Field(default=548, ge=30, le=3650)
    sprinter_audit_days: int = Field(default=365, ge=7, le=3650)
    # Sign-up defaults until the admin changes them in the app.
    sprinter_sign_up_mode: Literal["open", "invite", "closed"] = "open"
    sprinter_sign_ups_per_address_hour: int = Field(default=3, ge=1, le=1000)
    sprinter_sign_ups_per_day: int = Field(default=20, ge=1, le=10_000)
    sprinter_max_accounts: int = Field(default=200, ge=1, le=100_000)
    # Rate limits.
    sprinter_searches_per_account_minute: int = Field(default=30, ge=1, le=10_000)
    sprinter_searches_per_address_minute: int = Field(default=60, ge=1, le=10_000)
    sprinter_live_per_account_minute: int = Field(default=12, ge=1, le=10_000)
    sprinter_live_ns_calls_per_minute: int = Field(default=60, ge=1, le=10_000)
    sprinter_live_ns_calls_per_account_minute: int = Field(default=10, ge=1, le=10_000)
    # Calls to NS Virtual Train behind /api/coach (decision D30); cached answers are free.
    sprinter_coach_ns_calls_per_minute: int = Field(default=30, ge=1, le=10_000)
    sprinter_coach_ns_calls_per_account_minute: int = Field(default=12, ge=1, le=10_000)
    sprinter_imports_per_account_hour: int = Field(default=3, ge=1, le=1000)
    sprinter_writes_per_account_minute: int = Field(default=60, ge=1, le=10_000)
    sprinter_reads_per_account_minute: int = Field(default=120, ge=1, le=10_000)
    sprinter_exports_per_account_hour: int = Field(default=3, ge=1, le=1000)
    # The database's size cap in MiB: above it, outcome writes are refused (507 storage-full).
    sprinter_max_database_mb: int = Field(default=4096, ge=16, le=1_000_000)
    # Calibrated engines kept in memory (about 58 MiB each on a 5-day snapshot).
    sprinter_calibrated_engines: int = Field(default=4, ge=1, le=32)

    # Who runs this server, for the privacy notice (shown to everyone who opens the app; not
    # secret). Each text is used in both languages; its *_NL variant replaces it in Dutch. An
    # unset text shows as a placeholder in the app.
    sprinter_operator_name: OperatorName = None
    sprinter_operator_name_nl: OperatorName = None
    sprinter_operator_contact: OperatorSetting = None
    sprinter_operator_contact_nl: OperatorSetting = None
    sprinter_backup_retention: OperatorSetting = None
    sprinter_backup_retention_nl: OperatorSetting = None
    sprinter_proxy_logs: OperatorSetting = None
    sprinter_proxy_logs_nl: OperatorSetting = None

    @property
    def paths(self) -> DataPaths:
        return DataPaths(self.sprinter_data_dir, self.sprinter_stations_dir)

    def require_ns_key(self) -> SecretStr:
        if self.ns_api_key is None or not self.ns_api_key.get_secret_value().strip():
            raise SettingsError("NS_API_KEY is not set (see .env.example)")
        return self.ns_api_key

    def require_ovapi_contact(self) -> str:
        if not self.ovapi_user_agent_contact or not self.ovapi_user_agent_contact.strip():
            raise SettingsError("OVAPI_USER_AGENT_CONTACT is not set (see .env.example)")
        return self.ovapi_user_agent_contact.strip()

    def operator_texts(self) -> OperatorTexts:
        """The privacy notice's operator texts: each in English and Dutch, or null when unset."""

        def text(value: str | None, dutch: str | None) -> OperatorText | None:
            return None if value is None else OperatorText(en=value, nl=dutch or value)

        return OperatorTexts(
            name=text(self.sprinter_operator_name, self.sprinter_operator_name_nl),
            contact=text(self.sprinter_operator_contact, self.sprinter_operator_contact_nl),
            backup_retention=text(
                self.sprinter_backup_retention, self.sprinter_backup_retention_nl
            ),
            proxy_logs=text(self.sprinter_proxy_logs, self.sprinter_proxy_logs_nl),
        )


class DataPaths:
    """Where every runtime artefact lives, relative to one data directory (a volume in Docker)."""

    def __init__(self, data_dir: Path, stations_dir: Path | None = None) -> None:
        self.data = data_dir
        self.runtime = data_dir / "runtime"
        self.snapshots = self.runtime / "snapshots"
        self.current_snapshot = self.snapshots / "current.json"
        self.overlay = self.runtime / OVERLAY_FILE
        self.feeds = data_dir / "raw" / "gtfs-nl"
        self.archive = data_dir / "archive" / "realtime"
        self.rdt = data_dir / "raw" / "rdt"
        self.delay_model = data_dir / "models" / "delay-model.json"
        # Metro, tram and bus (decision R5): fitted from this server's archive, never committed.
        self.line_delay_model = data_dir / "models" / LINE_DELAY_FILE
        # Taken by the worker's heavy jobs and by a fit started by hand (sprinter_data.heavy_lock).
        self.heavy_lock = self.runtime / ".heavy-jobs.lock"
        self.database = data_dir / "sprinter.db"  # the outcome log (sprinter_api/outcomes.py)
        self.stations = stations_dir if stations_dir is not None else data_dir / "stations"
        self.modes = REPO_ROOT / "config" / "modes.yaml"
        self.station_aliases = REPO_ROOT / "config" / "station-aliases.yaml"
        self.change_times = CHANGE_TIMES_FILE


def env_file_path() -> Path:
    raw = os.environ.get(ENV_FILE_VAR)
    return Path(raw) if raw else REPO_ROOT / ".env"


def load_settings(env_file: Path | None = None) -> Settings:
    """Load settings from the process environment plus the ``.env`` file (if it exists).

    An invalid value raises ``SettingsError`` naming the settings, without pydantic's message,
    which would quote the value."""
    path = env_file if env_file is not None else env_file_path()
    try:
        return Settings(_env_file=path if path.is_file() else None)
    except ValidationError as e:
        names = sorted({str(err["loc"][0]).upper() for err in e.errors() if err["loc"]})
        raise SettingsError(f"invalid setting: {', '.join(names)} (see .env.example)") from None
