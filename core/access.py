"""Decides who may see or change each claim. The normal app does not use this yet.

Every function needs the database and the signed-in user. The user's role is
read again from the database each time, so an old or altered User is no help.

Employees  see and change only their own claims, until a decision is made
Accountants  see every claim, decide, and manage the policy, reports and accounts

A claim that belongs to someone else gives the same "not found" message as one
that does not exist, so nobody can find out which claims exist.
"""

import logging
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from core import database
from core.auth import Role, User, open_accounts, to_user
from core.database import StorageError
from core.extractor import MAX_FILE_MB
from core.models import Claim, ClaimStatus, Outcome, OwnedReceipt, Policy, Receipt
from core.reports import create_csv
from core.rules import check_claims, employees_needing_finance_head, update_results

# An employee can change a claim only while nobody has decided it
OPEN_STATUSES = (ClaimStatus.NEEDS_REVIEW, ClaimStatus.INFO_REQUESTED)
DECISIONS = (ClaimStatus.APPROVED, ClaimStatus.REJECTED, ClaimStatus.INFO_REQUESTED)
# Details that nobody can change when correcting a receipt
FIXED_FIELDS = ("id", "employee_name", "submitted_on", "file_name", "has_receipt")

# Each employee's uploads that may be sent to Gemini or Groq in one day. The free
# Gemini quota is shared by everyone, so one person must not use all of it.
DAILY_AI_READS = 10

DUPLICATE_REASON = "This looks like a bill that was already claimed"
SELECT_CLAIMS = ("SELECT claims.id, claims.data, claims.version, claims.owner_id, users.username "
                 "FROM claims LEFT JOIN users ON users.id = claims.owner_id")


class AccessError(Exception):
    """A problem with a message that is safe and helpful to show the user."""


class NotAllowed(AccessError):
    """This user may not do this, or the claim is not theirs."""


class ConflictError(AccessError):
    """Someone else changed the claim first."""


class IncompleteClaimError(AccessError):
    """Approving needs a second confirmation, because some lines are not complete."""

    def __init__(self, problems: list[str]):
        super().__init__("Some lines are incomplete or not checked. Please confirm the approval.")
        self.problems = problems


@dataclass(frozen=True)
class ClaimRecord:
    """A claim, with the details that are kept beside it in the database."""

    claim: Claim
    version: int  # Send this back when changing the claim
    owner_id: int | None
    username: str | None


@dataclass(frozen=True)
class ClaimEvent:
    action: str
    comment: str
    by: str
    created_at: datetime


# ---------- Checks ----------

def _require(connection, user: User, *roles: Role) -> User:
    """Return the user as saved now. Stops if the account is off or has the wrong role."""
    row = connection.execute("SELECT * FROM users WHERE id = ? AND active = 1",
                             (user.id,)).fetchone()
    if row is None or Role(row["role"]) not in roles:
        raise NotAllowed("You do not have permission to do this.")
    return to_user(row)


def _to_record(row) -> ClaimRecord:
    return ClaimRecord(Claim.model_validate_json(row["data"]), row["version"], row["owner_id"],
                       row["username"])


def _find_claim(connection, user: User, claim_id: str) -> ClaimRecord:
    """The one place that finds a claim. For employees, the search includes the owner."""
    if user.role == Role.ACCOUNTANT:
        row = connection.execute(f"{SELECT_CLAIMS} WHERE claims.id = ?", (claim_id,)).fetchone()
    else:
        row = connection.execute(f"{SELECT_CLAIMS} WHERE claims.id = ? AND claims.owner_id = ?",
                                 (claim_id, user.id)).fetchone()
    if row is None:
        raise NotAllowed("This claim was not found.")
    try:
        return _to_record(row)
    except ValidationError as error:
        raise StorageError(f"Claim {claim_id} is damaged and cannot be opened.") from error


def _find_claim_to_change(connection, user: User, claim_id: str, version: int) -> ClaimRecord:
    record = _find_claim(connection, user, claim_id)
    if user.role == Role.EMPLOYEE and record.claim.status not in OPEN_STATUSES:
        raise NotAllowed("This claim has been decided, so it can no longer be changed.")
    if record.version != version:
        raise ConflictError("This claim was changed while you had it open. Please reload it, "
                            "check the changes and try again.")
    return record


def _find_receipt(claim: Claim, receipt_id: str) -> Receipt:
    receipt = next((r for r in claim.receipts if r.id == receipt_id), None)
    if receipt is None:
        raise NotAllowed("This receipt was not found.")
    return receipt


def _for_viewer(record: ClaimRecord, user: User) -> ClaimRecord:
    """Hide whose bill was claimed first, because it may be another employee's."""
    if user.role == Role.ACCOUNTANT:
        return record
    results = [r.model_copy(update={"reason": DUPLICATE_REASON}) if r.policy_ref == "P10" else r
               for r in record.claim.results]
    return replace(record, claim=record.claim.model_copy(update={"results": results}))


def _find_incomplete(claim: Claim) -> list[str]:
    """List what a person should look at before approving a claim."""
    problems = [] if claim.receipts else ["The claim has no receipts"]
    for receipt in claim.receipts:
        name = receipt.vendor or "Receipt with no vendor name"
        results = [r for r in claim.results if r.receipt_id == receipt.id]
        if not results:
            problems.append(f"{name}: not checked against the policy yet")
        problems += [f"{name}: {r.reason}" for r in results
                     if r.outcome == Outcome.NEEDS_INFO or r.allowed_amount is None]
        if receipt.unreadable_fields:
            fields = ", ".join(field.replace("_", " ") for field in receipt.unreadable_fields)
            problems.append(f"{name}: nobody has confirmed these details: {fields}")
    return list(dict.fromkeys(problems))  # Several lines can share one problem


def _with_owner(record: ClaimRecord) -> list[Receipt]:
    """Mark each receipt with its account, so people with the same name stay separate."""
    if record.owner_id is None:
        return record.claim.receipts
    return [OwnedReceipt(**r.model_dump(), owner_id=record.owner_id) for r in record.claim.receipts]


# ---------- Saving. These run inside one transaction, so all of it is saved or none ----------

def _add_event(connection, claim_id: str, user: User | None, action: str, comment="") -> None:
    connection.execute(
        "INSERT INTO claim_events (claim_id, user_id, action, comment, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (claim_id, user.id if user else None, action, comment,
         datetime.now(timezone.utc).isoformat()))


def _update_claim(connection, claim: Claim) -> None:
    """Save a claim and raise its version, so anyone with an older copy is told."""
    claim = database.check_claim(claim)
    connection.execute("UPDATE claims SET data = ?, version = version + 1 WHERE id = ?",
                       (claim.model_dump_json(), claim.id))
    database.keep_original_receipts(connection, claim)


def _read_all_claims(connection) -> list[ClaimRecord]:
    records = []
    for row in connection.execute(f"{SELECT_CLAIMS} ORDER BY claims.rowid"):
        try:
            records.append(_to_record(row))
        except ValidationError:
            logging.warning("Claim %s is damaged and was not loaded", row["id"])
    return records


def _audit(connection) -> list[str]:
    """Check every employee's claims together, so shared bills are found.

    Returns the names of employees whose decided claims went back to review.
    Only show these names to accountants.
    """
    # The order in which receipts were first saved. The first person to submit
    # a bill keeps it, even when two people submit it on the same day.
    order = {(row["claim_id"], row["receipt_id"]): row["rowid"] for row in connection.execute(
        "SELECT rowid, claim_id, receipt_id FROM original_receipts")}
    records = _read_all_claims(connection)
    receipts = []
    for record in records:
        for receipt in _with_owner(record):
            receipts.append((order.get((record.claim.id, receipt.id), 0), receipt))
    receipts = [receipt for _, receipt in sorted(receipts, key=lambda pair: pair[0])]

    results = check_claims(receipts, database.read_policy(connection))
    changed, sent_back = update_results([record.claim for record in records], results)
    for claim in changed:
        _update_claim(connection, claim)
    for claim in sent_back:
        _add_event(connection, claim.id, None, "Sent back to review",
                   "The policy check gave a different result.")
    return [claim.employee_name for claim in sent_back]


# ---------- Both roles: reading ----------

def list_claims(path: Path, user: User) -> list[ClaimRecord]:
    """Accountants get every claim. Employees get only their own. Oldest first."""
    with open_accounts(path, only_reading=True) as connection:
        user = _require(connection, user, *Role)
        if user.role == Role.ACCOUNTANT:
            return _read_all_claims(connection)
        records = []
        for row in connection.execute(
                f"{SELECT_CLAIMS} WHERE claims.owner_id = ? ORDER BY claims.rowid", (user.id,)):
            try:
                records.append(_for_viewer(_to_record(row), user))
            except ValidationError:
                logging.warning("Claim %s is damaged and was not loaded", row["id"])
        return records


def get_claim(path: Path, user: User, claim_id: str) -> ClaimRecord:
    with open_accounts(path, only_reading=True) as connection:
        user = _require(connection, user, *Role)
        return _for_viewer(_find_claim(connection, user, claim_id), user)


def get_original_receipts(path: Path, user: User, claim_id: str) -> list[Receipt]:
    """Return the receipts as first saved, before any correction."""
    with open_accounts(path, only_reading=True) as connection:
        user = _require(connection, user, *Role)
        _find_claim(connection, user, claim_id)
        rows = connection.execute(
            "SELECT data FROM original_receipts WHERE claim_id = ? ORDER BY rowid", (claim_id,))
        try:
            return [Receipt.model_validate_json(row["data"]) for row in rows]
        except ValidationError as error:
            raise StorageError(f"The original receipts of claim {claim_id} are damaged.") from error


def get_receipt_file(path: Path, user: User, claim_id: str,
                     receipt_id: str) -> tuple[str, bytes] | None:
    """Return (media type, content), or None if no file was saved."""
    with open_accounts(path, only_reading=True) as connection:
        user = _require(connection, user, *Role)
        _find_receipt(_find_claim(connection, user, claim_id).claim, receipt_id)
        row = connection.execute("SELECT media_type, content FROM receipt_files "
                                 "WHERE claim_id = ? AND receipt_id = ?",
                                 (claim_id, receipt_id)).fetchone()
        return (row["media_type"], row["content"]) if row else None


def list_events(path: Path, user: User, claim_id: str) -> list[ClaimEvent]:
    """Return what happened to a claim. Employees see roles, not other people's names."""
    with open_accounts(path, only_reading=True) as connection:
        user = _require(connection, user, *Role)
        _find_claim(connection, user, claim_id)
        events = []
        for row in connection.execute(
                "SELECT claim_events.*, users.full_name, users.role FROM claim_events "
                "LEFT JOIN users ON users.id = claim_events.user_id "
                "WHERE claim_id = ? ORDER BY claim_events.id", (claim_id,)):
            if row["user_id"] is None:
                by = "Automatic check"
            elif row["user_id"] == user.id:
                by = "You"
            else:
                by = row["full_name"] if user.role == Role.ACCOUNTANT else row["role"].capitalize()
            events.append(ClaimEvent(row["action"], row["comment"], by,
                                     datetime.fromisoformat(row["created_at"])))
        return events


def get_policy(path: Path, user: User) -> Policy:
    with open_accounts(path, only_reading=True) as connection:
        _require(connection, user, *Role)
        return database.read_policy(connection)


# ---------- Employees: submitting ----------

def _find_media_type(content: bytes) -> str:
    """Look at the file itself, because its name can say anything."""
    if len(content) > MAX_FILE_MB * 1024 * 1024:
        raise AccessError(f"This file is larger than {MAX_FILE_MB} MB. Please use a smaller one.")
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if b"%PDF-" in content[:1024]:
        return "application/pdf"
    raise AccessError("Please use a JPG, PNG or PDF file.")


def _reads_today(connection, user: User) -> int:
    row = connection.execute("SELECT reads FROM ai_reads WHERE user_id = ? AND day = ?",
                             (user.id, date.today().isoformat())).fetchone()
    return row["reads"] if row else 0


def count_reads_left(path: Path, user: User) -> int:
    with open_accounts(path, only_reading=True) as connection:
        user = _require(connection, user, Role.EMPLOYEE)
        return max(DAILY_AI_READS - _reads_today(connection, user), 0)


def start_ai_read(path: Path, user: User, file: bytes) -> None:
    """Check the file and count it. Always call this before Gemini or Groq.

    It is counted first, so uploads sent together cannot pass the limit. A
    reading that fails still counts, because it may have used the AI quota.
    """
    _find_media_type(file)
    with open_accounts(path) as connection:
        user = _require(connection, user, Role.EMPLOYEE)
        if _reads_today(connection, user) >= DAILY_AI_READS:
            raise AccessError(f"You have used your {DAILY_AI_READS} receipt readings for today. "
                              "Please try again tomorrow.")
        connection.execute(
            "INSERT INTO ai_reads (user_id, day, reads) VALUES (?, ?, 1) "
            "ON CONFLICT (user_id, day) DO UPDATE SET reads = reads + 1",
            (user.id, date.today().isoformat()))


def submit_receipt(path: Path, user: User, receipt: Receipt,
                   file: bytes | None = None) -> ClaimRecord:
    """Save a new receipt in the employee's own claim for the month.

    If that claim has already been decided, a new claim is started. The name
    always comes from the account, never from the receipt.
    """
    if receipt.has_receipt and not file:
        raise AccessError("Please attach the receipt.")
    media_type = _find_media_type(file) if receipt.has_receipt else None
    with open_accounts(path) as connection:
        user = _require(connection, user, Role.EMPLOYEE)
        if connection.execute("SELECT 1 FROM original_receipts WHERE receipt_id = ?",
                              (receipt.id,)).fetchone():
            raise AccessError("This receipt has already been saved.")
        receipt = receipt.model_copy(update={"employee_name": user.full_name})
        month = receipt.submitted_on.strftime("%Y-%m")
        claim = next((record.claim for record in _read_all_claims(connection)
                      if record.owner_id == user.id and record.claim.month == month
                      and record.claim.status in OPEN_STATUSES), None)
        if claim is None:
            claim = Claim(id=uuid4().hex, employee_name=user.full_name, month=month)
            connection.execute("INSERT INTO claims (id, data, owner_id, version) "
                               "VALUES (?, ?, ?, 0)", (claim.id, claim.model_dump_json(), user.id))
        claim.receipts.append(receipt)
        _update_claim(connection, claim)
        if media_type:
            connection.execute("INSERT INTO receipt_files VALUES (?, ?, ?, ?)",
                               (claim.id, receipt.id, media_type, file))
        _add_event(connection, claim.id, user, "Submitted a receipt")
        _audit(connection)
        return _for_viewer(_find_claim(connection, user, claim.id), user)


def resubmit_claim(path: Path, user: User, claim_id: str, version: int,
                   comment: str = "") -> ClaimRecord:
    """Send a claim back to the accountant after giving the requested information."""
    with open_accounts(path) as connection:
        user = _require(connection, user, Role.EMPLOYEE)
        claim = _find_claim_to_change(connection, user, claim_id, version).claim
        if claim.status != ClaimStatus.INFO_REQUESTED:
            raise AccessError("The accountant has not asked for information on this claim.")
        claim.status = ClaimStatus.NEEDS_REVIEW
        _update_claim(connection, claim)
        _add_event(connection, claim_id, user, "Resubmitted", comment.strip())
        return _for_viewer(_find_claim(connection, user, claim_id), user)


# ---------- Both roles: correcting ----------

def correct_receipt(path: Path, user: User, claim_id: str, version: int,
                    receipt: Receipt) -> ClaimRecord:
    """Save corrected details, then check every claim again."""
    with open_accounts(path) as connection:
        user = _require(connection, user, *Role)
        claim = _find_claim_to_change(connection, user, claim_id, version).claim
        saved = _find_receipt(claim, receipt.id)
        corrected = receipt.model_copy(
            update={name: getattr(saved, name) for name in FIXED_FIELDS})
        claim.receipts = [corrected if r.id == saved.id else r for r in claim.receipts]
        _update_claim(connection, claim)
        _add_event(connection, claim_id, user, "Corrected details")
        _audit(connection)
        return _for_viewer(_find_claim(connection, user, claim_id), user)


def remove_receipt(path: Path, user: User, claim_id: str, version: int,
                   receipt_id: str) -> ClaimRecord | None:
    """Remove a receipt and its file. Returns None if the claim is now gone too."""
    with open_accounts(path) as connection:
        user = _require(connection, user, *Role)
        claim = _find_claim_to_change(connection, user, claim_id, version).claim
        _find_receipt(claim, receipt_id)
        claim.receipts = [r for r in claim.receipts if r.id != receipt_id]
        if not claim.receipts:
            reviewed = connection.execute(
                "SELECT 1 FROM claim_events JOIN users ON users.id = claim_events.user_id "
                "WHERE claim_id = ? AND users.role = 'accountant'", (claim_id,)).fetchone()
            if reviewed and user.role == Role.EMPLOYEE:
                raise NotAllowed("An accountant has already reviewed this claim, so its last "
                                 "receipt cannot be removed.")
            connection.execute("DELETE FROM claims WHERE id = ?", (claim_id,))
            _audit(connection)
            return None
        for table in ("receipt_files", "original_receipts"):
            connection.execute(f"DELETE FROM {table} WHERE claim_id = ? AND receipt_id = ?",
                               (claim_id, receipt_id))
        _update_claim(connection, claim)
        _add_event(connection, claim_id, user, "Removed a receipt")
        _audit(connection)
        return _for_viewer(_find_claim(connection, user, claim_id), user)


# ---------- Accountants ----------

def decide_claim(path: Path, user: User, claim_id: str, version: int, status: ClaimStatus,
                 note: str = "", even_if_incomplete: bool = False) -> ClaimRecord:
    """Approve, reject or ask for information.

    Approving a claim with incomplete lines raises IncompleteClaimError, unless
    even_if_incomplete is True. Lines that are not decided are paid as zero.
    """
    note = note.strip()
    if status not in DECISIONS:
        raise AccessError("Please approve, reject or ask for information.")
    if status == ClaimStatus.INFO_REQUESTED and not note:
        raise AccessError("Please write what information the employee needs to give.")
    with open_accounts(path) as connection:
        user = _require(connection, user, Role.ACCOUNTANT)
        claim = _find_claim_to_change(connection, user, claim_id, version).claim
        action = ClaimStatus(status).value
        problems = _find_incomplete(claim) if status == ClaimStatus.APPROVED else []
        if problems:
            if not even_if_incomplete:
                raise IncompleteClaimError(problems)
            action = "Approved with incomplete lines"
        claim.status, claim.finance_note = ClaimStatus(status), note
        _update_claim(connection, claim)
        _add_event(connection, claim_id, user, action, note)
        return _find_claim(connection, user, claim_id)


def link_claim(path: Path, user: User, claim_id: str, version: int, username: str) -> ClaimRecord:
    """Give an older claim, saved before accounts existed, to an employee."""
    with open_accounts(path) as connection:
        user = _require(connection, user, Role.ACCOUNTANT)
        record = _find_claim_to_change(connection, user, claim_id, version)
        if record.owner_id is not None:
            raise AccessError("This claim already belongs to an employee.")
        employee = connection.execute(
            "SELECT id, username FROM users WHERE username = ? AND role = 'employee'",
            (username.strip().lower(),)).fetchone()
        if employee is None:
            raise AccessError("There is no employee with that username.")
        connection.execute("UPDATE claims SET owner_id = ?, version = version + 1 WHERE id = ?",
                           (employee["id"], claim_id))
        _add_event(connection, claim_id, user, "Linked to an employee", employee["username"])
        _audit(connection)
        return _find_claim(connection, user, claim_id)


def find_damaged_claims(path: Path, user: User) -> list[str]:
    with open_accounts(path, only_reading=True) as connection:
        _require(connection, user, Role.ACCOUNTANT)
        saved = [row["id"] for row in connection.execute("SELECT id FROM claims ORDER BY rowid")]
        readable = {record.claim.id for record in _read_all_claims(connection)}
        return [claim_id for claim_id in saved if claim_id not in readable]


def list_finance_head(path: Path, user: User) -> list[tuple[str, str]]:
    """P12: return (employee, month) where the finance head must also approve."""
    with open_accounts(path, only_reading=True) as connection:
        _require(connection, user, Role.ACCOUNTANT)
        receipts = []
        for record in _read_all_claims(connection):
            name = record.claim.employee_name
            if record.username:
                name = f"{name} ({record.username})"  # Two people can have the same name
            receipts += [r.model_copy(update={"employee_name": name}) for r in _with_owner(record)]
        return employees_needing_finance_head(receipts, database.read_policy(connection))


def change_policy(path: Path, user: User, policy: Policy,
                  expected: Policy | None = None) -> list[str]:
    """Save the policy and check every claim. Returns the names of claims sent back.

    `expected` is the policy that was on the screen. If another accountant has
    changed it since then, nothing is saved.
    """
    with open_accounts(path) as connection:
        _require(connection, user, Role.ACCOUNTANT)
        if expected is not None and database.read_policy(connection) != expected:
            raise ConflictError("The policy was changed while you had it open. Please reload it.")
        database.write_policy(connection, policy)
        return _audit(connection)


def export_csv(path: Path, user: User, month: str | None = None) -> bytes:
    with open_accounts(path, only_reading=True) as connection:
        _require(connection, user, Role.ACCOUNTANT)
        claims = [record.claim for record in _read_all_claims(connection)]
    return create_csv([claim for claim in claims if month in (None, claim.month)])


def list_employees(path: Path, user: User) -> list[User]:
    with open_accounts(path, only_reading=True) as connection:
        _require(connection, user, Role.ACCOUNTANT)
        return [to_user(row) for row in connection.execute(
            "SELECT * FROM users WHERE role = 'employee' ORDER BY id")]


def set_employee_active(path: Path, user: User, username: str, active: bool) -> User:
    """Turn an employee's account on or off. Accountants are managed in the terminal."""
    with open_accounts(path) as connection:
        _require(connection, user, Role.ACCOUNTANT)
        connection.execute("UPDATE users SET active = ? WHERE username = ? AND role = 'employee'",
                           (int(active), username.strip().lower()))
        row = connection.execute("SELECT * FROM users WHERE username = ? AND role = 'employee'",
                                 (username.strip().lower(),)).fetchone()
        if row is None:
            raise AccessError("There is no employee with that username.")
        return to_user(row)
