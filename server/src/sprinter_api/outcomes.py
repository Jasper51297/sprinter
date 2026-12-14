"""The server's database (decisions D16, D19): SQLite at ``<data dir>/sprinter.db``, holding the
outcome logs and the accounts.

Tables of the outcome log, each scoped by ``account_id`` (every query names the account):

- ``outcomes``: the ``OutcomeRecord`` as JSON (``record``), the history list's names as JSON or
  NULL (``display``), and the record's ``id`` and ``at`` as columns for lookups and ordering.
  The key is (``account_id``, ``id``), so two accounts can use the same record id.
- ``settings``: per-account settings as JSON text by key (``calibration``: the learning loop's
  ``CalibrationSettings``, see ``calibration.py``).
- ``fits``: the latest fit of each account's learning loop (``put_fit``): the snapshot id it was
  fitted on, when, its summary as JSON (the ``CalibrationState`` and the counts the status
  shows), its calibration view as JSON, and the account's ``log_version`` it read. The engine
  host plans with it at once after a restart or a new timetable, and serves the view from it.
  Rows go with their account (a foreign key).

``accounts.log_version`` grows with every write to the account's outcomes or settings, so a
stored fit whose ``log_version`` and snapshot id are the current ones was fitted on exactly what
is stored now.

``account_id`` is ``UNCLAIMED`` (the empty string) for rows written before accounts existed;
the claim of the first admin account gives them to that account (``accounts/store.py``). The
account tables (``accounts``, ``passkeys``, ``sessions``, ``recovery_codes``, ``links``,
``audit``, ``profiles``, ``favourites``, ``server_settings``) are described in
``accounts/store.py``, which reaches the connection through ``run`` and ``transaction``.

``PRAGMA user_version`` holds the schema version (``SCHEMA_VERSION``, 4). Every schema
statement is ``CREATE … IF NOT EXISTS``, so an older database gets the missing tables on first
use, and missing columns are added (``_ADDED_COLUMNS``); an ``outcomes`` or ``settings`` table
without ``account_id`` (schema 1 and 2) is rebuilt with it, its rows unclaimed. Schema 4 adds
the ``favourites`` table and ``accounts.onboarded``. A database with a newer version than this
code knows is refused rather than changed. Foreign keys are on: deleting an account deletes its
passkeys, sessions, recovery codes, links, profiles and favourites with it.

**Backup before a migration** (``backup_before_migration``, for any older schema version). The
database is copied next to it as ``sprinter.schema<old version>.db`` (mode 0600): to a temporary
file in the same directory first, which is flushed to disk, checked (``PRAGMA integrity_check``,
the old schema version, and every table's row count and content checksum equal to the
original's) and only then renamed into place. An existing backup that passes the same checks is
kept; one that does not (empty, cut short, or of another state of the log) counts as missing and
is written again. When no valid copy can be written, the database is not changed
(``StoreError``). The backup holds the database as it was before the migration: outcomes (and,
from schema 3 on, accounts) deleted since are still in it.

**Back-off.** When the database cannot be opened, migrated or backed up, the store answers
``StoreError`` at once for the next ``RETRY_S`` seconds (doubling up to ``RETRY_MAX_S``) instead
of trying again on every request. A request (every call except the background fit's reads,
``background=True``) may try once early, at most every ``EARLY_RETRY_S`` seconds, so the log
comes back soon after the volume does. When the database opens after a failure, the store calls
``on_recover`` (the engine host then fits again the accounts whose fit could not read it).

- The file is created with mode 0600 (SQLite gives its journal file the same mode), and
  ``secure_delete`` overwrites deleted records.
- Every statement is parameterised.
- One connection serves the process, behind a lock; it opens on first use and, once
  ``close`` ran (at shutdown), never opens again.
- At most ``MAX_STORED`` records are kept per account, the contract's ``MAX_RECORDS`` (20,000):
  the most one export or import file holds. Adding beyond that is refused (``LogFull``).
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
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from pydantic import ValidationError

from sprinter_contracts.outcome import (
    MAX_RECORDS,
    ImportResult,
    OutcomeDisplay,
    OutcomeRecord,
    StoredOutcome,
)

SCHEMA_VERSION = 4
MAX_STORED = MAX_RECORDS
UNCLAIMED = ""
"""``account_id`` of rows from before accounts existed, until the first admin claims them."""
RETRY_S = 60.0
RETRY_MAX_S = 1800.0
"""After a failure to open, migrate or back up the database: the first wait, and the longest."""
EARLY_RETRY_S = 10.0
"""During the wait, a request may try again at most this often."""
IMPORT_CHUNK = 500
"""Records written per transaction by an import."""

log = logging.getLogger("sprinter.outcomes")
T = TypeVar("T")

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS outcomes ("
    " account_id TEXT NOT NULL,"
    " id TEXT NOT NULL,"
    " at INTEGER NOT NULL,"
    " record TEXT NOT NULL,"
    " display TEXT,"
    " PRIMARY KEY (account_id, id)"
    ")",
    "CREATE INDEX IF NOT EXISTS outcomes_by_account_at ON outcomes (account_id, at)",
    "CREATE TABLE IF NOT EXISTS settings ("
    " account_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,"
    " PRIMARY KEY (account_id, key))",
    "CREATE TABLE IF NOT EXISTS server_settings ("
    " key TEXT PRIMARY KEY NOT NULL, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS accounts ("
    " id TEXT PRIMARY KEY NOT NULL,"
    " username TEXT NOT NULL UNIQUE,"
    " user_handle BLOB NOT NULL UNIQUE,"
    " role TEXT NOT NULL CHECK (role IN ('user', 'admin')),"
    " created INTEGER NOT NULL,"
    " last_seen_day INTEGER NOT NULL,"
    " disabled INTEGER NOT NULL DEFAULT 0 CHECK (disabled IN (0, 1)),"
    " privacy_accepted INTEGER NOT NULL,"
    " active_profile TEXT NOT NULL,"
    " outcome_count INTEGER NOT NULL DEFAULT 0,"
    " log_version INTEGER NOT NULL DEFAULT 0,"
    " onboarded INTEGER NOT NULL DEFAULT 0 CHECK (onboarded IN (0, 1))"
    ")",
    "CREATE TABLE IF NOT EXISTS passkeys ("
    " id TEXT PRIMARY KEY NOT NULL,"
    " credential_id BLOB NOT NULL UNIQUE,"
    " account_id TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,"
    " public_key BLOB NOT NULL,"
    " sign_count INTEGER NOT NULL,"
    " label TEXT NOT NULL,"
    " backed_up INTEGER NOT NULL,"
    " created INTEGER NOT NULL,"
    " last_used INTEGER"
    ")",
    "CREATE INDEX IF NOT EXISTS passkeys_by_account ON passkeys (account_id)",
    "CREATE TABLE IF NOT EXISTS sessions ("
    " token_hash TEXT PRIMARY KEY NOT NULL,"
    " id TEXT NOT NULL UNIQUE,"
    " account_id TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,"
    " created INTEGER NOT NULL,"
    " last_used INTEGER NOT NULL,"
    " expires INTEGER NOT NULL,"
    " reauth_at INTEGER,"
    " recovery_only INTEGER NOT NULL CHECK (recovery_only IN (0, 1)),"
    " passkey_id TEXT REFERENCES passkeys (id) ON DELETE CASCADE"
    ")",
    "CREATE INDEX IF NOT EXISTS sessions_by_account ON sessions (account_id)",
    "CREATE TABLE IF NOT EXISTS recovery_codes ("
    " account_id TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,"
    " salt BLOB NOT NULL,"
    " code_hash BLOB NOT NULL,"
    " used_at INTEGER,"
    " PRIMARY KEY (account_id, code_hash)"
    ")",
    "CREATE TABLE IF NOT EXISTS links ("
    " token_hash TEXT PRIMARY KEY NOT NULL,"
    " id TEXT NOT NULL UNIQUE,"
    " kind TEXT NOT NULL CHECK (kind IN ('invite', 'recovery')),"
    " account_id TEXT REFERENCES accounts (id) ON DELETE CASCADE,"
    " created_by TEXT REFERENCES accounts (id) ON DELETE SET NULL,"
    " created INTEGER NOT NULL,"
    " expires INTEGER NOT NULL,"
    " used_at INTEGER"
    ")",
    "CREATE TABLE IF NOT EXISTS audit ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " at INTEGER NOT NULL,"
    " actor_id TEXT,"
    " action TEXT NOT NULL,"
    " target_id TEXT"
    ")",
    "CREATE TABLE IF NOT EXISTS profiles ("
    " account_id TEXT NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,"
    " profile_id TEXT NOT NULL,"
    " profile TEXT NOT NULL,"
    " PRIMARY KEY (account_id, profile_id)"
    ")",
    "CREATE TABLE IF NOT EXISTS favourites ("
    " account_id TEXT PRIMARY KEY NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,"
    " items TEXT NOT NULL"
    ")",
)


def _columns(conn: sqlite3.Connection, table: str) -> set[str] | None:
    """The column names of ``table``; None when there is no such table."""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    if exists is None:
        return None
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}


_ADDED_COLUMNS = (
    ("accounts", "outcome_count", "INTEGER NOT NULL DEFAULT 0"),
    ("accounts", "log_version", "INTEGER NOT NULL DEFAULT 0"),
    ("accounts", "onboarded", "INTEGER NOT NULL DEFAULT 0 CHECK (onboarded IN (0, 1))"),
    ("sessions", "passkey_id", "TEXT REFERENCES passkeys (id) ON DELETE CASCADE"),
    ("fits", "view", "TEXT"),
    ("fits", "log_version", "INTEGER"),
)
"""Columns a file of an older schema may lack (``_add_missing_columns`` adds them; schema 4
added ``accounts.onboarded``)."""


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    for table, column, definition in _ADDED_COLUMNS:
        cols = _columns(conn, table)
        if cols is not None and column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
            if column == "outcome_count":
                conn.execute(
                    "UPDATE accounts SET outcome_count = "
                    "(SELECT COUNT(*) FROM outcomes o WHERE o.account_id = accounts.id)"
                )


_ADDED = (
    "CREATE INDEX IF NOT EXISTS audit_by_target ON audit (target_id, id)",
    "CREATE TABLE IF NOT EXISTS fits ("
    " account_id TEXT PRIMARY KEY NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,"
    " snapshot_id TEXT NOT NULL,"
    " fitted_at INTEGER NOT NULL,"
    " summary TEXT NOT NULL,"
    " view TEXT,"
    " log_version INTEGER"
    ")",
)
"""Tables and indexes a schema 3 file may lack (created on every open, cheaply when present)."""


def _migrate(conn: sqlite3.Connection) -> None:
    """Bring the tables to ``SCHEMA_VERSION`` (the caller holds a transaction). An ``outcomes``
    or ``settings`` table without ``account_id`` is rebuilt with it; its rows are unclaimed."""
    rebuild = [
        table
        for table in ("outcomes", "settings")
        if (cols := _columns(conn, table)) is not None and "account_id" not in cols
    ]
    for table in rebuild:
        conn.execute(f"ALTER TABLE {table} RENAME TO {table}_before_accounts")
    conn.execute("DROP INDEX IF EXISTS outcomes_by_at")
    for statement in _SCHEMA:
        conn.execute(statement)
    if "outcomes" in rebuild:
        conn.execute(
            "INSERT INTO outcomes (account_id, id, at, record, display) "
            "SELECT ?, id, at, record, display FROM outcomes_before_accounts",
            (UNCLAIMED,),
        )
    if "settings" in rebuild:
        conn.execute(
            "INSERT INTO settings (account_id, key, value) "
            "SELECT ?, key, value FROM settings_before_accounts",
            (UNCLAIMED,),
        )
    for table in rebuild:
        conn.execute(f"DROP TABLE {table}_before_accounts")


@dataclass(frozen=True, slots=True)
class StoredFit:
    """A row of ``fits``."""

    snapshot_id: str
    fitted_at: int
    summary: str
    """The ``FitSummary`` as JSON (``engine_host.py``)."""
    view: str | None
    """The calibration view as JSON, without ``settings`` and ``updating``."""
    log_version: int | None
    """The account's ``log_version`` the fit read."""


class StoreError(RuntimeError):
    """The outcome database cannot be used (unreadable, or a newer schema)."""


class LogFull(RuntimeError):
    """Adding these records would exceed ``MAX_STORED``."""


class StorageFull(RuntimeError):
    """The database has reached ``max_bytes``: outcome writes are refused."""


class AccountGone(RuntimeError):
    """The account was deleted (or never existed); nothing was written for it."""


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
        max_bytes: int | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._path = path
        self._max_stored = max_stored
        self._max_bytes = max_bytes
        self._clock = clock
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._retry_at: float | None = None
        self._retry_s = 0.0
        self._last_attempt = -math.inf
        self._closed = False
        self._reserved: dict[str, int] = {}
        """Per account: room an import holds for the records it has yet to add."""
        self.on_recover: Callable[[], None] | None = None
        """Called when the database opens after a failure."""

    def _db(self, *, background: bool = False) -> sqlite3.Connection:
        """The open connection (caller holds the lock); opens and migrates on first use, and
        backs off after a failure (a request, not ``background``, may try early)."""
        if self._conn is not None:
            return self._conn
        if self._closed:
            raise StoreError("outcome database closed")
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
            if version == 0:  # a new file: freed pages go back to the file system
                conn.execute("PRAGMA auto_vacuum = INCREMENTAL")
            if version < SCHEMA_VERSION:
                if version >= 1:
                    backup_before_migration(conn, self._path, version)
                with conn:
                    conn.execute("BEGIN")
                    _migrate(conn)
                    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION:d}")
            with conn:
                conn.execute("BEGIN")
                _add_missing_columns(conn)
                for statement in _ADDED:
                    conn.execute(statement)
            if int(conn.execute("PRAGMA auto_vacuum").fetchone()[0]) != 2:
                # An older file: switch to incremental vacuum once (VACUUM rewrites the file).
                conn.execute("PRAGMA auto_vacuum = INCREMENTAL")
                conn.execute("VACUUM")
            conn.execute("PRAGMA foreign_keys = ON")
        except sqlite3.Error as exc:
            conn.close()
            raise StoreError(f"outcome database cannot be read ({type(exc).__name__})") from None
        except BaseException:
            conn.close()
            raise
        return conn

    def close(self) -> None:
        """Close the connection for good: the store does not open the file again."""
        with self._lock:
            self._closed = True
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def run(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        """``fn`` with the open connection, holding the store's lock (one statement, or several
        that need no transaction)."""
        with self._lock:
            return fn(self._db())

    def transaction(self, fn: Callable[[sqlite3.Connection], T]) -> T:
        """``fn`` inside ``BEGIN IMMEDIATE`` … ``COMMIT`` (rolled back when it raises)."""
        with self._lock:
            db = self._db()
            with db:
                db.execute("BEGIN IMMEDIATE")
                return fn(db)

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

    def list_outcomes(
        self,
        account_id: str,
        *,
        offset: int = 0,
        limit: int | None = None,
        background: bool = False,
    ) -> list[StoredOutcome]:
        """The account's outcomes, newest first (by ``at``, then by id descending): ``limit``
        of them from ``offset`` (all without a limit). The rows are read holding the store's
        lock and checked against the contract after it is released."""
        with self._lock:
            rows = (
                self._db(background=background)
                .execute(
                    "SELECT record, display FROM outcomes WHERE account_id = ? "
                    "ORDER BY at DESC, id DESC LIMIT ? OFFSET ?",
                    (account_id, -1 if limit is None else limit, offset),
                )
                .fetchall()
            )
        items = [self._row(r, d) for r, d in rows]
        return [item for item in items if item is not None]

    def records(self, account_id: str, *, background: bool = False) -> list[OutcomeRecord]:
        return [item.record for item in self.list_outcomes(account_id, background=background)]

    def record_pages(
        self,
        account_id: str,
        *,
        page: int = 1000,
        newest_first: bool = False,
        background: bool = False,
    ) -> Iterator[list[tuple[str, str | None]]]:
        """The account's records and display names as stored JSON text, oldest (or newest)
        first, ``page`` rows at a time. The store's lock is held for each page only, so other
        requests run between pages; a page reflects the log at the moment it is read."""
        order, after_op = ("DESC", "<") if newest_first else ("ASC", ">")
        after: tuple[int, str] | None = None
        while True:
            with self._lock:
                db = self._db(background=background)
                if after is None:
                    rows = db.execute(
                        "SELECT at, id, record, display FROM outcomes "  # noqa: S608
                        f"WHERE account_id = ? ORDER BY at {order}, id {order} LIMIT ?",
                        (account_id, page),
                    ).fetchall()
                else:
                    rows = db.execute(
                        "SELECT at, id, record, display FROM outcomes "  # noqa: S608
                        f"WHERE account_id = ? AND (at, id) {after_op} (?, ?) "
                        f"ORDER BY at {order}, id {order} LIMIT ?",
                        (account_id, after[0], after[1], page),
                    ).fetchall()
            if not rows:
                return
            yield [(str(r[2]), None if r[3] is None else str(r[3])) for r in rows]
            if len(rows) < page:
                return
            after = (int(rows[-1][0]), str(rows[-1][1]))

    def count(self, account_id: str) -> int:
        with self._lock:
            return self._count(self._db(), account_id)

    # -- writes -------------------------------------------------------------------------------
    # Every write for an account checks, in its transaction, that the account still exists
    # (``AccountGone`` otherwise), so a write that lands after a deletion leaves nothing behind,
    # and keeps ``accounts.outcome_count`` in step.

    @staticmethod
    def _require_account(db: sqlite3.Connection, account_id: str) -> None:
        if db.execute("SELECT 1 FROM accounts WHERE id = ?", (account_id,)).fetchone() is None:
            raise AccountGone

    def _require_room(self, db: sqlite3.Connection) -> None:
        if self._max_bytes is None:
            return
        page_size = int(db.execute("PRAGMA page_size").fetchone()[0])
        pages = int(db.execute("PRAGMA page_count").fetchone()[0])
        free = int(db.execute("PRAGMA freelist_count").fetchone()[0])
        if (pages - free) * page_size >= self._max_bytes:
            raise StorageFull

    @staticmethod
    def _counted(db: sqlite3.Connection, account_id: str, delta: int) -> None:
        """Keep ``outcome_count`` in step, and count a change of the log (``log_version``)."""
        db.execute(
            "UPDATE accounts SET outcome_count = MAX(0, outcome_count + ?), "
            "log_version = log_version + 1 WHERE id = ?",
            (delta, account_id),
        )

    def put(self, account_id: str, item: StoredOutcome) -> None:
        """Store ``item`` under its record's id in the account's log, replacing a stored one
        with the same id."""
        record = item.record
        display = None if item.display is None else item.display.model_dump_json(by_alias=True)
        text = record.model_dump_json()
        with self._lock:
            db = self._db()
            with db:
                db.execute("BEGIN IMMEDIATE")
                self._require_account(db, account_id)
                exists = db.execute(
                    "SELECT 1 FROM outcomes WHERE account_id = ? AND id = ?",
                    (account_id, record.id),
                ).fetchone()
                if exists is None:
                    if self._count(db, account_id) + self._reserved.get(account_id, 0) >= (
                        self._max_stored
                    ):
                        raise LogFull
                    self._require_room(db)
                db.execute(
                    "INSERT INTO outcomes (account_id, id, at, record, display) "
                    "VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT (account_id, id) DO UPDATE SET at = excluded.at, "
                    "record = excluded.record, display = excluded.display",
                    (account_id, record.id, record.at, text, display),
                )
                self._counted(db, account_id, 1 if exists is None else 0)

    def set_spare(
        self, account_id: str, outcome_id: str, spare_s: int | None
    ) -> StoredOutcome | None:
        """Set the record's ``spare_s``; None when the account has no record with this id."""
        with self._lock:
            db = self._db()
            row = db.execute(
                "SELECT record, display FROM outcomes WHERE account_id = ? AND id = ?",
                (account_id, outcome_id),
            ).fetchone()
            if row is None:
                return None
            item = self._row(row[0], row[1])
            if item is None:
                return None
            record = item.record.model_copy(update={"spare_s": spare_s})
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "UPDATE outcomes SET record = ? WHERE account_id = ? AND id = ?",
                    (record.model_dump_json(), account_id, outcome_id),
                )
                self._counted(db, account_id, 0)
        return StoredOutcome(record=record, display=item.display)

    def delete(self, account_id: str, outcome_id: str) -> bool:
        with self._lock:
            db = self._db()
            with db:
                db.execute("BEGIN IMMEDIATE")
                gone = (
                    db.execute(
                        "DELETE FROM outcomes WHERE account_id = ? AND id = ?",
                        (account_id, outcome_id),
                    ).rowcount
                    > 0
                )
                self._counted(db, account_id, -1 if gone else 0)
                return gone

    def import_records(self, account_id: str, records: Sequence[OutcomeRecord]) -> ImportResult:
        """Add the records whose id is new to the account's log (without display names);
        stored ids stay as they are, so importing the same file again adds nothing."""
        chunks = (records[i : i + IMPORT_CHUNK] for i in range(0, len(records), IMPORT_CHUNK))
        return self.import_chunks(account_id, [r.id for r in records], chunks)

    def import_chunks(
        self, account_id: str, ids: Sequence[str], chunks: Iterable[Sequence[OutcomeRecord]]
    ) -> ImportResult:
        """``import_records`` for records given as their ids (all of them, in file order) and
        then in chunks, so the caller can parse them chunk by chunk. Before anything is added,
        the new records are counted against the account's remaining room: when they would pass
        its cap, nothing is added (``LogFull``); otherwise that room is held for the import, so
        other writes meanwhile cannot take it. Each chunk is one transaction, and the store's
        lock is released between chunks."""
        unique = list(dict.fromkeys(ids))
        stored = 0
        with self._lock:
            db = self._db()
            self._require_account(db, account_id)
            for i in range(0, len(unique), IMPORT_CHUNK):
                part = unique[i : i + IMPORT_CHUNK]
                marks = ",".join("?" * len(part))
                stored += int(
                    db.execute(
                        "SELECT COUNT(*) FROM outcomes WHERE account_id = ? "  # noqa: S608
                        f"AND id IN ({marks})",
                        (account_id, *part),
                    ).fetchone()[0]
                )
            new = len(unique) - stored
            held = self._reserved.get(account_id, 0)
            if self._count(db, account_id) + held + new > self._max_stored:
                raise LogFull
            self._reserved[account_id] = held + new
        added = 0
        seen: set[str] = set()
        try:
            for chunk in chunks:
                rows = []
                for record in chunk:
                    if record.id not in seen:
                        seen.add(record.id)
                        rows.append((account_id, record.id, record.at, record.model_dump_json()))
                if not rows:
                    continue
                with self._lock:
                    db = self._db()
                    with db:
                        db.execute("BEGIN IMMEDIATE")
                        self._require_account(db, account_id)
                        self._require_room(db)
                        before = db.total_changes
                        db.executemany(
                            "INSERT INTO outcomes (account_id, id, at, record, display) "
                            "VALUES (?, ?, ?, ?, NULL) ON CONFLICT (account_id, id) DO NOTHING",
                            rows,
                        )
                        inserted = db.total_changes - before
                        if self._count(db, account_id) > self._max_stored:
                            raise LogFull
                        self._counted(db, account_id, inserted)
                    added += inserted
                    left = self._reserved.get(account_id, 0) - min(inserted, new)
                    new -= min(inserted, new)
                    self._reserved[account_id] = max(0, left)
        finally:
            with self._lock:
                left = self._reserved.get(account_id, 0) - new
                if left > 0:
                    self._reserved[account_id] = left
                else:
                    self._reserved.pop(account_id, None)
        return ImportResult(added=added, skipped=len(ids) - added)

    # -- fits ----------------------------------------------------------------------------------

    def log_version(self, account_id: str) -> int | None:
        """The account's ``log_version`` (None when the account does not exist). For the
        background fit."""
        with self._lock:
            row = (
                self._db(background=True)
                .execute("SELECT log_version FROM accounts WHERE id = ?", (account_id,))
                .fetchone()
            )
        return None if row is None else int(row[0])

    def put_fit(self, account_id: str, fit: StoredFit) -> None:
        """Store the account's latest fit (replacing the one before); nothing when the account
        no longer exists. For the background fit."""
        with self._lock:
            self._db(background=True).execute(
                "INSERT INTO fits (account_id, snapshot_id, fitted_at, summary, view, log_version) "
                "SELECT ?, ?, ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM accounts WHERE id = ?) "
                "ON CONFLICT (account_id) DO UPDATE SET snapshot_id = excluded.snapshot_id, "
                "fitted_at = excluded.fitted_at, summary = excluded.summary, "
                "view = excluded.view, log_version = excluded.log_version",
                (
                    account_id, fit.snapshot_id, fit.fitted_at, fit.summary, fit.view,
                    fit.log_version, account_id,
                ),
            )  # fmt: skip

    def stored_fit(self, account_id: str) -> tuple[StoredFit, int] | None:
        """The account's latest stored fit, and the account's ``log_version`` now."""
        with self._lock:
            row = (
                self._db()
                .execute(
                    "SELECT f.snapshot_id, f.fitted_at, f.summary, f.view, f.log_version, "
                    "a.log_version FROM fits f JOIN accounts a ON a.id = f.account_id "
                    "WHERE f.account_id = ?",
                    (account_id,),
                )
                .fetchone()
            )
        if row is None:
            return None
        fit = StoredFit(
            snapshot_id=str(row[0]),
            fitted_at=int(row[1]),
            summary=str(row[2]),
            view=None if row[3] is None else str(row[3]),
            log_version=None if row[4] is None else int(row[4]),
        )
        return fit, int(row[5])

    # -- settings ------------------------------------------------------------------------------

    def get_setting(self, account_id: str, key: str, *, background: bool = False) -> str | None:
        with self._lock:
            row = (
                self._db(background=background)
                .execute(
                    "SELECT value FROM settings WHERE account_id = ? AND key = ?",
                    (account_id, key),
                )
                .fetchone()
            )
        return None if row is None else str(row[0])

    def put_setting(self, account_id: str, key: str, value: str) -> None:
        with self._lock:
            db = self._db()
            with db:
                db.execute("BEGIN IMMEDIATE")
                self._require_account(db, account_id)
                db.execute(
                    "INSERT INTO settings (account_id, key, value) VALUES (?, ?, ?) "
                    "ON CONFLICT (account_id, key) DO UPDATE SET value = excluded.value",
                    (account_id, key, value),
                )
                self._counted(db, account_id, 0)

    def get_server_setting(self, key: str) -> str | None:
        with self._lock:
            row = (
                self._db()
                .execute("SELECT value FROM server_settings WHERE key = ?", (key,))
                .fetchone()
            )
        return None if row is None else str(row[0])

    def put_server_setting(self, key: str, value: str) -> None:
        with self._lock:
            self._db().execute(
                "INSERT INTO server_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    @staticmethod
    def _count(db: sqlite3.Connection, account_id: str) -> int:
        return int(
            db.execute(
                "SELECT COUNT(*) FROM outcomes WHERE account_id = ?", (account_id,)
            ).fetchone()[0]
        )
