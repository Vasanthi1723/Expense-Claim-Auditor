"""Tests for saving claims. Each test uses its own temporary database."""

import sqlite3
import subprocess
import sys
from collections import defaultdict

import pytest

from core import database
from core.database import (
    StorageError, delete_claim, find_damaged_claims, get_claim_by_id, load_claims,
    load_default_policy, load_fake_receipts, load_original_receipts, load_policy,
    save_claim, save_policy, update_claim,
)
from core.models import Claim, ClaimStatus
from core.rules import check_claims


@pytest.fixture(autouse=True)
def temporary_database(monkeypatch, tmp_path):
    """Never touch the real claims.db while testing."""
    monkeypatch.setattr(database, "DATABASE_FILE", tmp_path / "test.db")
    return tmp_path / "test.db"


def make_claims():
    """The 12 fake receipts, audited and grouped into one claim per employee."""
    receipts = load_fake_receipts()
    results = check_claims(receipts, load_default_policy())
    groups = defaultdict(list)
    for receipt in receipts:
        groups[receipt.employee_name].append(receipt)
    return [
        Claim(id=f"C{number}", employee_name=name, month="2026-12", receipts=group,
              results=[r for r in results if r.receipt_id in {x.id for x in group}])
        for number, (name, group) in enumerate(groups.items(), start=1)
    ]


def run_sql(path, sql, values=()):
    connection = sqlite3.connect(path)
    with connection:
        rows = connection.execute(sql, values).fetchall()
    connection.close()
    return rows


# ---------- Saving and loading ----------

def test_empty_database():
    assert load_claims() == []
    assert get_claim_by_id("missing") is None
    assert load_original_receipts("missing") == []
    assert find_damaged_claims() == []


def test_everything_is_saved_and_loaded_unchanged():
    claims = make_claims()  # Includes Hindi, Telugu, notes, results and missing values
    for claim in claims:
        save_claim(claim)
    assert load_claims() == claims
    assert get_claim_by_id("C2") == claims[1]


def test_claims_survive_a_restart(temporary_database):
    save_claim(make_claims()[0])
    code = ("import sys; from pathlib import Path; from core import database; "
            "database.DATABASE_FILE = Path(sys.argv[1]); "
            "print([c.employee_name for c in database.load_claims()])")
    new_program = subprocess.run([sys.executable, "-c", code, str(temporary_database)],
                                 capture_output=True, text=True, cwd=database.DATA_FOLDER.parent)
    assert new_program.stdout.strip() == "['Asha Rao']", new_program.stderr


def test_saving_twice_does_not_create_a_copy():
    claim = make_claims()[0]
    save_claim(claim)
    claim.finance_note = "Checked"
    save_claim(claim)
    assert [c.finance_note for c in load_claims()] == ["Checked"]


# ---------- Updating ----------

def test_update_replaces_the_claim_and_keeps_its_place():
    first, second, _ = make_claims()
    save_claim(first)
    save_claim(second)
    first.status = ClaimStatus.APPROVED
    first.finance_note = "All good"
    update_claim("C1", first)
    assert load_claims() == [first, second]


def test_original_receipt_is_kept_after_a_correction():
    claim = make_claims()[0]
    save_claim(claim)
    claim.receipts[0].total_amount = 9999
    update_claim("C1", claim)
    claim.receipts[0].total_amount = 8888
    save_claim(claim)
    assert get_claim_by_id("C1").receipts[0].total_amount == 8888
    assert load_original_receipts("C1")[0].total_amount == 10080


def test_receipt_added_later_also_keeps_its_original():
    claim = make_claims()[0]
    extra = claim.receipts.pop()
    save_claim(claim)
    claim.receipts.append(extra)
    update_claim("C1", claim)
    assert extra in load_original_receipts("C1")


def test_update_does_not_create_a_missing_claim():
    with pytest.raises(StorageError, match="not found"):
        update_claim("C1", make_claims()[0])
    assert load_claims() == []


def test_update_cannot_change_the_id():
    first, second, _ = make_claims()
    save_claim(first)
    with pytest.raises(StorageError, match="ID cannot be changed"):
        update_claim("C1", second)
    assert load_claims() == [first]


# ---------- Deleting ----------

def test_delete_removes_only_that_claim():
    first, second, _ = make_claims()
    save_claim(first)
    save_claim(second)
    assert delete_claim("C1") is True
    assert load_claims() == [second]
    assert load_original_receipts("C1") == []
    assert load_original_receipts("C2") != []
    assert delete_claim("C1") is False


# ---------- Invalid or damaged data ----------

@pytest.mark.parametrize("field, value, message", [
    ("id", " ", "no ID"), ("employee_name", "", "employee's name"),
    ("month", "December", "month"), ("month", "2026-13", "month"),
    ("status", "Maybe", "status"),
])
def test_invalid_claim_is_not_saved(field, value, message):
    claim = make_claims()[0]
    setattr(claim, field, value)
    with pytest.raises(StorageError, match=message):
        save_claim(claim)
    assert load_claims() == []


def test_invalid_correction_does_not_damage_the_saved_claim():
    claim = make_claims()[0]
    save_claim(claim)
    claim.receipts[0].total_amount = "about 500"
    with pytest.raises(StorageError, match="receipts.0.total_amount"):
        update_claim("C1", claim)
    assert get_claim_by_id("C1").receipts[0].total_amount == 10080


def test_two_receipts_cannot_share_an_id():
    claim = make_claims()[0]
    claim.receipts[1].id = claim.receipts[0].id
    with pytest.raises(StorageError, match="same ID"):
        save_claim(claim)


def test_text_that_looks_like_sql_is_only_text():
    claim = make_claims()[0]
    claim.employee_name = "x'); DROP TABLE claims; --"
    save_claim(claim)
    assert load_claims() == [claim]


def test_damaged_claim_is_reported_and_others_still_load(temporary_database):
    first, second, _ = make_claims()
    save_claim(first)
    save_claim(second)
    run_sql(temporary_database, "UPDATE claims SET data = '{broken' WHERE id = 'C1'")
    assert load_claims() == [second]
    assert find_damaged_claims() == ["C1"]
    with pytest.raises(StorageError, match="damaged"):
        get_claim_by_id("C1")


def test_file_that_is_not_a_database(temporary_database):
    temporary_database.write_bytes(b"This is not a database. " * 100)
    with pytest.raises(StorageError, match="could not be used"):
        load_claims()


# ---------- Policy and API key ----------

def test_policy_is_the_default_until_one_is_saved():
    assert load_policy() == load_default_policy()
    policy = load_default_policy()
    policy.meals_per_day.tier_1 = 1200
    save_policy(policy)
    save_policy(policy)
    assert load_policy() == policy


def test_invalid_policy_is_not_saved():
    policy = load_default_policy()
    policy.laundry_per_day = "a lot"
    with pytest.raises(StorageError, match="laundry_per_day"):
        save_policy(policy)
    assert load_policy() == load_default_policy()


def test_api_key_is_not_stored(temporary_database, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "secret-test-key")
    save_claim(make_claims()[0])
    save_policy(load_default_policy())
    assert b"secret-test-key" not in temporary_database.read_bytes()
