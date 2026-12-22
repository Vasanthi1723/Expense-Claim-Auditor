"""Tests for accounts and login. Every test uses a temporary database.

The passwords here are made up and only exist in these tests.
"""

import getpass
import inspect
import re
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import manage_users
from core import auth
from core.auth import (
    LOGIN_FAILED, NOT_ACTIVE, AccountError, Role, create_accountant, get_logged_in_user,
    get_login_stamp, hash_password, list_users, log_in, register_employee, reset_password,
    set_active, verify_password,
)
from core.database import CREATE_TABLES, StorageError
from core.migrations import migrate_database

PROJECT = Path(__file__).parent.parent
GOOD = "Test-only river lamp 47"
OTHER = "Test-only cloud spoon 92"
REAL_SCRYPT_N = auth.SCRYPT_N


@pytest.fixture(autouse=True)
def quick_hashes(monkeypatch):
    """Less work for each hash, so the tests are quick. One test uses the real setting."""
    monkeypatch.setattr(auth, "SCRYPT_N", 2**4)


@pytest.fixture
def path(tmp_path):
    file = tmp_path / "test-accounts.db"
    with closing(sqlite3.connect(file)) as connection:
        connection.executescript(CREATE_TABLES)
    migrate_database(file)
    return file


@pytest.fixture
def asha(path):
    """An active employee."""
    register_employee(path, "asha", "Asha Rao", GOOD)
    return set_active(path, "asha", True)


def row(path, username):
    with closing(sqlite3.connect(path)) as connection:
        connection.row_factory = sqlite3.Row
        return dict(connection.execute("SELECT * FROM users WHERE username = ?",
                                       (username,)).fetchone())


def fail_login(path, username="asha", times=1):
    for _ in range(times):
        with pytest.raises(AccountError) as error:
            log_in(path, username, "wrong password here")
        assert str(error.value) == LOGIN_FAILED


# ---------- Password hashing ----------

def test_hash_has_a_random_salt_and_no_password():
    first, second = hash_password(GOOD), hash_password(GOOD)
    assert first != second and first.split("$")[4] != second.split("$")[4]
    assert GOOD not in first and first.startswith("scrypt$")
    assert verify_password(GOOD, first) and verify_password(GOOD, second)
    assert not verify_password(GOOD.lower(), first)


def test_real_setting_is_strong_and_works(monkeypatch):
    monkeypatch.setattr(auth, "SCRYPT_N", REAL_SCRYPT_N)
    saved = hash_password(GOOD)
    assert saved.startswith("scrypt$32768$8$3$")
    assert verify_password(GOOD, saved)


@pytest.mark.parametrize("damaged", ["", "text", "md5$1$1$1$aa$aa", "scrypt$x$8$3$aa$aa",
                                     "scrypt$3$8$3$aa$aa"])
def test_damaged_hash_never_matches(damaged):
    assert not verify_password(GOOD, damaged)


def test_password_is_not_in_the_database_files(path, asha):
    create_accountant(path, "meena", "Meena Iyer", OTHER)
    for file in path.parent.rglob("*"):
        if file.is_file():
            assert GOOD.encode() not in file.read_bytes()
            assert OTHER.encode() not in file.read_bytes()


# ---------- Registration ----------

def test_registration_always_makes_an_inactive_employee(path):
    user = register_employee(path, "  Asha.Rao ", " Asha   Rao ", GOOD)
    assert (user.username, user.full_name) == ("asha.rao", "Asha Rao")
    assert user.role == Role.EMPLOYEE and not user.active
    assert "role" not in inspect.signature(register_employee).parameters


def test_username_can_be_used_once_even_in_capitals(path, asha):
    before = row(path, "asha")
    with pytest.raises(AccountError, match="already taken"):
        register_employee(path, "ASHA", "Someone Else", OTHER)
    assert row(path, "asha") == before


@pytest.mark.parametrize("username, name, password, message", [
    ("ab", "Asha", GOOD, "username needs"),
    ("asha rao", "Asha", GOOD, "username needs"),
    ("x' OR '1'='1", "Asha", GOOD, "username needs"),
    ("аsha", "Asha", GOOD, "username needs"),  # The first letter is Cyrillic
    ("asha", "   ", GOOD, "full name"),
    ("asha", "Asha", "short", "at least 15"),
    ("asha", "Asha", "a1B" * 50, "up to 128"),
    ("asha", "Asha", "my name is Asha 1947", "easy to guess"),
    ("asha", "Asha", "abababababababab", "easy to guess"),
])
def test_bad_details_are_refused(path, username, name, password, message):
    with pytest.raises(AccountError, match=message):
        register_employee(path, username, name, password)
    assert list_users(path) == []


# ---------- Login ----------

def test_correct_login(path, asha):
    assert log_in(path, " Asha ", GOOD) == asha
    assert "hash" not in repr(asha)


def test_wrong_password_and_unknown_username_look_the_same(path, asha, monkeypatch):
    checked = []
    real = auth.verify_password
    monkeypatch.setattr(auth, "verify_password",
                        lambda *values: checked.append(1) or real(*values))
    fail_login(path, "asha")
    fail_login(path, "nobody")
    fail_login(path, "' OR 1=1 --")
    assert len(checked) == 3  # The slow check always runs, so timing gives no clue


def test_inactive_account_cannot_log_in(path):
    register_employee(path, "asha", "Asha Rao", GOOD)
    with pytest.raises(AccountError) as error:
        log_in(path, "asha", GOOD)
    assert str(error.value) == NOT_ACTIVE
    fail_login(path)  # A wrong password does not reveal that the account is inactive


def test_success_clears_earlier_failures(path, asha):
    fail_login(path, times=4)
    log_in(path, "asha", GOOD)
    fail_login(path, times=4)
    assert log_in(path, "asha", GOOD)


# ---------- Lockout ----------

def test_lock_after_five_failures_then_opens_after_fifteen_minutes(path, asha, monkeypatch):
    start = auth._now()
    monkeypatch.setattr(auth, "_now", lambda: start)
    fail_login(path, times=5)
    with pytest.raises(AccountError) as error:
        log_in(path, "asha", GOOD)  # Correct, but locked. The message is the same
    assert str(error.value) == LOGIN_FAILED
    locked_until = row(path, "asha")["locked_until"]

    monkeypatch.setattr(auth, "_now", lambda: start + timedelta(minutes=14, seconds=59))
    fail_login(path)
    assert row(path, "asha")["locked_until"] == locked_until  # Trying does not extend it
    monkeypatch.setattr(auth, "_now", lambda: start + timedelta(minutes=15, seconds=1))
    fail_login(path)
    assert log_in(path, "asha", GOOD)


def test_lock_affects_only_one_account(path, asha):
    create_accountant(path, "meena", "Meena Iyer", OTHER)
    fail_login(path, times=5)
    assert log_in(path, "meena", OTHER)


def test_guesses_sent_together_cannot_pass_the_limit(path, asha, monkeypatch):
    allowed = []
    real = auth._count_attempt

    def count(*values):
        result = real(*values)
        allowed.append(result[1])
        return result
    monkeypatch.setattr(auth, "_count_attempt", count)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: fail_login(path), range(20)))
    assert len(allowed) == 20 and sum(allowed) == 5


# ---------- Staying logged in ----------

def test_login_ends_when_deactivated_or_password_reset(path, asha):
    stamp = get_login_stamp(path, asha.id)
    assert get_logged_in_user(path, asha.id, stamp) == asha
    assert get_logged_in_user(path, asha.id, "wrong") is None
    assert get_logged_in_user(path, 999, stamp) is None
    set_active(path, "asha", False)
    assert get_logged_in_user(path, asha.id, stamp) is None
    set_active(path, "asha", True)
    reset_password(path, "asha", OTHER)
    assert get_logged_in_user(path, asha.id, stamp) is None


# ---------- manage_users.py ----------

@pytest.fixture
def terminal(path, monkeypatch, capsys):
    """Run a command, with the given answers to the hidden password questions."""
    def run(*arguments, answers=()):
        waiting = list(answers)
        monkeypatch.setattr(manage_users.sys.stdin, "isatty", lambda: True, raising=False)
        monkeypatch.setattr(manage_users, "getpass", lambda question: waiting.pop(0))
        code = manage_users.main(["--database", str(path), *arguments])
        printed = "".join(capsys.readouterr())
        assert GOOD not in printed and OTHER not in printed and "scrypt" not in printed
        return code, printed
    return run


def test_new_database_has_no_accounts(path):
    assert list_users(path) == []


def test_terminal_creates_an_accountant_who_can_log_in(path, terminal):
    code, printed = terminal("create-accountant", "meena", "Meena Iyer", answers=[GOOD, GOOD])
    assert code == 0 and "meena (accountant) was created" in printed
    assert log_in(path, "meena", GOOD).role == Role.ACCOUNTANT
    assert "meena | Meena Iyer | accountant | active" in terminal("list")[1]


def test_terminal_deactivates_activates_and_resets(path, terminal):
    create_accountant(path, "meena", "Meena Iyer", GOOD)
    assert terminal("deactivate", "meena")[0] == 0
    with pytest.raises(AccountError, match="not active"):
        log_in(path, "meena", GOOD)
    assert terminal("activate", "meena")[0] == 0
    fail_login(path, "meena", times=5)
    assert terminal("reset-password", "meena", answers=[OTHER, OTHER])[0] == 0
    assert log_in(path, "meena", OTHER)  # The lock was removed too
    fail_login(path, "meena")


def test_terminal_mistakes_change_nothing(path, terminal):
    assert terminal("create-accountant", "meena", "Meena", answers=[GOOD, OTHER])[0] == 1
    assert terminal("create-accountant", "meena", "Meena", answers=["short", "short"])[0] == 1
    assert terminal("activate", "nobody")[0] == 1
    assert terminal("reset-password", "nobody", answers=[GOOD, GOOD])[0] == 1
    assert list_users(path) == []


def test_password_cannot_be_given_in_the_command_or_shown(path, monkeypatch):
    with pytest.raises(SystemExit):
        manage_users.main(["--database", str(path), "create-accountant", "a.b", "A", GOOD])
    with pytest.raises(SystemExit):  # There is no default database
        manage_users.main(["list"])

    def cannot_hide(question):
        manage_users.warnings.warn("shown", getpass.GetPassWarning)
    monkeypatch.setattr(manage_users.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(manage_users, "getpass", cannot_hide)
    assert manage_users.main(["--database", str(path), "create-accountant", "a.b", "A"]) == 1
    assert list_users(path) == []


def test_password_from_another_program_is_refused(path):
    result = subprocess.run(
        [sys.executable, "manage_users.py", "--database", str(path), "create-accountant",
         "meena", "Meena"], cwd=PROJECT, input=f"{GOOD}\n{GOOD}\n", capture_output=True, text=True,
        timeout=30)
    assert result.returncode == 1 and "terminal" in result.stderr
    assert list_users(path) == []


# ---------- Keeping it separate ----------

def test_database_that_is_not_upgraded_is_refused_and_unchanged(tmp_path):
    old = tmp_path / "old.db"
    with closing(sqlite3.connect(old)) as connection:
        connection.executescript(CREATE_TABLES)
    before = old.read_bytes()
    with pytest.raises(StorageError, match="not been upgraded"):
        register_employee(old, "asha", "Asha Rao", GOOD)
    assert old.read_bytes() == before
    with pytest.raises(StorageError):
        list_users(tmp_path / "missing.db")
    assert not (tmp_path / "missing.db").exists()


def test_no_screen_can_create_an_accountant():
    for file in [PROJECT / "app.py", *(PROJECT / "views").glob("*.py")]:
        code = file.read_text(encoding="utf-8")
        assert not re.search(r"create_accountant|_create_user|ACCOUNTANT", code), file.name


# ---------- Login screen ----------

@pytest.fixture
def preview(path, monkeypatch):
    monkeypatch.setenv("EXPENSE_TEST_FOLDER", str(path.parent))
    app = AppTest.from_file(str(PROJECT / "tests" / "login_preview.py"), default_timeout=20).run()
    assert not app.exception
    return app


def fill(app, button, **values):
    for box in app.text_input:
        if box.label in values:
            box.input(values[box.label])
    next(b for b in app.button if b.label == button).click().run()
    assert not app.exception
    return app


def sign_in(app, username, password):
    return fill(app, "Sign in", Username=username, Password=password)


def session(app):
    """Everything remembered, except Streamlit's own "was this button clicked: no"."""
    return {name: value for name, value in app.session_state.filtered_state.items()
            if not (name.startswith("FormSubmitter:") and value is False)}


def register(app, username, password, repeated):
    return fill(app, "Create account", **{
        "Full name": "Ravi Kumar", "Choose a username": username,
        "Choose a password": password, "Repeat the password": repeated})


def test_screen_registration(path, preview):
    register(preview, "ravi", GOOD, OTHER)
    assert "different" in preview.error[0].value and list_users(path) == []
    register(preview, "ravi", GOOD, GOOD)
    assert "must activate" in preview.success[0].value
    user = list_users(path)[0]
    assert user.role == Role.EMPLOYEE and not user.active
    assert GOOD not in str(session(preview))
    sign_in(preview, "ravi", GOOD)
    assert preview.error[0].value == NOT_ACTIVE and "user_id" not in session(preview)


def test_screen_login_and_logout_clear_everything(path, asha, preview):
    sign_in(preview, "asha", "wrong password here")
    assert preview.error[0].value == LOGIN_FAILED
    preview.session_state["photo"] = b"left by someone else"
    sign_in(preview, "asha", GOOD)
    assert preview.title[0].value == "Signed in as asha"
    assert set(session(preview)) == {"user_id", "login_stamp"}

    for name in ("open_receipt", "photo", "last_employee"):
        preview.session_state[name] = "private"
    next(b for b in preview.button if b.label == "Sign out").click().run()
    assert session(preview) == {}
    assert preview.title[0].value == "Expense Claim Auditor"
    preview.run()
    assert preview.title[0].value == "Expense Claim Auditor"  # Refreshing does not sign in


def test_screen_signs_out_when_the_account_is_turned_off(path, asha, preview):
    sign_in(preview, "asha", GOOD)
    preview.session_state["photo"] = b"private"
    set_active(path, "asha", False)
    preview.run()
    assert preview.title[0].value == "Expense Claim Auditor" and session(preview) == {}
