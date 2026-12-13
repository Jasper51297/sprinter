"""The outcome log on the server (decision D16): SQLite at ``<data dir>/sprinter.db``.

Two tables:

- ``outcomes``: the ``OutcomeRecord`` as JSON (``record``), the history list's names as JSON or
  NULL (``display``), and the record's ``id`` and ``at`` as columns for lookups and ordering.
- ``settings``: server-side settings as JSON text by key (``calibration``: the learning loop's
  ``CalibrationSettings``, see ``calibration.py``).

``PRAGMA user_version`` holds the schema version (``SCHEMA_VERSION``). Every schema statement
is ``CREATE … IF NOT EXISTS``, so an older database gets the missing tables on first use. Before
it is changed, a copy is written next to it as ``sprinter.schema<old version>.db`` (mode 0600,
never overwritten), so an older server can be put back with the database it knows; when the copy
cannot be written, the database is not changed (``StoreError``). A database with a newer version
than this code knows is refused rather than changed.

- The file is created with mode 0600 (SQLite gives its journal file the same mode), and
  ``secure_delete`` overwrites deleted records.
- Every statement is parameterised.
- One connection serves the process, behind a lock; it opens on first use.
- At most ``MAX_STORED`` records are kept, the contract's ``MAX_RECORDS`` (20,000): the most
  one export or import file holds. Adding beyond that is refused (``LogFull``).
"""

from __future__ import annotations

import logging
import os
import sqlite3
import stat
import threading
from pathlib import Path

from pydantic import ValidationError

from sprinter_contracts.outcome import (
    MAX_RECORDS,
    ImportResult,
    OutcomeDisplay,
    OutcomeRecord,
    StoredOutcome,
)

SCHEMA_VERSION = 2
MAX_STORED = MAX_RECORDS

log = logging.getLogger("sprinter.outcomes")

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS outcomes ("
    " id TEXT PRIMARY KEY NOT NULL,"
    " at INTEGER NOT NULL,"
    " record TEXT NOT NULL,"
    " display TEXT"
    ")",
    "CREATE INDEX IF NOT EXISTS outcomes_by_at ON outcomes (at)",
    "CREATE TABLE IF NOT EXISTS settings ( key TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL)",
)


class StoreError(RuntimeError):
    """The outcome database cannot be used (unreadable, or a newer schema)."""


class LogFull(RuntimeError):
    """Adding these records would exceed ``MAX_STORED``."""


def _create_private(path: Path) -> None:
    """Create ``path`` empty with mode 0600 unless it exists; tighten a wider mode."""
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        mode = stat.S_IMODE(path.stat().st_mode)
        if mode & 0o077:
            path.chmod(0o600)
        return
    os.close(fd)


class OutcomeStore:
    def __init__(self, path: Path, *, max_stored: int = MAX_STORED) -> None:
        self._path = path
        self._max_stored = max_stored
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None

    def _db(self) -> sqlite3.Connection:
        """The open connection (caller holds the lock); opens and migrates on first use."""
        if self._conn is not None:
            return self._conn
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            _create_private(self._path)
            conn = sqlite3.connect(self._path, check_same_thread=False, isolation_level=None)
        except (OSError, sqlite3.Error) as exc:
            raise StoreError(f"outcome database cannot be opened ({type(exc).__name__})") from None
        try:
            conn.execute("PRAGMA secure_delete = ON")
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if version > SCHEMA_VERSION:
                raise StoreError(
                    f"outcome database has schema version {version}; this server knows "
                    f"{SCHEMA_VERSION}"
                )
            if version < SCHEMA_VERSION:
                if version >= 1:
                    self._backup(conn, version)
                with conn:
                    conn.execute("BEGIN")
                    for statement in _SCHEMA:
                        conn.execute(statement)
                    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION:d}")
        except BaseException:
            conn.close()
            raise
        self._conn = conn
        return conn

    def _backup(self, conn: sqlite3.Connection, version: int) -> None:
        """Copy the database to ``<stem>.schema<version>.db`` before migrating it."""
        target = self._path.with_name(f"{self._path.stem}.schema{version:d}.db")
        if target.exists():
            return
        try:
            _create_private(target)
            copy = sqlite3.connect(target)
            try:
                conn.backup(copy)
            finally:
                copy.close()
        except (OSError, sqlite3.Error) as exc:
            target.unlink(missing_ok=True)
            raise StoreError(
                f"outcome database not migrated: no backup could be written ({type(exc).__name__})"
            ) from None
        log.info("outcome database: schema %d copied to %s before migrating", version, target.name)

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    # -- reads --------------------------------------------------------------------------------

    @staticmethod
    def _row(record: str, display: str | None) -> StoredOutcome | None:
        try:
            return StoredOutcome(
                record=OutcomeRecord.model_validate_json(record),
                display=None if display is None else OutcomeDisplay.model_validate_json(display),
            )
        except ValidationError:
            log.warning("outcome database: skipped a row that does not match the contract")
            return None

    def list_outcomes(self) -> list[StoredOutcome]:
        """Newest first (by ``at``, then by id descending)."""
        with self._lock:
            rows = self._db().execute(
                "SELECT record, display FROM outcomes ORDER BY at DESC, id DESC"
            )
            items = [self._row(r, d) for r, d in rows.fetchall()]
        return [item for item in items if item is not None]

    def records(self) -> list[OutcomeRecord]:
        return [item.record for item in self.list_outcomes()]

    # -- writes -------------------------------------------------------------------------------

    def put(self, item: StoredOutcome) -> None:
        """Store ``item`` under its record's id, replacing a stored one with the same id."""
        record = item.record
        display = None if item.display is None else item.display.model_dump_json(by_alias=True)
        with self._lock:
            db = self._db()
            exists = db.execute("SELECT 1 FROM outcomes WHERE id = ?", (record.id,)).fetchone()
            if exists is None and self._count(db) >= self._max_stored:
                raise LogFull
            db.execute(
                "INSERT INTO outcomes (id, at, record, display) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET at = excluded.at, record = excluded.record, "
                "display = excluded.display",
                (record.id, record.at, record.model_dump_json(), display),
            )

    def set_spare(self, outcome_id: str, spare_s: int | None) -> StoredOutcome | None:
        """Set the record's ``spare_s``; None when no record has this id."""
        with self._lock:
            db = self._db()
            row = db.execute(
                "SELECT record, display FROM outcomes WHERE id = ?", (outcome_id,)
            ).fetchone()
            if row is None:
                return None
            item = self._row(row[0], row[1])
            if item is None:
                return None
            record = item.record.model_copy(update={"spare_s": spare_s})
            db.execute(
                "UPDATE outcomes SET record = ? WHERE id = ?",
                (record.model_dump_json(), outcome_id),
            )
        return StoredOutcome(record=record, display=item.display)

    def delete(self, outcome_id: str) -> bool:
        with self._lock:
            cursor = self._db().execute("DELETE FROM outcomes WHERE id = ?", (outcome_id,))
            return cursor.rowcount > 0

    def import_records(self, records: list[OutcomeRecord]) -> ImportResult:
        """Add the records whose id is new (without display names); stored ids stay as they
        are, so importing the same file again adds nothing."""
        with self._lock:
            db = self._db()
            with db:
                db.execute("BEGIN IMMEDIATE")
                room = self._max_stored - self._count(db)
                added = 0
                for record in records:
                    exists = db.execute(
                        "SELECT 1 FROM outcomes WHERE id = ?", (record.id,)
                    ).fetchone()
                    if exists is not None:
                        continue
                    if added >= room:
                        raise LogFull
                    db.execute(
                        "INSERT INTO outcomes (id, at, record, display) VALUES (?, ?, ?, NULL)",
                        (record.id, record.at, record.model_dump_json()),
                    )
                    added += 1
        return ImportResult(added=added, skipped=len(records) - added)

    # -- settings ------------------------------------------------------------------------------

    def get_setting(self, key: str) -> str | None:
        with self._lock:
            row = self._db().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row[0])

    def put_setting(self, key: str, value: str) -> None:
        with self._lock:
            self._db().execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    @staticmethod
    def _count(db: sqlite3.Connection) -> int:
        return int(db.execute("SELECT COUNT(*) FROM outcomes").fetchone()[0])
