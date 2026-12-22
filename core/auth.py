"""User accounts: registration, login and password storage.

The normal app does not use this file yet. Every function must be told which
database to use, and refuses one that has not been upgraded for accounts.

Passwords are never stored, logged or shown. Only a scrypt hash is saved.
"""

import base64
import hashlib
import hmac
import re
import secrets
import sqlite3
import unicodedata
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from functools import cache
from pathlib import Path

from core.database import StorageError
from core.migrations import LATEST_VERSION

# One of the scrypt settings recommended by the OWASP Password Storage Cheat Sheet.
# It uses about 32 MB of memory for each login.
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 3
SCRYPT_MAX_MEMORY = 64 * 1024 * 1024

# OWASP calls shorter passwords weak when there is no second login step
MIN_PASSWORD_LENGTH = 15
MAX_PASSWORD_LENGTH = 128
MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15

LOGIN_FAILED = (f"The username or password is incorrect. After {MAX_FAILED_LOGINS} wrong tries, "
                f"an account is locked for {LOCK_MINUTES} minutes.")
NOT_ACTIVE = "Your account is not active. Please ask an accountant to activate it."


class AccountError(Exception):
    """A problem with a message that is safe and helpful to show the user."""


class Role(str, Enum):
    EMPLOYEE = "employee"
    ACCOUNTANT = "accountant"


@dataclass(frozen=True)
class User:
    """An account. It never includes the password hash."""

    id: int
    username: str
    full_name: str
    role: Role
    active: bool


# ---------- Passwords ----------

def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    # The same letter can be typed in different ways. This makes them equal.
    text = unicodedata.normalize("NFKC", password).encode("utf-8", "surrogatepass")
    return hashlib.scrypt(text, salt=salt, n=n, r=r, p=p, maxmem=SCRYPT_MAX_MEMORY, dklen=32)


def hash_password(password: str) -> str:
    """Return "scrypt$n$r$p$salt$hash". The salt is random, so every hash is different."""
    salt = secrets.token_bytes(16)
    digest = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    parts = [base64.b64encode(value).decode() for value in (salt, digest)]
    return "$".join(["scrypt", str(SCRYPT_N), str(SCRYPT_R), str(SCRYPT_P), *parts])


def verify_password(password: str, saved_hash: str) -> bool:
    if len(password) > MAX_PASSWORD_LENGTH:
        return False
    try:
        method, n, r, p, salt, digest = saved_hash.split("$")
        if method != "scrypt":
            return False
        actual = _scrypt(password, base64.b64decode(salt), int(n), int(r), int(p))
        return hmac.compare_digest(actual, base64.b64decode(digest))
    except ValueError:  # The saved hash is damaged
        return False


@cache
def _dummy_hash() -> str:
    """Checked when a username does not exist, so that takes just as long."""
    return hash_password(secrets.token_urlsafe(32))


# ---------- Checking new details ----------

def _check_username(username: str) -> str:
    username = username.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,29}", username):
        raise AccountError("The username needs 3 to 30 characters. Use only English letters, "
                           "numbers, dots, dashes and underscores.")
    return username


def _check_full_name(full_name: str) -> str:
    full_name = " ".join(full_name.split())
    if not 1 <= len(full_name) <= 100 or any(unicodedata.category(c) == "Cc" for c in full_name):
        raise AccountError("Please enter your full name, using up to 100 characters.")
    return full_name


def _check_password(password: str, username: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AccountError(f"The password needs at least {MIN_PASSWORD_LENGTH} characters. "
                           "A few unrelated words work well.")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise AccountError(f"The password can have up to {MAX_PASSWORD_LENGTH} characters.")
    if username in password.lower() or len(set(password)) < 6:
        raise AccountError("The password is too easy to guess. Do not use your username or "
                           "repeat the same few characters.")


# ---------- Database ----------

def _now() -> datetime:
    return datetime.now(timezone.utc)


@contextmanager
def open_accounts(path: Path, only_reading: bool = False):
    """Open an upgraded database. Save every change, or none if something fails."""
    try:
        address = f"{Path(path).resolve().as_uri()}?mode=rw"  # Never creates a new file
        with closing(sqlite3.connect(address, uri=True, timeout=10,
                                     isolation_level=None)) as connection:
            connection.row_factory = sqlite3.Row
            if connection.execute("PRAGMA user_version").fetchone()[0] != LATEST_VERSION:
                raise StorageError("This database has not been upgraded for user accounts.")
            connection.execute("PRAGMA foreign_keys = ON")
            # IMMEDIATE makes a second person wait, so two changes cannot mix
            connection.execute("BEGIN" if only_reading else "BEGIN IMMEDIATE")
            try:
                yield connection
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
    except sqlite3.Error as error:
        raise StorageError(f"The accounts could not be used: {error}") from error


def to_user(row) -> User:
    return User(row["id"], row["username"], row["full_name"], Role(row["role"]),
                bool(row["active"]))


def _find(connection, username: str):
    return connection.execute("SELECT * FROM users WHERE username = ?",
                              (username.strip().lower(),)).fetchone()


def _create_user(path, username, full_name, password, role: Role, active: bool) -> User:
    username, full_name = _check_username(username), _check_full_name(full_name)
    _check_password(password, username)
    password_hash = hash_password(password)
    with open_accounts(path) as connection:
        if _find(connection, username):
            raise AccountError("That username is already taken.")
        connection.execute(
            "INSERT INTO users (username, full_name, password_hash, role, active, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (username, full_name, password_hash, role.value, int(active), _now().isoformat()))
        return to_user(_find(connection, username))


# ---------- Accounts ----------

def register_employee(path: Path, username: str, full_name: str, password: str) -> User:
    """Public registration. The role cannot be chosen, and the account starts inactive."""
    return _create_user(path, username, full_name, password, Role.EMPLOYEE, active=False)


def create_accountant(path: Path, username: str, full_name: str, password: str) -> User:
    """Only manage_users.py may call this. Never call it from a screen."""
    return _create_user(path, username, full_name, password, Role.ACCOUNTANT, active=True)


def set_active(path: Path, username: str, active: bool) -> User:
    with open_accounts(path) as connection:
        connection.execute("UPDATE users SET active = ? WHERE username = ?",
                           (int(active), username.strip().lower()))
        row = _find(connection, username)
        if row is None:
            raise AccountError("There is no account with that username.")
        return to_user(row)


def reset_password(path: Path, username: str, password: str) -> User:
    """Set a new password and remove any lock. Existing logins stop working."""
    username = username.strip().lower()
    _check_password(password, username)
    password_hash = hash_password(password)
    with open_accounts(path) as connection:
        connection.execute("UPDATE users SET password_hash = ?, failed_logins = 0, "
                           "locked_until = NULL WHERE username = ?", (password_hash, username))
        row = _find(connection, username)
        if row is None:
            raise AccountError("There is no account with that username.")
        return to_user(row)


def list_users(path: Path) -> list[User]:
    with open_accounts(path, only_reading=True) as connection:
        return [to_user(row) for row in connection.execute("SELECT * FROM users ORDER BY id")]


# ---------- Login ----------

def _count_attempt(path: Path, username: str) -> tuple[str | None, bool]:
    """Count this try as wrong before checking it. Return (saved hash, allowed).

    Counting first means that many tries sent together cannot pass the limit.
    """
    with open_accounts(path) as connection:
        row = _find(connection, username)
        if row is None:
            return None, False
        failed = row["failed_logins"]
        if row["locked_until"]:
            if datetime.fromisoformat(row["locked_until"]) > _now():
                return row["password_hash"], False
            failed = 0  # The lock has ended
        failed += 1
        locked_until = None
        if failed >= MAX_FAILED_LOGINS:
            locked_until = (_now() + timedelta(minutes=LOCK_MINUTES)).isoformat()
        connection.execute("UPDATE users SET failed_logins = ?, locked_until = ? WHERE id = ?",
                           (failed, locked_until, row["id"]))
        return row["password_hash"], True


def log_in(path: Path, username: str, password: str) -> User:
    """Return the user, or raise AccountError.

    A wrong username, a wrong password and a locked account all give the same
    message, so it does not reveal which usernames exist.
    """
    saved_hash, allowed = _count_attempt(path, username)
    correct = verify_password(password, saved_hash or _dummy_hash())
    if not (correct and allowed):
        raise AccountError(LOGIN_FAILED)
    with open_accounts(path) as connection:
        # The hash is checked again in case the password was reset a moment ago
        connection.execute("UPDATE users SET failed_logins = 0, locked_until = NULL "
                           "WHERE username = ? AND password_hash = ?",
                           (username.strip().lower(), saved_hash))
        row = _find(connection, username)
        if row is None or row["password_hash"] != saved_hash:
            raise AccountError(LOGIN_FAILED)
        user = to_user(row)
    if not user.active:  # Only shown to someone who knows the password
        raise AccountError(NOT_ACTIVE)
    return user


def _stamp(password_hash: str) -> str:
    return hashlib.sha256(password_hash.encode()).hexdigest()


def get_login_stamp(path: Path, user_id: int) -> str:
    """Return a value that changes when the password does. Keep it with the login."""
    with open_accounts(path, only_reading=True) as connection:
        row = connection.execute("SELECT password_hash FROM users WHERE id = ?",
                                 (user_id,)).fetchone()
    return _stamp(row["password_hash"]) if row else ""


def get_logged_in_user(path: Path, user_id: int, stamp: str) -> User | None:
    """Return the user, or None if the account is off or its password has changed."""
    with open_accounts(path, only_reading=True) as connection:
        row = connection.execute("SELECT * FROM users WHERE id = ? AND active = 1",
                                 (user_id,)).fetchone()
    if row is None or not hmac.compare_digest(_stamp(row["password_hash"]), stamp):
        return None
    return to_user(row)
