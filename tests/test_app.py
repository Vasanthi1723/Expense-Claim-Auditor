"""Tests for the finished app: setting it up, and app.py with both roles."""

import ast
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest
# These fixtures and helpers are shared. The first line has the fixtures
from test_employee import asha, meena, path, ravi, real_switch_page  # noqa: F401
from test_employee import PNG, PROJECT, click, everything, sign_in, travel

import manage_users
from core import database
from core.access import list_claims, submit_receipt
from core.auth import create_accountant
from core.database import CREATE_TABLES, StorageError, load_fake_receipts
from core.migrations import create_database, inspect_database
from core.models import Claim
from core.settings import find_setup_problem, get_database_path

PASSWORD = "Test-only river lamp 47"
APP_FILE = str(PROJECT / "app.py")


@pytest.fixture
def old_database(tmp_path):
    """An original single-user database with one claim."""
    file = tmp_path / "original" / "claims.db"
    file.parent.mkdir()
    receipts = load_fake_receipts()[:2]
    claim = Claim(id="C1", employee_name="Asha Rao", month="2026-12", receipts=receipts)
    with closing(sqlite3.connect(file)) as connection, connection:
        connection.executescript(CREATE_TABLES)
        connection.execute("INSERT INTO claims VALUES ('C1', ?)", (claim.model_dump_json(),))
        database.keep_original_receipts(connection, claim)
    return file


def open_app(monkeypatch, file):
    monkeypatch.setenv("EXPENSE_DATABASE", str(file))
    app = AppTest.from_file(APP_FILE, default_timeout=20).run()
    assert not app.exception
    return app


# ---------- Which database ----------

def test_database_can_be_chosen_and_is_never_in_the_project_by_default(monkeypatch, tmp_path):
    monkeypatch.setenv("EXPENSE_DATABASE", str(tmp_path / "copy.db"))
    assert get_database_path() == tmp_path / "copy.db"
    for value in (None, "", "  "):
        monkeypatch.delenv("EXPENSE_DATABASE", raising=False)
        if value is not None:
            monkeypatch.setenv("EXPENSE_DATABASE", value)
        chosen = get_database_path().resolve()
        assert chosen.name == "claims.db" and PROJECT.resolve() not in chosen.parents
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    assert PROJECT.resolve() not in get_database_path().resolve().parents


def test_app_without_a_database_explains_and_creates_nothing(monkeypatch, tmp_path):
    app = open_app(monkeypatch, tmp_path / "folder" / "missing.db")
    assert "has not been set up" in everything(app) and not app.button
    assert not (tmp_path / "folder").exists()


def test_app_never_changes_a_database_that_is_not_upgraded(monkeypatch, old_database):
    before = old_database.read_bytes()
    app = open_app(monkeypatch, old_database)
    assert "has not been upgraded" in everything(app) and not app.button
    assert "Asha" not in everything(app)
    assert old_database.read_bytes() == before
    assert [file.name for file in old_database.parent.iterdir()] == ["claims.db"]


# ---------- Setting up ----------

def test_set_up_copies_everything_and_only_reads_the_original(old_database, tmp_path, capsys):
    before, new = old_database.read_bytes(), tmp_path / "new" / "claims.db"
    command = ["--database", str(new), "set-up", "--copy-from", str(old_database)]
    assert manage_users.main(command) == 0
    assert "claims: 1 row(s)" in capsys.readouterr().out
    assert old_database.read_bytes() == before
    assert [file.name for file in old_database.parent.iterdir()] == ["claims.db"]
    assert inspect_database(new) == inspect_database(old_database)
    assert find_setup_problem(new) is None

    saved = new.read_bytes()
    assert manage_users.main(command) == 1  # Running it again never replaces the new one
    assert "already exists" in capsys.readouterr().err and new.read_bytes() == saved


def test_set_up_can_start_empty(tmp_path):
    new = tmp_path / "new.db"
    assert manage_users.main(["--database", str(new), "set-up"]) == 0
    assert find_setup_problem(new) is None
    assert [check.rows for check in inspect_database(new).values()] == [0, 0, 0]


def test_failed_set_up_leaves_nothing_behind(tmp_path, old_database):
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"This is not a database. " * 100)
    for source in (bad, tmp_path / "missing.db"):
        with pytest.raises(StorageError):
            create_database(tmp_path / "new.db", source)
        assert not (tmp_path / "new.db").exists()
    assert not (tmp_path / "missing.db").exists()
    with pytest.raises(StorageError, match="already exists"):
        create_database(old_database, old_database)  # Copying onto itself


# ---------- The integrated app ----------

def test_both_roles_in_the_real_app(monkeypatch, path, asha, ravi, meena):  # noqa: F811
    submit_receipt(path, asha, travel("a1"), PNG)
    submit_receipt(path, ravi, travel("r1", vendor="Private Cabs"), PNG)
    app = open_app(monkeypatch, path)
    assert app.title[0].value == "Expense Claim Auditor" and not app.metric
    sign_in(app, "asha")
    assert app.title[0].value == "Hello, Asha Rao" and "Ravi" not in everything(app)
    click(app, "Sign out")
    sign_in(app, "meena")
    text = everything(app)
    assert app.title[0].value == "Accountant dashboard" and "Asha" in text and "Ravi" in text


def test_claims_from_the_old_app_are_shown_only_to_accountants(monkeypatch, old_database, tmp_path):
    new = tmp_path / "new" / "claims.db"
    create_database(new, old_database)
    accountant = create_accountant(new, "meena", "Meena Iyer", PASSWORD)
    record = list_claims(new, accountant)[0]
    assert record.owner_id is None and record.claim.receipts == load_fake_receipts()[:2]
    app = open_app(monkeypatch, new)
    assert "Asha" not in everything(app)
    sign_in(app, "meena")
    assert "Asha Rao \\(no account\\)" in everything(app)


def test_app_only_uses_the_protected_portal():
    """The older screens have no permission checks, so app.py must never open them."""
    tree = ast.parse(Path(APP_FILE).read_text(encoding="utf-8"))
    used = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    used |= {item.name for node in ast.walk(tree) if isinstance(node, ast.Import)
             for item in node.names}
    assert used == {"streamlit", "core.settings", "views.portal", "views.theme"}
