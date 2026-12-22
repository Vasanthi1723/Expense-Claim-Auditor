"""Tests for the accountant pages. The AI is never called, and every test has its own database."""

import ast
import sqlite3
from contextlib import closing
from datetime import date

import pytest
# These fixtures and helpers are shared. The first line has the fixtures
from test_employee import asha, meena, path, portal, ravi, real_switch_page  # noqa: F401
from test_employee import PNG, PROJECT, box, click, everything, page, sign_in, travel

from core import database
from core.access import (
    IncompleteClaimError, change_policy, decide_claim, export_csv, get_claim, get_policy,
    list_claims, list_events, list_finance_head, resubmit_claim, submit_receipt,
)
from core.auth import list_users, register_employee, set_active
from core.models import Claim, ClaimStatus, ItemKind, LineItem

PASSWORD = "Test-only river lamp 47"
APPROVED, REJECTED = ClaimStatus.APPROVED, ClaimStatus.REJECTED
NEEDS_REVIEW, INFO = ClaimStatus.NEEDS_REVIEW, ClaimStatus.INFO_REQUESTED


def review(path, user, **state):
    return page(path, user, "accountant_review", "show_review", **state)


def opened(path, user, record):
    return review(path, user, open_claim=(record.claim.id, record.version))


def manage(path, user, name):
    return page(path, user, "accountant_manage", name)


@pytest.fixture
def incomplete(path, asha):
    """A claim whose line items nobody has confirmed."""
    return submit_receipt(path, asha, travel("a1", unreadable_fields=["line_items"]), PNG)


@pytest.fixture
def old_claim(path):
    """A claim saved before accounts existed."""
    receipt = travel("old-1", employee_name="Asha Rao")
    claim = Claim(id="OLD", employee_name="Asha Rao", month="2026-11", receipts=[receipt])
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("INSERT INTO claims (id, data) VALUES ('OLD', ?)",
                           (claim.model_dump_json(),))
        database.keep_original_receipts(connection, claim)
    return "OLD"


# ---------- Dashboard ----------

def test_dashboard_covers_every_employee(path, asha, ravi, meena, old_claim):
    first = submit_receipt(path, asha, travel("a1"), PNG)
    submit_receipt(path, ravi, travel("r1"), PNG)
    decide_claim(path, meena, first.claim.id, first.version, APPROVED)
    register_employee(path, "new", "New Person", PASSWORD)
    app = page(path, meena, "accountant_dashboard", "show_dashboard", employees_page="employees",
               review_page="review")
    figures = {metric.label.split(": ")[-1]: metric.value for metric in app.metric}
    assert figures == {"Total claims": "3", "Pending review": "2", "Approved": "1",
                       "Rejected": "0", "Info requested": "0", "Total claimed": "₹1,920.00"}
    text = everything(app)
    assert "₹640.00 to be paid" in text
    assert "**1** employee account(s) not active" in text and "**1** older claim(s)" in text
    assert "Ravi Kumar \\(ravi\\)" in text
    click(app, "Review")
    assert app.session_state["went_to"] == "review" and "open_claim" in app.session_state


def test_finance_head_warning_is_separate_for_people_with_the_same_name(path, asha, meena):
    register_employee(path, "asha.r", "Asha Rao", PASSWORD)
    other = set_active(path, "asha.r", True)
    big = dict(total_amount=20000, amount_before_gst=20000, line_items=[
        LineItem(description="Taxi fare", amount=20000, kind=ItemKind.TRAVEL)])
    submit_receipt(path, asha, travel("a1", **big), PNG)
    submit_receipt(path, other, travel("b1", **big), PNG)
    assert list_finance_head(path, meena) == []  # ₹20,000 each. Together it would be too much
    submit_receipt(path, other, travel("b2", **big), PNG)
    assert list_finance_head(path, meena) == [("Asha Rao (asha.r)", f"{date.today():%Y-%m}")]


# ---------- Finding and reading claims ----------

def test_list_can_be_filtered_and_searched(path, asha, ravi, meena, old_claim):
    first = submit_receipt(path, asha, travel("a1"), PNG)
    submit_receipt(path, ravi, travel("r1"), PNG)
    decide_claim(path, meena, first.claim.id, first.version, REJECTED, "Personal")
    app = review(path, meena)

    def shown():
        return sum(button.label == "Review" for button in app.button)
    assert shown() == 2  # Ravi's claim and the older one
    for choice, count in (("Rejected", 1), ("Approved", 0), ("Info Requested", 0),
                          ("Older claims without an account", 1), ("All claims", 3)):
        box(app.selectbox, "Show").set_value(choice).run()
        assert shown() == count, choice
    box(app.text_input, "Employee name or username").input("RAVI").run()
    assert shown() == 1 and "Asha" not in everything(app)


def test_claim_shows_employee_details_image_and_results(path, asha, meena):
    record = submit_receipt(path, asha, travel("a1", employee_note="Client *Mehta*",
                                               approval_reference="AP-7"), PNG)
    app = opened(path, meena, record)
    text = everything(app)
    for expected in ("Asha Rao · asha · active", "Cab a1", "AP\\-7", "Local travel", "Hyderabad",
                     "Client \\*Mehta\\*", "Within policy", "₹640.00", "Submitted a receipt"):
        assert expected in text, expected
    assert len(app.get("imgs")) == 1
    assert list(app.dataframe[0].value["Description"]) == ["Taxi fare"]


def test_correcting_a_receipt_shows_what_changed(path, asha, meena):
    record = submit_receipt(path, asha, travel("a1"), PNG)
    app = click(opened(path, meena, record), "Correct details")
    box(app.text_input, "Vendor").input("Right Cabs")
    click(app, "Save and check policy")
    assert "Corrected by a person: Vendor" in everything(app)
    assert list_events(path, meena, record.claim.id)[-1].by == "You"
    assert get_claim(path, asha, record.claim.id).claim.receipts[0].vendor == "Right Cabs"


# ---------- Decisions ----------

@pytest.mark.parametrize("label, status", [("Approve", APPROVED), ("Reject", REJECTED),
                                           ("Ask for info", INFO)])
def test_each_decision_is_saved_with_its_comment(path, asha, meena, label, status):
    record = submit_receipt(path, asha, travel("a1"), PNG)
    app = opened(path, meena, record)
    box(app.text_area, "Comment for the employee").input("  Please note this ")
    click(app, label)
    assert "Decision saved" in everything(app) and "open_claim" not in app.session_state
    seen = get_claim(path, asha, record.claim.id).claim
    assert (seen.status, seen.finance_note) == (status, "Please note this")
    event = list_events(path, asha, record.claim.id)[-1]
    assert (event.action, event.comment) == (status.value, "Please note this")


def test_asking_for_info_needs_a_comment(path, asha, meena):
    record = submit_receipt(path, asha, travel("a1"), PNG)
    app = click(opened(path, meena, record), "Ask for info")
    assert "what information" in everything(app)
    assert get_claim(path, meena, record.claim.id) == record


def test_every_comment_stays_in_the_history(path, asha, meena):
    record = submit_receipt(path, asha, travel("a1"), PNG)
    for question, answer in (("Which client?", "Mehta"), ("Which project?", "Orion")):
        record = decide_claim(path, meena, record.claim.id, record.version, INFO, question)
        record = resubmit_claim(path, asha, record.claim.id, record.version, answer)
    record = decide_claim(path, meena, record.claim.id, record.version, APPROVED, "Thank you")
    text = everything(opened(path, meena, record))
    for comment in ("Which client?", "Mehta", "Which project?", "Orion", "Thank you"):
        assert comment in text


def test_decision_on_an_old_copy_is_not_saved(path, asha, meena):
    record = submit_receipt(path, asha, travel("a1"), PNG)
    app = opened(path, meena, record)
    submit_receipt(path, asha, travel("a2"), PNG)  # The employee adds another bill
    click(app, "Approve")
    assert "updated while you had it open" in everything(app)
    assert get_claim(path, meena, record.claim.id).claim.status == NEEDS_REVIEW


# ---------- Warning before approving incomplete claims ----------

def test_backend_refuses_to_approve_incomplete_lines_without_confirmation(path, meena, incomplete):
    with pytest.raises(IncompleteClaimError) as error:
        decide_claim(path, meena, incomplete.claim.id, incomplete.version, APPROVED)
    assert any("line items" in problem for problem in error.value.problems)
    assert get_claim(path, meena, incomplete.claim.id) == incomplete


@pytest.mark.parametrize("changes, problem", [
    (dict(vendor=None), "no vendor name"),
    (dict(total_amount=None, amount_before_gst=None, line_items=[]), "total amount"),
    (dict(line_items=[LineItem(description="Snack box?", amount=640, kind=ItemKind.OTHER)]),
     "Choose its kind"),
    (dict(unreadable_fields=["city"]), "city"),  # No rule needs it, but nobody checked it
])
def test_what_counts_as_incomplete(path, asha, meena, changes, problem):
    record = submit_receipt(path, asha, travel("a1", **changes), PNG)
    with pytest.raises(IncompleteClaimError) as error:
        decide_claim(path, meena, record.claim.id, record.version, APPROVED)
    assert problem in " ".join(error.value.problems)


def test_complete_claims_and_other_decisions_need_no_confirmation(path, ravi, meena, incomplete):
    record = submit_receipt(path, ravi, travel("r1"), PNG)
    assert decide_claim(path, meena, record.claim.id, record.version, APPROVED)
    assert decide_claim(path, meena, incomplete.claim.id, incomplete.version, REJECTED)


def test_warning_then_go_back_then_approve_anyway(path, meena, incomplete):
    app = opened(path, meena, incomplete)
    box(app.text_area, "Comment for the employee").input("Checked by phone")
    click(app, "Approve")
    text = everything(app)
    assert "Approve an incomplete claim?" in text and "line items" in text
    assert "the employee is paid ₹0.00" in text
    assert get_claim(path, meena, incomplete.claim.id).claim.status == NEEDS_REVIEW

    click(app, "Go back")
    assert "Approve an incomplete claim?" not in everything(app)
    box(app.text_area, "Comment for the employee").input("Checked by phone")
    click(click(app, "Approve"), "Approve anyway")
    claim = get_claim(path, meena, incomplete.claim.id).claim
    assert (claim.status, claim.finance_note) == (APPROVED, "Checked by phone")
    assert list_events(path, meena, claim.id)[-1].action == "Approved with incomplete lines"


def test_confirmation_does_not_carry_over_to_another_version(path, asha, meena, incomplete):
    app = click(opened(path, meena, incomplete), "Approve")
    submit_receipt(path, asha, travel("a2", vendor=None), PNG)
    click(app, "Approve anyway")
    assert "updated while you had it open" in everything(app)
    click(app, "Load the latest version")
    assert "Approve an incomplete claim?" not in everything(app)
    assert get_claim(path, meena, incomplete.claim.id).claim.status == NEEDS_REVIEW


# ---------- Older claims ----------

def test_linking_needs_a_choice_and_a_tick(path, asha, ravi, meena, old_claim):
    app = opened(path, meena, get_claim(path, meena, old_claim))
    assert box(app.selectbox, "Employee account").value is None  # Never chosen by name
    click(app, "Link this claim")
    box(app.selectbox, "Employee account").set_value("asha")
    click(app, "Link this claim")
    assert "tick the box" in everything(app)
    assert get_claim(path, meena, old_claim).owner_id is None and list_claims(path, asha) == []

    box(app.selectbox, "Employee account").set_value("asha")
    app.checkbox[0].check()
    click(app, "Link this claim")
    assert "now belongs to Asha Rao" in everything(app)
    assert not any(button.label == "Link this claim" for button in app.button)
    assert [r.claim.id for r in list_claims(path, asha)] == ["OLD"]
    assert list_claims(path, ravi) == []


# ---------- Employees ----------

def test_activate_and_deactivate(path, meena):
    register_employee(path, "asha", "Asha Rao", PASSWORD)
    app = click(manage(path, meena, "show_employees"), "Activate")
    assert "can now sign in" in everything(app)
    assert next(u for u in list_users(path) if u.username == "asha").active
    assert "Meena" not in everything(app)  # Accountants are managed in the terminal
    click(app, "Yes, deactivate")
    assert "can no longer sign in" in everything(app)
    assert not next(u for u in list_users(path) if u.username == "asha").active


# ---------- Policy and reports ----------

def test_policy_change_checks_every_claim(path, asha, meena):
    record = submit_receipt(path, asha, travel("a1"), PNG)
    decide_claim(path, meena, record.claim.id, record.version, APPROVED)
    app = manage(path, meena, "show_policy")
    box(app.number_input, "Local travel per day (₹)").set_value(500.0)
    click(app, "Save and check all claims")
    assert "Back to Needs Review" in everything(app) and "Asha Rao" in everything(app)
    assert get_policy(path, meena).local_travel_per_day == 500
    assert get_claim(path, meena, record.claim.id).claim.status == NEEDS_REVIEW
    click(app, "Yes, use the starting policy")
    assert get_policy(path, meena) == database.load_default_policy()


def test_policy_changed_by_another_accountant_is_not_overwritten(path, meena):
    app = manage(path, meena, "show_policy")
    box(app.number_input, "Laundry per day (₹)").set_value(1.0)
    policy = get_policy(path, meena)
    policy.local_travel_per_day = 700
    change_policy(path, meena, policy)
    click(app, "Save and check all claims")
    assert "Another accountant changed the policy" in everything(app)
    assert get_policy(path, meena) == policy
    click(app, "Load the latest policy")
    assert box(app.number_input, "Local travel per day (₹)").value == 700


def test_reports_and_csv(path, asha, ravi, meena, monkeypatch):
    submit_receipt(path, asha, travel("a1"), PNG)
    submit_receipt(path, ravi, travel("r1", submitted_on=date(2026, 1, 5)), PNG)
    from views import reports
    files = {}
    monkeypatch.setattr(reports.st, "download_button",
                        lambda label, data, name, *args, **options: files.update({name: data}))
    app = manage(path, meena, "show_reports")
    assert list(app.dataframe[0].value["Employee"]) == ["Asha Rao", "Ravi Kumar"]
    assert files["expense-report-all-months.csv"] == export_csv(path, meena)
    box(app.selectbox, "Month").set_value("2026-01").run()
    data = files["expense-report-2026-01.csv"].decode("utf-8-sig")
    assert "Ravi Kumar" in data and "Asha" not in data
    assert data.startswith("Employee name,Vendor,Bill number,Date,Category,Claimed amount")


# ---------- Security ----------

@pytest.mark.parametrize("module, function", [
    ("accountant_dashboard", "show_dashboard"), ("accountant_review", "show_review"),
    ("accountant_manage", "show_employees"), ("accountant_manage", "show_reports")])
def test_accountant_pages_show_an_employee_nothing(path, asha, ravi, module, function):
    """Even if an employee could open these pages, they would not show other people's data."""
    submit_receipt(path, ravi, travel("r1"), PNG)
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_string(
        "from pathlib import Path\nfrom dataclasses import replace\n"
        "from core.auth import Role, list_users\n"
        f"from views.{module} import {function}\n"
        f"path = Path({str(path)!r})\n"
        f"user = next(u for u in list_users(path) if u.id == {asha.id})\n"
        f"{function}(path, replace(user, role=Role.ACCOUNTANT))", default_timeout=20).run()
    assert "Ravi" not in everything(app) and "Cab r1" not in everything(app)
    if function != "show_reports":  # This one first shows the employee's own claims
        assert "do not have permission" in app.exception[0].message


def test_employee_cannot_change_the_policy_from_its_page(path, asha):
    before = get_policy(path, asha)
    from streamlit.testing.v1 import AppTest
    app = AppTest.from_string(
        "from pathlib import Path\nfrom core.auth import list_users\n"
        "from views.accountant_manage import show_policy\n"
        f"path = Path({str(path)!r})\nshow_policy(path, list_users(path)[0])",
        default_timeout=20).run()
    box(app.number_input, "Local travel per day (₹)").set_value(99999.0)
    next(b for b in app.button if b.label == "Save and check all claims").click().run()
    assert "do not have permission" in everything(app)
    assert get_policy(path, asha) == before


def test_portal_shows_each_role_its_own_home(path, asha, meena, portal):  # noqa: F811
    submit_receipt(path, asha, travel("a1"), PNG)
    sign_in(portal, "meena")
    assert portal.title[0].value == "Accountant dashboard"
    portal.session_state["unconfirmed"] = "private"
    click(portal, "Sign out")
    assert "unconfirmed" not in portal.session_state
    sign_in(portal, "asha")
    assert portal.title[0].value == "Hello, Asha Rao"


def test_accountant_pages_only_use_the_protected_functions():
    for name in ("accountant_dashboard", "accountant_review", "accountant_manage"):
        tree = ast.parse((PROJECT / "views" / f"{name}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                assert node.module not in ("core", "core.database"), name
                if node.module == "views.shared":  # This one reads the database directly
                    assert "audit_all_claims" not in [item.name for item in node.names]
