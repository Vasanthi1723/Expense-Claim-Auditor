"""Screen tests. Gemini is faked and each test uses its own temporary database."""

import io
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from core import database
from core.database import (
    get_claim_by_id, load_claims, load_fake_receipts, load_original_receipts, load_policy,
)
from core.extractor import ExtractionError
from core.migrations import create_database
from core.models import Category, ClaimStatus, ItemKind, Outcome
from views import upload
from views.dashboard import find_waiting_claims
from views.policy import find_rule_problem
from views.receipt import lines_to_table, table_to_lines
from views.reports import summarise
from views.shared import audit_all_claims, field_label, plain
from views.upload import add_to_claim, find_missing_details

APP_FILE = str(Path(__file__).parent.parent / "app.py")


@pytest.fixture(autouse=True)
def temporary_database(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "DATABASE_FILE", tmp_path / "test.db")
    return tmp_path / "test.db"


def fake(number, **changes):
    """One of the 12 fake receipts. R04 is number 4."""
    return load_fake_receipts()[number - 1].model_copy(update=changes)


def save(*receipts):
    for receipt in receipts:
        add_to_claim(receipt)
    audit_all_claims()


def screen(module, function, **state):
    app = AppTest.from_string(f"from views.shared import show_message\n"
                              f"from views.{module} import {function}\n"
                              f"show_message()\n{function}()", default_timeout=20)
    for name, value in state.items():
        app.session_state[name] = value
    app.run()
    assert not app.exception
    return app


def click(app, label):
    next(button for button in app.button if button.label == label).click().run()
    assert not app.exception
    return app


def box(elements, label):
    return next(element for element in elements if element.label == label)


def texts(elements):
    return " | ".join(str(element.value) for element in elements)


# ---------- Upload ----------

@pytest.fixture
def uploaded_file(monkeypatch):
    file = io.BytesIO(b"%PDF-1.7 test")
    file.name = "bill.pdf"
    monkeypatch.setattr(upload.st, "file_uploader", lambda *args, **options: file)


def test_whole_app_opens(monkeypatch, tmp_path):
    create_database(tmp_path / "new.db")
    monkeypatch.setenv("EXPENSE_DATABASE", str(tmp_path / "new.db"))
    app = AppTest.from_file(APP_FILE, default_timeout=20).run()
    assert not app.exception
    assert app.title[0].value == "Expense Claim Auditor"
    assert box(app.button, "Sign in")  # Nothing is shown before signing in
    assert not app.metric and not app.error


def test_button_is_disabled_until_the_form_is_complete():
    app = screen("upload", "show_upload")
    assert box(app.button, "Read receipt").disabled


def read_a_receipt(monkeypatch, receipt):
    calls = []

    def fake_extract(file, name, note, submitted_on):
        calls.append((name, note))
        return receipt
    monkeypatch.setattr(upload, "extract_receipt", fake_extract)
    app = screen("upload", "show_upload")
    box(app.text_input, "Employee name").input("Asha Rao").run()
    box(app.text_input, "Purpose of the expense").input("Orion visit").run()
    return click(app, "Read receipt"), calls


def test_receipt_is_saved_once_even_after_refreshes(monkeypatch, uploaded_file):
    app, calls = read_a_receipt(monkeypatch, fake(4))
    assert app.title[0].value == "Check the details"
    app.run()
    app.run()
    assert calls == [("Asha Rao", "Orion visit")]
    claims = load_claims()
    assert [r.id for r in claims[0].receipts] == ["R04"] and len(claims) == 1
    assert claims[0].results  # Already audited, so finance can see it


def test_typed_purpose_is_used_only_if_none_was_read(monkeypatch, uploaded_file):
    read_a_receipt(monkeypatch, fake(4, business_purpose=None))
    assert load_claims()[0].receipts[0].business_purpose == "Orion visit"


def test_extraction_error_is_shown_and_nothing_is_saved(monkeypatch, uploaded_file):
    def fail(*args):
        raise ExtractionError("This receipt is too blurry to read.")
    monkeypatch.setattr(upload, "extract_receipt", fail)
    app = screen("upload", "show_upload")
    box(app.text_input, "Employee name").input("Asha Rao").run()
    click(app, "Read receipt")
    assert "too blurry" in texts(app.error)
    assert load_claims() == []
    assert not box(app.button, "Read receipt").disabled  # They can try again


def test_one_claim_for_each_employee_and_month():
    save(fake(3), fake(4, employee_name=" asha  RAO "), fake(7),
         fake(8, submitted_on=date(2027, 1, 5)))
    assert [(c.employee_name, c.month, len(c.receipts)) for c in load_claims()] == [
        ("Asha Rao", "2026-12", 2), ("Meena Iyer", "2026-12", 1), ("Vikram Singh", "2027-01", 1)]


# ---------- Checking and correcting ----------

def open_receipt(receipt):
    save(receipt)
    claim = next(c for c in load_claims() if receipt.id in [r.id for r in c.receipts])
    return screen("upload", "show_upload", open_receipt=(claim.id, receipt.id)), claim.id


@pytest.mark.parametrize("number", range(1, 13))
def test_saving_without_changes_keeps_every_value(number):
    receipt = fake(number)
    app, claim_id = open_receipt(receipt)
    click(app, "Save and check policy")
    assert get_claim_by_id(claim_id).receipts == [receipt]
    assert "Audit results" in texts(app.header)


def test_correction_is_saved_and_original_is_kept():
    app, claim_id = open_receipt(fake(4))
    box(app.number_input, "Total (₹)").set_value(700.0)
    click(app, "Save and check policy")
    assert get_claim_by_id(claim_id).receipts[0].total_amount == 700
    assert load_original_receipts(claim_id)[0].total_amount == 640


def test_warning_stays_until_the_user_ticks_it():
    app, claim_id = open_receipt(fake(3, unreadable_fields=["line_items"]))
    assert "line items could not be read" in texts(app.warning)
    click(app, "Save and check policy")
    saved = get_claim_by_id(claim_id)
    assert saved.receipts[0].unreadable_fields == ["line_items"]
    assert saved.results[0].outcome == Outcome.NEEDS_INFO

    box(app.checkbox, "I have checked: Line items").check().run()
    click(app, "Save and check policy")
    saved = get_claim_by_id(claim_id)
    assert saved.receipts[0].unreadable_fields == []
    assert saved.results[0].outcome == Outcome.WITHIN_POLICY


def test_filling_a_value_does_not_clear_its_warning():
    app, claim_id = open_receipt(fake(9))
    box(app.number_input, "Total (₹)").set_value(150.0)
    click(app, "Save and check policy")
    assert "total_amount" in get_claim_by_id(claim_id).receipts[0].unreadable_fields


def test_line_items_table():
    items = fake(6).line_items
    assert table_to_lines(lines_to_table(items)) == items
    table = pd.DataFrame({"Description": ["Tea", None, None], "Amount": [None, 20, None],
                          "Kind": ["Food", None, None]})
    assert [(x.description, x.amount, x.kind) for x in table_to_lines(table)] == [
        ("Tea", None, ItemKind.FOOD), ("", 20, ItemKind.OTHER)]
    assert table_to_lines(lines_to_table([])) == []


def test_remove_receipt():
    app, _ = open_receipt(fake(4))
    click(app, "Yes, remove it")
    assert load_claims() == []
    assert app.title[0].value == "Upload a receipt"


# ---------- Auditing all claims together ----------

def test_duplicate_is_found_across_employees():
    save(fake(4), fake(5, employee_name="Meena Iyer"))
    assert load_claims()[1].results[0].outcome == Outcome.POSSIBLE_DUPLICATE


def test_daily_cap_uses_receipts_uploaded_separately():
    save(fake(3))
    save(fake(4))
    assert [r.outcome for r in load_claims()[0].results] == [
        Outcome.WITHIN_POLICY, Outcome.OVER_LIMIT]


def test_changed_audit_sends_a_decided_claim_back():
    save(fake(3), fake(7))
    for claim in load_claims():
        claim.status = ClaimStatus.APPROVED
        database.update_claim(claim.id, claim)
    assert audit_all_claims() == []  # Nothing changed
    policy = load_policy()
    policy.meals_per_day.tier_1 = 100
    database.save_policy(policy)
    assert audit_all_claims() == ["Asha Rao"]
    assert [c.status for c in load_claims()] == [ClaimStatus.NEEDS_REVIEW, ClaimStatus.APPROVED]


# ---------- Finance review ----------

@pytest.mark.parametrize("label, status", [
    ("Approve", ClaimStatus.APPROVED), ("Reject", ClaimStatus.REJECTED),
    ("Ask for info", ClaimStatus.NEEDS_REVIEW)])
def test_finance_decision_and_note_are_saved(label, status):
    save(fake(4))
    app = screen("review", "show_review")
    app.text_area[0].input("దయచేసి బిల్లు పంపండి")
    click(app, label)
    claim = load_claims()[0]
    assert (claim.status, claim.finance_note) == (status, "దయచేసి బిల్లు పంపండి")
    assert "Decision saved" in texts(app.success)


def test_review_shows_results_corrections_and_all_outcomes():
    save(*load_fake_receipts())
    app = screen("review", "show_review")
    page = texts(app.markdown)
    for outcome in Outcome:
        assert outcome.value in page
    claim = load_claims()[0]
    claim.receipts[0].vendor = "Corrected name"
    database.update_claim(claim.id, claim)
    app.run()
    assert "Corrected by a person: Vendor" in texts(app.caption)


def test_finance_head_notice():
    save(fake(3, total_amount=26000, line_items=[], amount_before_gst=None, gst_amount=None))
    assert "finance head" in texts(screen("review", "show_review").warning)


def test_empty_screens():
    assert "no claims yet" in texts(screen("review", "show_review").info)
    assert "no claims" in texts(screen("reports", "show_reports").info)


# ---------- Policy ----------

def test_changing_a_limit_checks_all_claims_again():
    save(fake(3))
    app = screen("policy", "show_policy")
    app.number_input(key="meals_per_day-tier_1").set_value(400.0)
    click(app, "Save and check all claims")
    assert load_policy().meals_per_day.tier_1 == 400
    assert load_claims()[0].results[0].outcome == Outcome.OVER_LIMIT


def test_saving_the_policy_unchanged_keeps_every_value():
    before = load_policy()
    click(screen("policy", "show_policy"), "Save and check all claims")
    assert load_policy() == before


def test_add_and_delete_a_rule():
    save(fake(7))
    app = screen("policy", "show_policy")
    box(app.text_input, "Rule name").input("Large cab bills")
    box(app.selectbox, "Category").select(Category.LOCAL_TRAVEL)
    box(app.text_input, "Value").input("500")
    click(app, "Add rule and check all claims")
    assert load_claims()[0].results[0].reason == "Large cab bills"
    click(app, "Delete rule")
    assert load_policy().custom_rules == []
    assert load_claims()[0].results[0].outcome == Outcome.WITHIN_POLICY


def test_wrong_rule_is_not_saved():
    app = screen("policy", "show_policy")
    box(app.text_input, "Rule name").input("Bad rule")
    box(app.text_input, "Value").input("lots")
    click(app, "Add rule and check all claims")
    assert "Enter a number" in texts(app.error)
    assert load_policy().custom_rules == []


@pytest.mark.parametrize("field, operator, value, is_ok", [
    ("total_amount", ">", "1,500", True), ("total_amount", ">", "", False),
    ("vendor", ">", "A", False), ("vendor", "=", "A", True), ("vendor", "is missing", "", True),
    ("expense_date", "<", "2026-12-31", True), ("expense_date", "<", "31/12/2026", False),
])
def test_rule_checks(field, operator, value, is_ok):
    assert (find_rule_problem(field, operator, value) is None) == is_ok


def test_starting_policy_can_be_restored():
    app = screen("policy", "show_policy")
    app.number_input(key="laundry_per_day").set_value(50.0)
    click(app, "Save and check all claims")
    click(app, "Yes, use the starting policy")
    assert load_policy() == database.load_default_policy()
    assert app.number_input(key="laundry_per_day").value == 400


# ---------- Reports ----------

def test_claimed_and_approved_are_separate():
    save(fake(3), fake(4), fake(7))
    first = load_claims()[0]
    first.status = ClaimStatus.APPROVED
    database.update_claim(first.id, first)
    summary = summarise(load_claims())
    assert summary["Claimed"].tolist() == [1160, 650]
    assert summary["Approved"].tolist() == [1000, 0]
    app = screen("reports", "show_reports")
    assert [m.value for m in app.metric] == ["₹1,810.00", "₹1,000.00"]


# ---------- Errors and text ----------

def test_database_error_is_shown_not_crashed(temporary_database, monkeypatch):
    temporary_database.write_bytes(b"This is not a database. " * 100)
    monkeypatch.setenv("EXPENSE_DATABASE", str(temporary_database))
    app = AppTest.from_file(APP_FILE, default_timeout=20)
    app.session_state["open_receipt"] = ("C1", "R1")
    app.run()
    assert not app.exception
    assert "could not be used" in texts(app.error)


def test_receipt_text_cannot_change_the_page_formatting():
    assert plain("**Bold** $5 :red[x]") == r"\*\*Bold\*\* \$5 \:red\[x\]"
    assert field_label("company_gstin") == "Company GSTIN"
    assert field_label("amount_before_gst") == "Amount before GST"


def test_kinds_that_are_not_paid_can_be_changed():
    save(fake(6))
    app = screen("policy", "show_policy")
    app.multiselect(key="not_reimbursable_kinds").set_value([ItemKind.TOBACCO])
    click(app, "Save and check all claims")
    assert load_policy().not_reimbursable_kinds == [ItemKind.TOBACCO]
    click(app, "Yes, use the starting policy")
    assert load_policy() == database.load_default_policy()


def test_ask_for_info_keeps_the_stored_status():
    save(fake(4))
    app = screen("review", "show_review")
    assert "Needs review" not in [button.label for button in app.button]
    click(app, "Ask for info")
    assert "waiting for information" in texts(app.success)
    assert load_claims()[0].status.value == "Needs Review"


# ---------- Claims without a receipt ----------

def enter_small_claim(amount=120.0, category=Category.LOCAL_TRAVEL, city="Hyderabad",
                      purpose="Orion visit", day=None):
    app = screen("upload", "show_upload")
    app.text_input(key="small-name").input("Asha Rao")
    if amount is not None:
        app.number_input(key="small-amount").set_value(amount)
    app.date_input(key="small-date").set_value(day or date.today())
    app.selectbox(key="small-category").select(category)
    app.text_input(key="small-city").input(city)
    app.text_input(key="small-purpose").input(purpose)
    return click(app, "Save small claim")


def test_small_claim_is_saved_once_and_checked():
    app = enter_small_claim()
    app.run()
    claims = load_claims()
    assert len(claims) == 1 and len(claims[0].receipts) == 1
    receipt = claims[0].receipts[0]
    assert (receipt.has_receipt, receipt.total_amount, receipt.category) == (
        False, 120, Category.LOCAL_TRAVEL)
    result = claims[0].results[0]
    assert (result.outcome, result.policy_ref) == (Outcome.WITHIN_POLICY, "P2")
    assert "Audit results" in texts(app.header)
    assert not app.warning  # No vendor is needed


@pytest.mark.parametrize("amount, outcome", [
    (200.0, Outcome.WITHIN_POLICY), (200.5, Outcome.NEEDS_INFO)])
def test_small_claim_limit(amount, outcome):
    enter_small_claim(amount)
    assert load_claims()[0].results[0].outcome == outcome


def test_small_claims_share_the_monthly_cap():
    for _ in range(5):
        enter_small_claim(200.0)
    enter_small_claim(50.0)
    results = load_claims()[0].results
    assert [r.outcome for r in results] == [Outcome.WITHIN_POLICY] * 5 + [Outcome.OVER_LIMIT]
    assert results[-1].policy_ref == "P2" and results[-1].allowed_amount == 0


@pytest.mark.parametrize("change, message", [
    ({"amount": None}, "amount"), ({"amount": 0.0}, "amount"), ({"city": ""}, "city"),
    ({"purpose": " "}, "purpose")])
def test_incomplete_small_claim_is_not_saved(change, message):
    app = enter_small_claim(**change)
    assert message in texts(app.error)
    assert load_claims() == []


def test_city_is_only_needed_when_a_limit_uses_it():
    today = date.today()
    assert find_missing_details("A", 50, today, Category.LAUNDRY, "", "Trip") == []
    assert find_missing_details("A", 50, today, Category.MEAL, "", "Trip") == ["city"]


# ---------- Dashboard ----------

def test_dashboard_figures():
    save(*load_fake_receipts())
    first = load_claims()[0]
    first.status = ClaimStatus.APPROVED
    database.update_claim(first.id, first)
    app = screen("dashboard", "show_dashboard")
    figures = {metric.label.split(": ")[-1]: metric.value for metric in app.metric}
    # Vikram has 4 flagged lines and Meena has 2. Asha's claim is already decided.
    assert figures == {"Waiting": "2", "Flagged lines": "6",
                       "Claimed": "₹33,100.00", "Approved": "₹11,200.00"}


def test_dashboard_lists_waiting_claims_with_most_problems_first():
    save(*load_fake_receipts())
    waiting = find_waiting_claims(load_claims())
    assert [claim.employee_name for claim in waiting] == ["Vikram Singh", "Asha Rao", "Meena Iyer"]


def test_dashboard_without_claims_and_when_all_are_decided():
    app = screen("dashboard", "show_dashboard")
    assert "no claims yet" in texts(app.info)
    assert box(app.button, "Upload receipt")
    save(fake(3))
    claim = load_claims()[0]
    claim.status = ClaimStatus.REJECTED
    database.update_claim(claim.id, claim)
    assert "Every claim has been decided" in texts(screen("dashboard", "show_dashboard").success)
