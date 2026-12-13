"""The outcome log on the server (decision D16): SQLite at ``<data dir>/sprinter.db``.

Two tables:

- ``outcomes``: the ``OutcomeRecord`` as JSON (``record``), the history list's names as JSON or
  NULL (``display``), and the record's ``id`` and ``at`` as columns for lookups and ordering.
- ``settings``: server-side settings as JSON text by key (``calibration``: the learning loop's
  ``CalibrationSettings``, see ``calibration.py``).

``PRAGMA user_version`` holds the schema version (``SCHEMA_VERSION``). Every schema statement
is ``CREATE … IF NOT EXISTS``, so an older database gets the missing tables on first use. A
database with a newer version than this code knows is refused rather than changed.

**Backup before a migration** (``backup_before_migration``, for any older schema version). The
database is copied next to it as ``sprinter.schema<old version>.db`` (mode 0600): to a temporary
file in the same directory first, which is flushed to disk, checked (``PRAGMA integrity_check``,
the old schema version, and every table's row count and content checksum equal to the
original's) and only then renamed into place. An existing backup that passes the same checks is
kept; one that does not (empty, cut short, or of another state of the log) counts as missing and
is written again. When no valid copy can be written, the
database is not changed (``StoreError``). The backup holds the outcome log as it was before the
migration, outcomes deleted since included.

**Back-off.** When the database cannot be opened, migrated or backed up, the store answers
``StoreError`` at once for the next ``RETRY_S`` seconds (doubling up to ``RETRY_MAX_S``) instead
of trying again on every request. A request (every call except the background fit's reads,
``background=True``) may try once early, at most every ``EARLY_RETRY_S`` seconds, so the log
comes back soon after the volume does. When the database opens after a failure, the store calls
``on_recover`` (the engine host then learns again).

- The file is created with mode 0600 (SQLite gives its journal file the same mode), and
  ``secure_delete`` overwrites deleted records.
- Every statement is parameterised.
- One connection serves the process, behind a lock; it opens on first use.
- At most ``MAX_STORED`` records are kept, the contract's ``MAX_RECORDS`` (20,000): the most
  one export or import file holds. Adding beyond that is refused (``LogFull``).
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import math
import os
import sqlite3
import stat
import threading
import time
from collections.abc import Callable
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
RETRY_S = 60.0
RETRY_MAX_S = 1800.0
"""After a failure to open, migrate or back up the database: the first wait, and the longest."""
EARLY_RETRY_S = 10.0
"""During the wait, a request may try again at most this often."""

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


def backup_path(path: Path, version: int) -> Path:
    """Where the copy of ``path`` at schema ``version`` goes: ``<stem>.schema<version>.db``."""
    return path.with_name(f"{path.stem}.schema{version:d}.db")


def _table_digests(conn: sqlite3.Connection) -> dict[str, tuple[int, str]]:
    """Every table's row count and a SHA-256 of its rows in rowid order."""
    names = [
        str(row[0])
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name"
        )
    ]
    digests: dict[str, tuple[int, str]] = {}
    for name in names:
        quoted = '"' + name.replace('"', '""') + '"'  # a table name from sqlite_master
        digest = hashlib.sha256()
        count = 0
        for row in conn.execute(f"SELECT * FROM {quoted} ORDER BY rowid"):  # noqa: S608
            digest.update(repr(row).encode())
            count += 1
        digests[name] = (count, digest.hexdigest())
    return digests


def _is_copy(path: Path, version: int, digests: dict[str, tuple[int, str]]) -> bool:
    """True when ``path`` is an intact SQLite database at ``version`` with these tables, rows
    and contents."""
    try:
        if path.stat().st_size == 0:
            return False
        copy = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    except (OSError, sqlite3.Error):
        return False
    try:
        intact = copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return (
            intact
            and int(copy.execute("PRAGMA user_version").fetchone()[0]) == version
            and _table_digests(copy) == digests
        )
    except sqlite3.Error:
        return False
    finally:
        copy.close()


def _fsync(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def backup_before_migration(conn: sqlite3.Connection, path: Path, version: int) -> Path:
    """Copy the database ``conn`` (the file ``path``, at schema ``version``) to
    ``backup_path(path, version)`` unless a valid copy is there; raises ``StoreError`` when none
    can be written. Writes a temporary file, flushes and checks it, then renames it."""
    target = backup_path(path, version)
    digests = _table_digests(conn)
    if _is_copy(target, version, digests):
        return target
    temp = target.with_name(target.name + ".tmp")
    try:
        temp.unlink(missing_ok=True)
        _create_private(temp)
        copy = sqlite3.connect(temp)
        try:
            conn.backup(copy)
        finally:
            copy.close()
        _fsync(temp)
        if not _is_copy(temp, version, digests):
            raise sqlite3.DatabaseError("the copy does not match the database")
        os.replace(temp, target)
        with contextlib.suppress(OSError):  # not every file system syncs a directory
            _fsync(target.parent)
    except (OSError, sqlite3.Error) as exc:
        with contextlib.suppress(OSError):
            temp.unlink(missing_ok=True)
        raise StoreError(
            f"outcome database not migrated: no backup could be written ({type(exc).__name__})"
        ) from None
    log.info("outcome database: schema %d copied to %s before migrating", version, target.name)
    return target


class OutcomeStore:
    def __init__(
        self,
        path: Path,
        *,
        max_stored: int = MAX_STORED,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._path = path
        self._max_stored = max_stored
        self._clock = clock
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._retry_at: float | None = None
        self._retry_s = 0.0
        self._last_attempt = -math.inf
        self.on_recover: Callable[[], None] | None = None
        """Called when the database opens after a failure."""

    def _db(self, *, background: bool = False) -> sqlite3.Connection:
        """The open connection (caller holds the lock); opens and migrates on first use, and
        backs off after a failure (a request, not ``background``, may try early)."""
        if self._conn is not None:
            return self._conn
        now = self._clock()
        if self._retry_at is not None and now < self._retry_at:
            early = not background and now - self._last_attempt >= EARLY_RETRY_S
            if not early:
                raise StoreError(
                    "outcome database unavailable; next attempt in "
                    f"{math.ceil(self._retry_at - now)} s"
                )
        failed_before = self._retry_at is not None
        self._last_attempt = now
        try:
            conn = self._open()
        except StoreError:
            self._retry_s = min(RETRY_MAX_S, max(RETRY_S, 2 * self._retry_s))
            self._retry_at = self._clock() + self._retry_s
            raise
        self._retry_at = None
        self._retry_s = 0.0
        self._conn = conn
        if failed_before and self.on_recover is not None:
            self.on_recover()
        return conn

    def _open(self) -> sqlite3.Connection:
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
                    backup_before_migration(conn, self._path, version)
                with conn:
                    conn.execute("BEGIN")
                    for statement in _SCHEMA:
                        conn.execute(statement)
                    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION:d}")
        except sqlite3.Error as exc:
            conn.close()
            raise StoreError(f"outcome database cannot be read ({type(exc).__name__})") from None
        except BaseException:
            conn.close()
            raise
        return conn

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

    def list_outcomes(self, *, background: bool = False) -> list[StoredOutcome]:
        """Newest first (by ``at``, then by id descending)."""
        with self._lock:
            rows = self._db(background=background).execute(
                "SELECT record, display FROM outcomes ORDER BY at DESC, id DESC"
            )
            items = [self._row(r, d) for r, d in rows.fetchall()]
        return [item for item in items if item is not None]

    def records(self, *, background: bool = False) -> list[OutcomeRecord]:
        return [item.record for item in self.list_outcomes(background=background)]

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

    def get_setting(self, key: str, *, background: bool = False) -> str | None:
        with self._lock:
            row = (
                self._db(background=background)
                .execute("SELECT value FROM settings WHERE key = ?", (key,))
                .fetchone()
            )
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
