"""Tests for the database upgrade. Every test uses a temporary database."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from core import database, migrations
from core.database import (
    StorageError, delete_claim, load_claims, load_default_policy, load_fake_receipts,
    load_original_receipts, load_policy, save_claim, save_policy, update_claim,
)
from core.migrations import inspect_database, migrate_database, restore_backup
from core.models import Claim, ClaimStatus

NEW_TABLES = {"users", "claim_events", "receipt_files"}
ADD_USER = ("INSERT INTO users (username, full_name, password_hash, role, created_at) "
            "VALUES (?, 'Test', 'not-a-real-hash', ?, '2026-12-22')")


@pytest.fixture
def old_database(monkeypatch, tmp_path):
    """An original database with two claims, a correction and an edited policy."""
    path = tmp_path / "claims.db"
    monkeypatch.setattr(database, "DATABASE_FILE", path)
    receipts = load_fake_receipts()
    save_claim(Claim(id="C1", employee_name="Asha Rao", month="2026-12", receipts=receipts[:2]))
    save_claim(Claim(id="C2", employee_name="आशा राव", month="2026-11", receipts=receipts[2:4],
                     status=ClaimStatus.APPROVED, finance_note="Checked ₹ amounts"))
    claim = load_claims()[0]
    claim.receipts[0].vendor = "Corrected name"
    update_claim("C1", claim)
    policy = load_default_policy()
    policy.claim_window_days = 45
    save_policy(policy)
    return path


def run_sql(path, sql, values=()):
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        with connection:
            return connection.execute(sql, values).fetchall()


def structure(path):
    return run_sql(path, "SELECT name, sql FROM sqlite_master ORDER BY name")


def version(path):
    return run_sql(path, "PRAGMA user_version")[0][0]


def everything():
    """What the app itself reads from the database."""
    claims = load_claims()
    return claims, [load_original_receipts(claim.id) for claim in claims], load_policy()


# ---------- Upgrade ----------

def test_upgrade_keeps_all_existing_data(old_database):
    checks, contents = inspect_database(old_database), everything()
    report = migrate_database(old_database)
    assert report.upgraded and version(old_database) == 1
    assert NEW_TABLES <= {name for name, _ in structure(old_database)}
    assert report.tables == checks == inspect_database(old_database)
    assert [check.rows for check in checks.values()] == [2, 4, 1]
    assert everything() == contents


def test_existing_claims_have_no_owner_and_no_users_are_created(old_database):
    migrate_database(old_database)
    assert run_sql(old_database, "SELECT owner_id, version FROM claims") == [(None, 1), (None, 1)]
    assert run_sql(old_database, "SELECT * FROM users") == []


def test_backup_is_a_full_copy_of_the_old_database(old_database):
    old_structure, checks = structure(old_database), inspect_database(old_database)
    backup = migrate_database(old_database).backup
    assert inspect_database(backup) == checks
    assert structure(backup) == old_structure and version(backup) == 0


def test_running_twice_changes_nothing(old_database):
    migrate_database(old_database)
    file_before = old_database.read_bytes()
    second = migrate_database(old_database)
    assert not second.upgraded and second.backup is None
    assert old_database.read_bytes() == file_before
    assert len(list((old_database.parent / "backups").iterdir())) == 1


def test_two_upgrades_at_the_same_time(old_database):
    checks = inspect_database(old_database)
    with ThreadPoolExecutor(2) as pool:
        reports = list(pool.map(migrate_database, [old_database, old_database]))
    assert sorted(report.upgraded for report in reports) == [False, True]
    assert inspect_database(old_database) == checks


def test_existing_functions_still_work_after_the_upgrade(old_database):
    migrate_database(old_database)
    save_claim(Claim(id="C3", employee_name="Meena Iyer", month="2026-12",
                     receipts=load_fake_receipts()[4:5]))
    claim = load_claims()[2]
    claim.status = ClaimStatus.REJECTED
    update_claim("C3", claim)
    assert [c.id for c in load_claims()] == ["C1", "C2", "C3"]
    assert load_claims()[2].status == ClaimStatus.REJECTED
    assert delete_claim("C3") and load_original_receipts("C3") == []


# ---------- Failure and rollback ----------

@pytest.mark.parametrize("bad_step", [
    "CREATE TABLE broken (",
    "UPDATE claims SET data = '{}' WHERE id = 'C1'",
    "DELETE FROM original_receipts WHERE claim_id = 'C2'",
])
def test_failed_upgrade_leaves_the_database_unchanged(old_database, monkeypatch, bad_step):
    file_before = old_database.read_bytes()
    monkeypatch.setattr(migrations, "UPGRADE_STEPS", [*migrations.UPGRADE_STEPS, bad_step])
    with pytest.raises(StorageError, match="not upgraded"):
        migrate_database(old_database)
    assert old_database.read_bytes() == file_before


def test_no_upgrade_without_a_good_backup(old_database, monkeypatch):
    file_before = old_database.read_bytes()

    def fail(*args):
        raise OSError("disk full")
    monkeypatch.setattr(migrations, "back_up", fail)
    with pytest.raises(StorageError, match="disk full"):
        migrate_database(old_database)
    assert old_database.read_bytes() == file_before


def test_restore_undoes_the_upgrade_and_keeps_newer_work(old_database):
    old_structure, contents = structure(old_database), everything()
    backup = migrate_database(old_database).backup
    save_claim(Claim(id="NEW", employee_name="Asha Rao", month="2026-12"))
    replaced = restore_backup(backup, old_database)
    assert structure(old_database) == old_structure and version(old_database) == 0
    assert everything() == contents
    assert run_sql(replaced, "SELECT id FROM claims WHERE id = 'NEW'") == [("NEW",)]
    assert migrate_database(old_database).upgraded  # It can be upgraded again


def test_damaged_backup_is_never_restored(old_database):
    file_before = old_database.read_bytes()
    bad = old_database.parent / "bad.db"
    bad.write_bytes(b"This is not a database" * 100)
    with pytest.raises(StorageError):
        restore_backup(bad, old_database)
    assert old_database.read_bytes() == file_before


def test_wrong_files_are_refused(tmp_path, old_database):
    with pytest.raises(StorageError):
        migrate_database(tmp_path / "missing.db")
    assert not (tmp_path / "missing.db").exists()
    run_sql(tmp_path / "other.db", "CREATE TABLE something (id)")
    with pytest.raises(StorageError):
        migrate_database(tmp_path / "other.db")
    run_sql(old_database, "PRAGMA user_version = 99")
    with pytest.raises(StorageError, match="newer version"):
        migrate_database(old_database)


# ---------- Rules kept by the new tables ----------

def test_new_tables_refuse_bad_values(old_database):
    migrate_database(old_database)
    run_sql(old_database, ADD_USER, ("asha", "employee"))
    assert run_sql(old_database, "SELECT active FROM users") == [(0,)]  # Waits for approval
    for sql, values in (
        (ADD_USER, ("ASHA", "employee")),  # The same username in capitals
        (ADD_USER, ("ravi", "admin")),
        ("UPDATE claims SET owner_id = 999 WHERE id = 'C1'", ()),
    ):
        with pytest.raises(sqlite3.IntegrityError):
            run_sql(old_database, sql, values)


def test_deleting_a_claim_deletes_its_file_and_events(old_database):
    migrate_database(old_database)
    run_sql(old_database, "INSERT INTO receipt_files VALUES ('C1', 'R01', 'image/png', x'00')")
    run_sql(old_database, "INSERT INTO claim_events (claim_id, action, created_at) "
                          "VALUES ('C1', 'submitted', '2026-12-22')")
    assert delete_claim("C1")
    assert run_sql(old_database, "SELECT * FROM receipt_files") == []
    assert run_sql(old_database, "SELECT * FROM claim_events") == []
