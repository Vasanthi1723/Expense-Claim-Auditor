"""Upgrades a claims database so that it can hold user accounts.

Only manage_users.py uses this. The caller must always say which database to
upgrade, so one is never upgraded by accident.

Version 0 is the original database. Version 1 adds:
  users          accounts, with a role of employee or accountant
  claim_events   who did what to a claim, and their comment
  receipt_files  the uploaded photo or PDF
  ai_reads       how many receipts each person asked the AI to read each day
  claims         two new columns: owner_id and version

Existing claims are not changed. They have no owner until one is chosen.
"""

import hashlib
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from core.database import CREATE_TABLES, StorageError

LATEST_VERSION = 1

# The columns that existed before the upgrade. Their contents must never change.
ORIGINAL_COLUMNS = {
    "claims": "rowid, id, data",
    "original_receipts": "rowid, claim_id, receipt_id, data",
    "settings": "rowid, name, data",
}

UPGRADE_STEPS = [
    """CREATE TABLE users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL COLLATE NOCASE UNIQUE,
        full_name TEXT NOT NULL,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('employee', 'accountant')),
        active INTEGER NOT NULL DEFAULT 0 CHECK (active IN (0, 1)),
        failed_logins INTEGER NOT NULL DEFAULT 0,
        locked_until TEXT,
        created_at TEXT NOT NULL
    )""",
    # No owner means that only accountants will be able to see the claim
    "ALTER TABLE claims ADD COLUMN owner_id INTEGER REFERENCES users(id)",
    # Goes up with each save, to notice when two people edit the same claim
    "ALTER TABLE claims ADD COLUMN version INTEGER NOT NULL DEFAULT 1",
    "CREATE INDEX claims_by_owner ON claims (owner_id)",
    """CREATE TABLE claim_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        claim_id TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
        user_id INTEGER REFERENCES users(id),
        action TEXT NOT NULL,
        comment TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    )""",
    "CREATE INDEX events_by_claim ON claim_events (claim_id)",
    """CREATE TABLE receipt_files (
        claim_id TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
        receipt_id TEXT NOT NULL,
        media_type TEXT NOT NULL,
        content BLOB NOT NULL,
        PRIMARY KEY (claim_id, receipt_id)
    )""",
    """CREATE TABLE ai_reads (
        user_id INTEGER NOT NULL REFERENCES users(id),
        day TEXT NOT NULL,
        reads INTEGER NOT NULL,
        PRIMARY KEY (user_id, day)
    )""",
]


@dataclass
class TableCheck:
    """The number of rows in a table, and a fingerprint of their contents."""

    rows: int
    fingerprint: str


@dataclass
class MigrationReport:
    upgraded: bool  # False when the database was already up to date
    backup: Path | None
    tables: dict[str, TableCheck]


# ---------- Checks ----------

def _connect(path: Path, read_only: bool = False) -> sqlite3.Connection:
    """Open a database that already exists. This never creates a new file."""
    mode = "ro" if read_only else "rw"
    connection = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode={mode}", uri=True,
                                 timeout=10, isolation_level=None)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _version(connection) -> int:
    return connection.execute("PRAGMA user_version").fetchone()[0]


def _check_health(connection) -> None:
    if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise StorageError("The database is damaged.")
    if connection.execute("PRAGMA foreign_key_check").fetchall():
        raise StorageError("The database has records that belong to a missing claim.")


def _check_tables(connection) -> dict[str, TableCheck]:
    checks = {}
    for table, columns in ORIGINAL_COLUMNS.items():
        rows = connection.execute(f"SELECT {columns} FROM {table} ORDER BY rowid").fetchall()
        checks[table] = TableCheck(len(rows), hashlib.sha256(repr(rows).encode()).hexdigest())
    return checks


def inspect_database(path: Path) -> dict[str, TableCheck]:
    """Check a database without changing it. Raises StorageError if it is damaged."""
    try:
        with closing(_connect(path, read_only=True)) as connection:
            _check_health(connection)
            return _check_tables(connection)
    except sqlite3.Error as error:
        raise StorageError(f"The database could not be checked: {error}") from error


# ---------- Backup, upgrade and restore ----------

def back_up(path: Path, label: str) -> Path:
    """Copy a database into a "backups" folder beside it, then check the copy."""
    path = Path(path)
    folder = path.parent / "backups"
    folder.mkdir(exist_ok=True)
    backup = folder / f"{path.stem}-{label}-{datetime.now():%Y%m%d-%H%M%S-%f}.db"
    with (closing(_connect(path, read_only=True)) as source,
          closing(sqlite3.connect(backup)) as copy):
        source.backup(copy)
    if inspect_database(backup) != inspect_database(path):
        raise StorageError("The backup does not match the database.")
    return backup


def migrate_database(path: Path) -> MigrationReport:
    """Back up a database, then upgrade it. If anything fails, nothing changes.

    It is safe to run this more than once.
    """
    try:
        with closing(_connect(path)) as connection:
            # Nobody else can save from here until the upgrade ends, so the
            # backup cannot miss a change.
            connection.execute("BEGIN IMMEDIATE")
            try:
                report = _upgrade(connection, path)
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
            return report
    except (sqlite3.Error, OSError) as error:
        raise StorageError(f"The database was not upgraded: {error}") from error


def _upgrade(connection, path: Path) -> MigrationReport:
    version = _version(connection)
    if version > LATEST_VERSION:
        raise StorageError("This database was made by a newer version of the app.")
    _check_health(connection)
    before = _check_tables(connection)
    if version == LATEST_VERSION:
        return MigrationReport(upgraded=False, backup=None, tables=before)

    backup = back_up(path, "before-v1")
    for step in UPGRADE_STEPS:
        connection.execute(step)
    connection.execute(f"PRAGMA user_version = {LATEST_VERSION}")

    _check_health(connection)
    if _check_tables(connection) != before:
        raise StorageError("The database was not upgraded, because existing data changed.")
    return MigrationReport(upgraded=True, backup=backup, tables=before)


def create_database(path: Path, copy_from: Path | None = None) -> MigrationReport:
    """Make a new database that is ready to use, empty or as a copy of an older one.

    The older database is only read. An existing file at `path` is never replaced.
    """
    path = Path(path)
    if path.exists():
        raise StorageError(f"{path} already exists, so it was not replaced.")
    expected = inspect_database(copy_from) if copy_from else None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as target:
            if copy_from:
                with closing(_connect(copy_from, read_only=True)) as source:
                    source.backup(target)
            else:
                target.executescript(CREATE_TABLES)
        report = migrate_database(path)
        if expected is not None and report.tables != expected:
            raise StorageError("The copy does not match the older database.")
        return report
    except (sqlite3.Error, OSError, StorageError) as error:
        path.unlink(missing_ok=True)  # Only this unfinished copy
        raise StorageError(f"The database was not created: {error}") from error


def restore_backup(backup: Path, path: Path) -> Path:
    """Put a backup back. Returns a copy of the database that was replaced.

    Anything saved after the backup was made is only in that returned copy.
    """
    expected = inspect_database(backup)
    try:
        replaced = back_up(path, "before-restore")
        with (closing(_connect(backup, read_only=True)) as source,
              closing(_connect(path)) as target):
            source.backup(target)
    except (sqlite3.Error, OSError) as error:
        raise StorageError(f"The backup was not restored: {error}") from error
    if inspect_database(path) != expected:
        raise StorageError(f"The restored database is not correct. Your data is in {replaced}")
    return replaced
