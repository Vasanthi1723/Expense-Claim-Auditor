"""Loads starter data and saves claims in SQLite.

The database is one file, data/claims.db, with three tables:
  claims             the latest version of each claim, with its audit results
  original_receipts  each receipt as it was first saved, before any correction
  settings           the policy, after someone edits it in the app

Claims are stored as JSON text made from the Claim model, so every field is
saved without needing a separate database column for each one.
API keys are never stored here.
"""

import json
import logging
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from pydantic import ValidationError

from core.models import Claim, Policy, Receipt

DATA_FOLDER = Path(__file__).parent.parent / "data"
DATABASE_FILE = DATA_FOLDER / "claims.db"

CREATE_TABLES = """
CREATE TABLE IF NOT EXISTS claims (
    id TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS original_receipts (
    claim_id TEXT NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    receipt_id TEXT NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (claim_id, receipt_id)
);
CREATE TABLE IF NOT EXISTS settings (
    name TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
"""


class StorageError(Exception):
    """A problem with a message that is safe and helpful to show the user."""


# ---------- Starter data ----------

def load_default_policy() -> Policy:
    text = (DATA_FOLDER / "default_policy.json").read_text(encoding="utf-8")
    return Policy.model_validate_json(text)


def load_fake_receipts() -> list[Receipt]:
    """Fake receipts to use until Gemini extraction is ready."""
    text = (DATA_FOLDER / "fake_receipts.json").read_text(encoding="utf-8")
    return [Receipt.model_validate(case["receipt"]) for case in json.loads(text)]


# ---------- Helpers ----------

@contextmanager
def _open_database():
    """Open the database, then save the changes, or undo them all if one fails."""
    connection = None
    try:
        connection = sqlite3.connect(DATABASE_FILE, timeout=10)
        connection.execute("PRAGMA foreign_keys = ON")  # Needed for ON DELETE CASCADE
        connection.executescript(CREATE_TABLES)
        with connection:
            yield connection
    except sqlite3.Error as error:
        raise StorageError(f"The claims database could not be used: {error}") from error
    finally:
        if connection:
            connection.close()


def check_claim(claim: Claim) -> Claim:
    """Check every value again, because edits in the app could have broken one."""
    try:
        checked = Claim.model_validate(claim.model_dump(warnings=False))
    except ValidationError as error:
        places = ", ".join(".".join(map(str, e["loc"])) for e in error.errors())
        raise StorageError(f"The claim was not saved. Please check: {places}") from error

    if not checked.id.strip():
        raise StorageError("The claim was not saved. It has no ID.")
    if not checked.employee_name.strip():
        raise StorageError("The claim was not saved. Please enter the employee's name.")
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", checked.month):
        raise StorageError("The claim was not saved. The month must look like 2026-12.")
    receipt_ids = [receipt.id for receipt in checked.receipts]
    if len(receipt_ids) != len(set(receipt_ids)):
        raise StorageError("The claim was not saved. Two of its receipts have the same ID.")
    return checked


def keep_original_receipts(connection, claim: Claim) -> None:
    """Store receipts we have not seen before. Existing originals never change."""
    connection.executemany(
        "INSERT OR IGNORE INTO original_receipts (claim_id, receipt_id, data) VALUES (?, ?, ?)",
        [(claim.id, receipt.id, receipt.model_dump_json()) for receipt in claim.receipts],
    )


# ---------- Claims ----------

def save_claim(claim: Claim) -> None:
    """Save a claim. If its ID is already saved, replace it instead of adding a copy."""
    claim = check_claim(claim)
    with _open_database() as connection:
        connection.execute(
            "INSERT INTO claims (id, data) VALUES (?, ?) "
            "ON CONFLICT (id) DO UPDATE SET data = excluded.data",
            (claim.id, claim.model_dump_json()),
        )
        keep_original_receipts(connection, claim)


def load_claims() -> list[Claim]:
    """Return every readable claim, oldest first. Returns [] if there are none.

    A damaged claim does not stop the others from loading. Use
    find_damaged_claims() to warn the user about it.
    """
    with _open_database() as connection:
        rows = connection.execute("SELECT id, data FROM claims ORDER BY rowid").fetchall()
    claims = []
    for claim_id, data in rows:
        try:
            claims.append(Claim.model_validate_json(data))
        except ValidationError:
            logging.warning("Claim %s is damaged and was not loaded", claim_id)
    return claims


def find_damaged_claims() -> list[str]:
    """Return the IDs of saved claims that can no longer be read."""
    with _open_database() as connection:
        saved_ids = [row[0] for row in connection.execute("SELECT id FROM claims ORDER BY rowid")]
    readable_ids = {claim.id for claim in load_claims()}
    return [claim_id for claim_id in saved_ids if claim_id not in readable_ids]


def get_claim_by_id(claim_id: str) -> Claim | None:
    """Return one claim, or None if it does not exist."""
    with _open_database() as connection:
        row = connection.execute("SELECT data FROM claims WHERE id = ?", (claim_id,)).fetchone()
    if row is None:
        return None
    try:
        return Claim.model_validate_json(row[0])
    except ValidationError as error:
        raise StorageError(f"Claim {claim_id} is damaged and cannot be opened.") from error


def update_claim(claim_id: str, updated_claim: Claim) -> None:
    """Replace a saved claim. It never creates a new one."""
    updated_claim = check_claim(updated_claim)
    if updated_claim.id != claim_id:
        raise StorageError("The claim was not updated. Its ID cannot be changed.")
    with _open_database() as connection:
        cursor = connection.execute(
            "UPDATE claims SET data = ? WHERE id = ?", (updated_claim.model_dump_json(), claim_id))
        if cursor.rowcount == 0:
            raise StorageError(f"Claim {claim_id} was not found, so it was not updated.")
        keep_original_receipts(connection, updated_claim)


def delete_claim(claim_id: str) -> bool:
    """Delete a claim and its original receipts. Returns False if it did not exist."""
    with _open_database() as connection:
        return connection.execute("DELETE FROM claims WHERE id = ?", (claim_id,)).rowcount > 0


def load_original_receipts(claim_id: str) -> list[Receipt]:
    """Return a claim's receipts as first saved, to compare with the corrected ones."""
    with _open_database() as connection:
        rows = connection.execute(
            "SELECT data FROM original_receipts WHERE claim_id = ? ORDER BY rowid", (claim_id,)
        ).fetchall()
    try:
        return [Receipt.model_validate_json(row[0]) for row in rows]
    except ValidationError as error:
        raise StorageError(f"The original receipts of claim {claim_id} are damaged.") from error


# ---------- Policy ----------

def write_policy(connection, policy: Policy) -> None:
    try:
        policy = Policy.model_validate(policy.model_dump(warnings=False))
    except ValidationError as error:
        places = ", ".join(".".join(map(str, e["loc"])) for e in error.errors())
        raise StorageError(f"The policy was not saved. Please check: {places}") from error
    connection.execute(
        "INSERT INTO settings (name, data) VALUES ('policy', ?) "
        "ON CONFLICT (name) DO UPDATE SET data = excluded.data",
        (policy.model_dump_json(),),
    )


def save_policy(policy: Policy) -> None:
    with _open_database() as connection:
        write_policy(connection, policy)


def read_policy(connection) -> Policy:
    """Return the saved policy, or the default if none is saved."""
    row = connection.execute("SELECT data FROM settings WHERE name = 'policy'").fetchone()
    if row is None:
        return load_default_policy()
    try:
        return Policy.model_validate_json(row[0])
    except ValidationError as error:
        # Do not quietly use the default, because its limits could be different
        raise StorageError("The saved policy is damaged. Please save it again.") from error


def load_policy() -> Policy:
    with _open_database() as connection:
        return read_policy(connection)
