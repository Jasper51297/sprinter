"""Server settings, read from the environment and the server's ``.env`` file.

The ``.env`` file is gitignored and holds the secrets (NS API key, device-token hash). Its path
comes from ``SPRINTER_ENV_FILE`` (default: ``.env`` in the repository root), so a worktree or a
container can point at the one real file without copying it. Secrets are ``SecretStr`` so they
never show up in a ``repr``, a log line or a traceback.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE_VAR = "SPRINTER_ENV_FILE"


class SettingsError(RuntimeError):
    """A required setting is missing. The message names the setting, never its value."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", env_file_encoding="utf-8")

    # Secrets / identity (from .env).
    ns_api_key: SecretStr | None = None
    sprinter_device_token_sha256: SecretStr | None = None
    ovapi_user_agent_contact: str | None = None
    sprinter_public_origin: str | None = None

    # Paths (overridable per environment; defaults suit a checkout).
    sprinter_data_dir: Path = REPO_ROOT / "data"
    sprinter_static_dir: Path | None = None  # built PWA (web/app/dist); served at / if present
    sprinter_stations_dir: Path | None = None  # station artefacts; default <data>/stations

    # Service days in each nightly snapshot (today first). More days: plan further ahead and
    # stay usable offline longer, at a larger daily download (~0.7 MB gzipped per day).
    sprinter_snapshot_days: int = Field(default=5, ge=1, le=14)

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


class DataPaths:
    """Where every runtime artefact lives, relative to one data directory (a volume in Docker)."""

    def __init__(self, data_dir: Path, stations_dir: Path | None = None) -> None:
        self.data = data_dir
        self.runtime = data_dir / "runtime"
        self.snapshots = self.runtime / "snapshots"
        self.current_snapshot = self.snapshots / "current.json"
        self.overlay = self.runtime / "overlay.json"
        self.feeds = data_dir / "raw" / "gtfs-nl"
        self.archive = data_dir / "archive" / "realtime"
        self.rdt = data_dir / "raw" / "rdt"
        self.delay_model = data_dir / "models" / "delay-model.json"
        self.database = data_dir / "sprinter.db"  # the outcome log (sprinter_api/outcomes.py)
        self.stations = stations_dir if stations_dir is not None else data_dir / "stations"
        self.modes = REPO_ROOT / "config" / "modes.yaml"


def env_file_path() -> Path:
    raw = os.environ.get(ENV_FILE_VAR)
    return Path(raw) if raw else REPO_ROOT / ".env"


def load_settings(env_file: Path | None = None) -> Settings:
    """Load settings from the process environment plus the ``.env`` file (if it exists)."""
    path = env_file if env_file is not None else env_file_path()
    return Settings(_env_file=path if path.is_file() else None)
