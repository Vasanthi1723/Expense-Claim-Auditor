"""Tests for permissions and claim ownership. Every test uses a temporary database."""

import inspect
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import date

import pytest

from core import access, auth, database, extractor
from core.access import (
    DAILY_AI_READS, DUPLICATE_REASON, AccessError, ConflictError, NotAllowed, change_policy,
    correct_receipt, count_reads_left, decide_claim, export_csv, find_damaged_claims, get_claim,
    get_original_receipts, get_policy, get_receipt_file, link_claim, list_claims, list_employees,
    list_events, list_finance_head,
    remove_receipt, resubmit_claim, set_employee_active, start_ai_read, submit_receipt,
)
from core.auth import Role, create_accountant, register_employee, set_active
from core.database import (
    CREATE_TABLES, StorageError, load_default_policy, load_fake_receipts, save_claim,
)
from core.migrations import migrate_database
from core.models import Category, Claim, ClaimStatus, ItemKind, LineItem, Outcome, Receipt
from core.reports import create_csv
from core.rules import check_claims

PASSWORD = "Test-only river lamp 47"
PNG = b"\x89PNG\r\n\x1a\n made up"
APPROVED, REJECTED = ClaimStatus.APPROVED, ClaimStatus.REJECTED
NEEDS_REVIEW, INFO = ClaimStatus.NEEDS_REVIEW, ClaimStatus.INFO_REQUESTED


@pytest.fixture
def path(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "SCRYPT_N", 2**4)  # Quick hashes. test_auth.py checks the real one
    file = tmp_path / "test.db"
    # The older functions must never reach the real database from here
    monkeypatch.setattr(database, "DATABASE_FILE", file)
    with closing(sqlite3.connect(file)) as connection:
        connection.executescript(CREATE_TABLES)
    migrate_database(file)
    return file


def employee(path, username, full_name="Asha Rao"):
    register_employee(path, username, full_name, PASSWORD)
    return set_active(path, username, True)


@pytest.fixture
def asha(path):
    return employee(path, "asha")


@pytest.fixture
def ravi(path):
    return employee(path, "ravi", "Ravi Kumar")


@pytest.fixture
def meena(path):
    return create_accountant(path, "meena", "Meena Iyer", PASSWORD)


def travel(receipt_id, amount=900.0, **changes):
    """A local travel bill. The limit is ₹1,500 a day."""
    values = dict(
        id=receipt_id, employee_name="typed name", submitted_on=date(2026, 12, 20),
        vendor=f"Cab {receipt_id}", bill_number=f"B-{receipt_id}", expense_date=date(2026, 12, 18),
        category=Category.LOCAL_TRAVEL, city="Hyderabad", business_purpose="Orion visit",
        line_items=[LineItem(description="Taxi fare", amount=amount, kind=ItemKind.TRAVEL)],
        amount_before_gst=amount, gst_amount=0.0, total_amount=amount)
    return Receipt(**{**values, **changes})


def submit(path, user, receipt=None, file=PNG):
    return submit_receipt(path, user, receipt or travel(f"{user.username}-1"), file)


def outcomes(record):
    return [result.outcome for result in record.claim.results]


def run_sql(path, sql, values=()):
    with closing(sqlite3.connect(path)) as connection, connection:
        return connection.execute(sql, values).fetchall()


# ---------- Ownership ----------

def test_employees_see_only_their_own_claims_and_accountants_see_all(path, asha, ravi, meena):
    first, second = submit(path, asha), submit(path, ravi)
    assert [r.claim.id for r in list_claims(path, asha)] == [first.claim.id]
    assert [r.claim.id for r in list_claims(path, ravi)] == [second.claim.id]
    assert [r.username for r in list_claims(path, meena)] == ["asha", "ravi"]
    assert get_claim(path, meena, first.claim.id).claim.employee_name == "Asha Rao"


# Everything one employee could try on another employee's claim
ATTACKS = {
    "get_claim": lambda p, u, c, v: get_claim(p, u, c),
    "get_original_receipts": lambda p, u, c, v: get_original_receipts(p, u, c),
    "get_receipt_file": lambda p, u, c, v: get_receipt_file(p, u, c, "asha-1"),
    "list_events": lambda p, u, c, v: list_events(p, u, c),
    "correct_receipt": lambda p, u, c, v: correct_receipt(p, u, c, v, travel("asha-1", 1)),
    "remove_receipt": lambda p, u, c, v: remove_receipt(p, u, c, v, "asha-1"),
    "resubmit_claim": lambda p, u, c, v: resubmit_claim(p, u, c, v),
}


@pytest.mark.parametrize("name", ATTACKS)
def test_another_employees_claim_looks_like_it_does_not_exist(path, asha, ravi, meena, name):
    record = submit(path, asha)
    record = decide_claim(path, meena, record.claim.id, record.version, INFO, "Which trip?")
    messages = []
    for claim_id in (record.claim.id, "no-such-claim"):
        with pytest.raises(NotAllowed) as error:
            ATTACKS[name](path, ravi, claim_id, record.version)
        messages.append(str(error.value))
    assert messages[0] == messages[1] == "This claim was not found."
    assert get_claim(path, meena, record.claim.id) == record
    assert get_receipt_file(path, asha, record.claim.id, "asha-1") == ("image/png", PNG)


def test_another_persons_receipt_id_does_not_work_in_your_own_claim(path, asha, ravi):
    submit(path, asha)
    mine = submit(path, ravi)
    for attempt in (
        lambda: get_receipt_file(path, ravi, mine.claim.id, "asha-1"),
        lambda: correct_receipt(path, ravi, mine.claim.id, mine.version, travel("asha-1")),
        lambda: remove_receipt(path, ravi, mine.claim.id, mine.version, "asha-1"),
    ):
        with pytest.raises(NotAllowed, match="receipt was not found"):
            attempt()
    with pytest.raises(AccessError, match="already been saved"):
        submit(path, ravi, travel("asha-1"))


def test_the_name_comes_from_the_account(path, asha):
    record = submit(path, asha, travel("x", employee_name="Ravi Kumar"))
    assert record.claim.employee_name == record.claim.receipts[0].employee_name == "Asha Rao"
    assert record.owner_id == asha.id


# ---------- Roles ----------

ACCOUNTANT_ONLY = {
    "decide_claim": lambda p, u, c, v: decide_claim(p, u, c, v, APPROVED),
    "link_claim": lambda p, u, c, v: link_claim(p, u, c, v, "asha"),
    "find_damaged_claims": lambda p, u, c, v: find_damaged_claims(p, u),
    "change_policy": lambda p, u, c, v: change_policy(p, u, load_default_policy()),
    "export_csv": lambda p, u, c, v: export_csv(p, u),
    "list_finance_head": lambda p, u, c, v: list_finance_head(p, u),
    "list_employees": lambda p, u, c, v: list_employees(p, u),
    "set_employee_active": lambda p, u, c, v: set_employee_active(p, u, "asha", False),
}
EMPLOYEE_ONLY = {
    "submit_receipt": lambda p, u, c, v: submit(p, u, travel("new")),
    "resubmit_claim": lambda p, u, c, v: resubmit_claim(p, u, c, v),
    "count_reads_left": lambda p, u, c, v: count_reads_left(p, u),
    "start_ai_read": lambda p, u, c, v: start_ai_read(p, u, PNG),
}
BOTH = {
    **{name: call for name, call in ATTACKS.items() if name != "resubmit_claim"},
    "list_claims": lambda p, u, c, v: list_claims(p, u),
    "get_policy": lambda p, u, c, v: get_policy(p, u),
}


def refuse(call, path, user, record):
    before = run_sql(path, "SELECT * FROM claims") + run_sql(path, "SELECT * FROM users")
    with pytest.raises(NotAllowed, match="do not have permission"):
        call(path, user, record.claim.id, record.version)
    after = run_sql(path, "SELECT * FROM claims") + run_sql(path, "SELECT * FROM users")
    assert before == after


def test_every_function_is_covered_by_these_lists():
    public = {name for name, item in vars(access).items() if inspect.isfunction(item)
              and item.__module__ == access.__name__ and not name.startswith("_")}
    assert public == {*ACCOUNTANT_ONLY, *EMPLOYEE_ONLY, *BOTH}


@pytest.mark.parametrize("name", ACCOUNTANT_ONLY)
def test_employees_cannot_use_accountant_functions(path, asha, name):
    record = submit(path, asha)
    refuse(ACCOUNTANT_ONLY[name], path, asha, record)
    # Changing the role on the page does not help. The database decides
    refuse(ACCOUNTANT_ONLY[name], path, replace(asha, role=Role.ACCOUNTANT), record)


@pytest.mark.parametrize("name", EMPLOYEE_ONLY)
def test_accountants_cannot_submit_claims(path, asha, meena, name):
    record = submit(path, asha)
    refuse(EMPLOYEE_ONLY[name], path, meena, record)
    refuse(EMPLOYEE_ONLY[name], path, replace(meena, role=Role.EMPLOYEE), record)


@pytest.mark.parametrize("name", [*ACCOUNTANT_ONLY, *EMPLOYEE_ONLY, *BOTH])
def test_accounts_that_are_off_or_missing_can_do_nothing(path, asha, meena, name):
    record = submit(path, asha)
    set_active(path, "asha", False)
    set_active(path, "meena", False)
    call = {**ACCOUNTANT_ONLY, **EMPLOYEE_ONLY, **BOTH}[name]
    for user in (asha, meena, replace(asha, id=999)):
        refuse(call, path, user, record)


def test_accountant_activates_employees_but_not_accountants(path, meena):
    register_employee(path, "asha", "Asha Rao", PASSWORD)
    assert set_employee_active(path, meena, "ASHA", True).active
    assert [user.username for user in list_employees(path, meena)] == ["asha"]
    with pytest.raises(AccessError, match="no employee"):
        set_employee_active(path, meena, "meena", False)
    assert get_policy(path, meena)  # Still active


# ---------- Status and resubmitting ----------

def test_ask_for_info_then_correct_and_resubmit(path, asha, meena):
    record = submit(path, asha)
    claim_id = record.claim.id
    with pytest.raises(AccessError, match="has not asked"):
        resubmit_claim(path, asha, claim_id, record.version)
    with pytest.raises(AccessError, match="what information"):
        decide_claim(path, meena, claim_id, record.version, INFO, "  ")

    decide_claim(path, meena, claim_id, record.version, INFO, "Which client?")
    seen = get_claim(path, asha, claim_id)
    assert seen.claim.status == INFO and seen.claim.finance_note == "Which client?"

    fixed = correct_receipt(path, asha, claim_id, seen.version,
                            travel("asha-1", business_purpose="Orion, client Mehta"))
    assert fixed.claim.status == INFO  # Still theirs until they send it
    assert get_original_receipts(path, meena, claim_id)[0].business_purpose == "Orion visit"

    sent = resubmit_claim(path, asha, claim_id, fixed.version, "Added the client")
    assert sent.claim.status == NEEDS_REVIEW
    done = decide_claim(path, meena, claim_id, sent.version, APPROVED, "Thank you")
    assert done.claim.status == APPROVED
    assert [(e.action, e.comment, e.by) for e in list_events(path, asha, claim_id)] == [
        ("Submitted a receipt", "", "You"),
        ("Info Requested", "Which client?", "Accountant"),
        ("Corrected details", "", "You"),
        ("Resubmitted", "Added the client", "You"),
        ("Approved", "Thank you", "Accountant"),
    ]
    assert list_events(path, meena, claim_id)[0].by == "Asha Rao"


@pytest.mark.parametrize("status", [APPROVED, REJECTED])
def test_employee_cannot_change_a_decided_claim(path, asha, meena, status):
    record = submit(path, asha)
    record = decide_claim(path, meena, record.claim.id, record.version, status)
    for name in ("correct_receipt", "remove_receipt", "resubmit_claim"):
        with pytest.raises(NotAllowed, match="has been decided"):
            ATTACKS[name](path, asha, record.claim.id, record.version)
    # A new receipt starts a second claim, and the decision stays
    second = submit(path, asha, travel("asha-2", 100, expense_date=date(2026, 12, 19)))
    assert second.claim.id != record.claim.id
    assert get_claim(path, meena, record.claim.id).claim.status == status


def test_a_decision_must_be_one_of_the_three(path, asha, meena):
    record = submit(path, asha)
    with pytest.raises(AccessError, match="approve, reject"):
        decide_claim(path, meena, record.claim.id, record.version, NEEDS_REVIEW)


def test_info_requested_stays_when_the_policy_changes(path, asha, meena):
    asked, approved = submit(path, asha), None
    decide_claim(path, meena, asked.claim.id, asked.version, INFO, "Which client?")
    ravi = employee(path, "ravi", "Ravi Kumar")
    approved = submit(path, ravi)
    decide_claim(path, meena, approved.claim.id, approved.version, APPROVED)
    policy = load_default_policy()
    policy.local_travel_per_day = 500
    assert change_policy(path, meena, policy) == ["Ravi Kumar"]
    assert get_claim(path, asha, asked.claim.id).claim.status == INFO
    assert get_claim(path, ravi, approved.claim.id).claim.status == NEEDS_REVIEW
    last = list_events(path, ravi, approved.claim.id)[-1]
    assert (last.action, last.by) == ("Sent back to review", "Automatic check")


# ---------- Correcting and removing ----------

def test_correction_cannot_change_who_when_or_whether_there_was_a_receipt(path, asha):
    record = submit(path, asha)
    changed = correct_receipt(path, asha, record.claim.id, record.version, travel(
        "asha-1", vendor="Right Cabs", employee_name="Ravi Kumar", has_receipt=False,
        submitted_on=date(2020, 1, 1), file_name="other.png")).claim.receipts[0]
    assert changed.vendor == "Right Cabs"
    assert (changed.employee_name, changed.has_receipt) == ("Asha Rao", True)
    assert (changed.submitted_on, changed.file_name) == (date(2026, 12, 20), None)


def test_removing_receipts(path, asha, meena):
    submit(path, asha)
    record = submit(path, asha, travel("asha-2"))
    record = remove_receipt(path, asha, record.claim.id, record.version, "asha-1")
    assert [r.id for r in record.claim.receipts] == ["asha-2"]
    assert run_sql(path, "SELECT receipt_id FROM receipt_files") == [("asha-2",)]
    record = decide_claim(path, meena, record.claim.id, record.version, INFO, "Which client?")
    with pytest.raises(NotAllowed, match="already reviewed"):  # It would erase the comments
        remove_receipt(path, asha, record.claim.id, record.version, "asha-2")
    assert get_claim(path, asha, record.claim.id) == record


def test_removing_the_only_receipt_deletes_a_claim_nobody_reviewed(path, asha):
    record = submit(path, asha)
    assert remove_receipt(path, asha, record.claim.id, record.version, "asha-1") is None
    assert list_claims(path, asha) == []
    assert run_sql(path, "SELECT * FROM receipt_files") == []


# ---------- Receipt files ----------

def test_files_are_checked_by_their_content(path, asha):
    with pytest.raises(AccessError, match="attach"):
        submit(path, asha, file=None)
    with pytest.raises(AccessError, match="JPG, PNG or PDF"):
        submit(path, asha, file=b"<html><script>alert(1)</script>")
    with pytest.raises(AccessError, match="larger than 10 MB"):
        submit(path, asha, file=PNG + b"0" * (10 * 1024 * 1024))
    assert list_claims(path, asha) == []
    for number, (kind, start) in enumerate((("image/jpeg", b"\xff\xd8\xff"),
                                            ("application/pdf", b"%PDF-1.7"))):
        record = submit(path, asha, travel(f"file-{number}"), start + b"made up")
        assert get_receipt_file(path, asha, record.claim.id, f"file-{number}")[0] == kind


def test_small_claim_without_a_receipt_has_no_file(path, asha):
    record = submit(path, asha, travel("small", 100, has_receipt=False), file=None)
    assert get_receipt_file(path, asha, record.claim.id, "small") is None


# ---------- Daily limit for the AI ----------

def test_daily_ai_limit_is_separate_for_each_person_and_day(path, asha, ravi, monkeypatch):
    for used in range(DAILY_AI_READS):
        assert count_reads_left(path, asha) == DAILY_AI_READS - used
        start_ai_read(path, asha, PNG)
    with pytest.raises(AccessError, match="for today"):
        start_ai_read(path, asha, PNG)
    assert count_reads_left(path, asha) == 0
    assert count_reads_left(path, ravi) == DAILY_AI_READS

    class Tomorrow(date):
        @classmethod
        def today(cls):
            return cls(2999, 1, 1)
    monkeypatch.setattr(access, "date", Tomorrow)
    start_ai_read(path, asha, PNG)


def test_uploads_sent_together_cannot_pass_the_daily_limit(path, asha):
    def read(_):
        try:
            start_ai_read(path, asha, PNG)
            return True
        except AccessError:
            return False
    with ThreadPoolExecutor(6) as pool:
        assert sum(pool.map(read, range(DAILY_AI_READS + 8))) == DAILY_AI_READS


def test_a_file_of_the_wrong_type_is_not_counted(path, asha):
    with pytest.raises(AccessError, match="JPG, PNG or PDF"):
        start_ai_read(path, asha, b"MZ not a receipt")
    assert count_reads_left(path, asha) == DAILY_AI_READS


# ---------- Limits and duplicates ----------

def test_employees_with_the_same_name_have_separate_limits(path, asha, meena):
    other = employee(path, "asha.r", "Asha Rao")
    assert outcomes(submit(path, asha)) == [Outcome.WITHIN_POLICY]
    assert outcomes(submit(path, other)) == [Outcome.WITHIN_POLICY]  # Not added together
    second = submit(path, asha, travel("asha-2"))  # ₹1,800 for one person on one day
    assert outcomes(second) == [Outcome.WITHIN_POLICY, Outcome.OVER_LIMIT]
    assert len(list_claims(path, meena)) == 2


def test_same_name_has_separate_monthly_caps_without_receipts(path, asha):
    other = employee(path, "asha.r", "Asha Rao")
    policy_cap = int(load_default_policy().no_receipt_monthly_cap // 200)
    for user in (asha, other):
        for day in range(1, policy_cap + 2):
            record = submit(path, user, travel(f"{user.username}-{day}", 200, has_receipt=False,
                                               expense_date=date(2026, 12, day)), file=None)
        assert outcomes(record) == [Outcome.WITHIN_POLICY] * policy_cap + [Outcome.OVER_LIMIT]


def test_duplicates_are_found_across_employees_without_showing_names(path, asha, ravi, meena):
    bill = dict(vendor="City Cabs", bill_number="215")
    submit(path, asha, travel("a", **bill))
    copy = submit(path, ravi, travel("b", **bill))
    assert outcomes(copy) == [Outcome.POSSIBLE_DUPLICATE]
    assert copy.claim.results[0].reason == DUPLICATE_REASON
    for text in (str(copy), str(list_claims(path, ravi)), str(list_events(path, ravi, copy.claim.id))):
        assert "Asha" not in text
    assert "claimed by Asha Rao" in get_claim(path, meena, copy.claim.id).claim.results[0].reason


def test_first_person_to_submit_keeps_the_bill_on_the_same_day(path, asha, ravi, meena):
    bill = dict(vendor="City Cabs", bill_number="215")
    submit(path, asha)  # Asha's claim is older, but Ravi submits the bill first
    first = submit(path, ravi, travel("b", **bill))
    decide_claim(path, meena, first.claim.id, first.version, APPROVED)
    late = submit(path, asha, travel("a", **bill, expense_date=date(2026, 12, 18)))
    assert outcomes(late)[-1] == Outcome.POSSIBLE_DUPLICATE
    assert get_claim(path, ravi, first.claim.id).claim.status == APPROVED


def test_results_and_csv_match_the_original_rules(path, meena):
    receipts = load_fake_receipts()
    names = dict.fromkeys(receipt.employee_name for receipt in receipts)
    users = {name: employee(path, f"user{i}", name) for i, name in enumerate(names)}
    for receipt in receipts:
        submit(path, users[receipt.employee_name], receipt)
    saved = [r for record in list_claims(path, meena) for r in record.claim.results]
    expected = check_claims(receipts, load_default_policy())
    order = lambda r: (r.receipt_id, r.line_index is None, r.line_index)  # noqa: E731
    assert sorted(saved, key=order) == sorted(expected, key=order)
    claims = [record.claim for record in list_claims(path, meena)]
    assert export_csv(path, meena) == create_csv(claims)
    assert export_csv(path, meena, "1999-01") == create_csv([])


def test_the_ai_is_not_asked_about_owners():
    assert "owner_id" not in extractor.GeminiAnswer.model_fields
    assert "owner_id" not in Receipt.model_fields


# ---------- Two people at the same time ----------

def test_old_copy_cannot_overwrite_a_newer_one(path, asha, meena):
    old = submit(path, asha)
    correct_receipt(path, asha, old.claim.id, old.version, travel("asha-1", 1200))
    with pytest.raises(ConflictError, match="reload"):
        decide_claim(path, meena, old.claim.id, old.version, APPROVED)
    with pytest.raises(ConflictError):
        correct_receipt(path, asha, old.claim.id, old.version, travel("asha-1", 5))
    with pytest.raises(ConflictError):
        remove_receipt(path, asha, old.claim.id, old.version, "asha-1")
    saved = get_claim(path, meena, old.claim.id).claim
    assert saved.status == NEEDS_REVIEW and saved.receipts[0].total_amount == 1200


def test_accountant_must_reload_when_new_results_arrive(path, asha, ravi, meena):
    """Another employee's change can affect this claim's results too."""
    bill = dict(vendor="City Cabs", bill_number="215")
    first = submit(path, asha, travel("a", **bill))
    copy = submit(path, ravi, travel("b", **bill))
    remove_receipt(path, asha, first.claim.id, first.version, "a")
    with pytest.raises(ConflictError):
        decide_claim(path, meena, copy.claim.id, copy.version, REJECTED)


def test_only_one_of_two_simultaneous_decisions_is_saved(path, asha, meena):
    second = create_accountant(path, "kiran", "Kiran Das", PASSWORD)
    record = submit(path, asha)

    def decide(choice):
        try:
            decide_claim(path, choice[0], record.claim.id, record.version, choice[1])
            return "saved"
        except ConflictError:
            return "conflict"
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(decide, [(meena, APPROVED), (second, REJECTED)]))
    assert sorted(answers) == ["conflict", "saved"]
    assert len(list_events(path, meena, record.claim.id)) == 2


def test_older_copy_of_the_policy_cannot_overwrite_a_newer_one(path, meena):
    seen = get_policy(path, meena)
    first = seen.model_copy(update={"laundry_per_day": 111})
    change_policy(path, meena, first, expected=seen)
    with pytest.raises(ConflictError, match="reload"):
        change_policy(path, meena, seen.model_copy(update={"laundry_per_day": 222}), expected=seen)
    assert get_policy(path, meena) == first


def test_simultaneous_uploads_are_all_kept_in_one_claim(path, asha):
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda n: submit(path, asha, travel(f"r{n}")), range(6)))
    records = list_claims(path, asha)
    assert len(records) == 1 and len(records[0].claim.receipts) == 6


def test_a_failure_part_way_saves_nothing(path, asha, monkeypatch):
    def fail(*args):
        raise RuntimeError("stopped")
    monkeypatch.setattr(access, "_audit", fail)
    with pytest.raises(RuntimeError):
        submit(path, asha)
    for table in ("claims", "original_receipts", "receipt_files", "claim_events"):
        assert run_sql(path, f"SELECT * FROM {table}") == []


# ---------- Claims from before accounts existed ----------

@pytest.fixture
def old_claim(path):
    save_claim(Claim(id="OLD", employee_name="Asha Rao", month="2026-12",
                     receipts=[travel("old-1", employee_name="Asha Rao")]))
    return "OLD"


def test_old_claim_is_hidden_from_employees_until_linked(path, asha, ravi, meena, old_claim):
    assert list_claims(path, asha) == []  # Having the same name is not enough
    with pytest.raises(NotAllowed, match="not found"):
        get_claim(path, asha, old_claim)
    record = get_claim(path, meena, old_claim)
    assert record.owner_id is None and record.claim.employee_name == "Asha Rao"

    with pytest.raises(AccessError, match="no employee"):
        link_claim(path, meena, old_claim, record.version, "meena")
    linked = link_claim(path, meena, old_claim, record.version, "asha")
    assert linked.claim.receipts == record.claim.receipts
    assert [r.claim.id for r in list_claims(path, asha)] == ["OLD"]
    assert list_claims(path, ravi) == []
    with pytest.raises(AccessError, match="already belongs"):
        link_claim(path, meena, old_claim, get_claim(path, meena, old_claim).version, "ravi")


def test_new_receipt_never_joins_an_old_claim_with_the_same_name(path, asha, old_claim):
    assert submit(path, asha).claim.id != old_claim


def test_damaged_claim_is_reported_only_to_accountants(path, asha, meena):
    record = submit(path, asha)
    run_sql(path, "UPDATE claims SET data = '{}'")
    assert list_claims(path, asha) == list_claims(path, meena) == []
    assert find_damaged_claims(path, meena) == [record.claim.id]


def test_database_that_is_not_upgraded_is_refused(tmp_path, path, asha):
    old = tmp_path / "old.db"
    run_sql(old, "CREATE TABLE claims (id TEXT, data TEXT)")
    before = old.read_bytes()
    with pytest.raises(StorageError, match="not been upgraded"):
        list_claims(old, asha)
    assert old.read_bytes() == before
