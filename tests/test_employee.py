"""Tests for the employee pages. The AI is faked, and every test uses its own database."""

import ast
import io
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
from PIL import Image
from streamlit.testing.v1 import AppTest

from core import auth, database, extractor
from core.access import (
    DAILY_AI_READS, count_reads_left, decide_claim, get_claim, get_receipt_file, list_claims,
    list_events, start_ai_read, submit_receipt,
)
from core.auth import create_accountant, register_employee, set_active
from core.database import CREATE_TABLES
from core.extractor import ExtractionError
from core.migrations import migrate_database
from core.models import Category, ClaimStatus, ItemKind, LineItem, Outcome, Receipt
from views import employee_submit

PROJECT = Path(__file__).parent.parent
PASSWORD = "Test-only river lamp 47"
INFO, APPROVED = ClaimStatus.INFO_REQUESTED, ClaimStatus.APPROVED


def make_png():
    file = io.BytesIO()
    Image.new("RGB", (40, 60), "white").save(file, "PNG")
    return file.getvalue()


PNG = make_png()


@pytest.fixture(autouse=True)
def path(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "SCRYPT_N", 2**4)
    file = tmp_path / "test-portal.db"
    monkeypatch.setattr(database, "DATABASE_FILE", tmp_path / "must-not-be-used.db")
    with closing(sqlite3.connect(file)) as connection:
        connection.executescript(CREATE_TABLES)
    migrate_database(file)
    yield file
    assert not (tmp_path / "must-not-be-used.db").exists()  # Only the given database is opened


@pytest.fixture
def asha(path):
    register_employee(path, "asha", "Asha Rao", PASSWORD)
    return set_active(path, "asha", True)


@pytest.fixture
def ravi(path):
    register_employee(path, "ravi", "Ravi Kumar", PASSWORD)
    return set_active(path, "ravi", True)


@pytest.fixture
def meena(path):
    return create_accountant(path, "meena", "Meena Iyer", PASSWORD)


def travel(receipt_id, **changes):
    return Receipt(**{**dict(
        id=receipt_id, employee_name="", submitted_on=date.today(), vendor=f"Cab {receipt_id}",
        bill_number=f"B-{receipt_id}", expense_date=date.today(), category=Category.LOCAL_TRAVEL,
        city="Hyderabad", business_purpose="Orion visit", amount_before_gst=640, gst_amount=0,
        total_amount=640,
        line_items=[LineItem(description="Taxi fare", amount=640, kind=ItemKind.TRAVEL)]),
        **changes})


def page(path, user, module, function, **state):
    """Run one page as a signed-in employee, with stand-ins for the page links."""
    app = AppTest.from_string(
        "from pathlib import Path\n"
        "import streamlit as st\n"
        "from core.auth import list_users\n"
        "from views.shared import show_message\n"
        f"from views.{module} import {function}\n"
        "st.switch_page = lambda page: st.session_state.update(went_to=page)\n"
        "show_message()\n"
        f"user = next(u for u in list_users(Path({str(path)!r})) if u.id == {user.id})\n"
        f"{function}(Path({str(path)!r}), user)", default_timeout=20)
    app.session_state["claims_page"], app.session_state["submit_page"] = "claims", "submit"
    for name, value in state.items():
        app.session_state[name] = value
    app.run()
    assert not app.exception
    return app


def my_claims(path, user, **state):
    return page(path, user, "employee_claims", "show_my_claims", **state)


def click(app, label):
    next(button for button in app.button if button.label == label).click().run()
    assert not app.exception
    return app


def box(elements, label):
    return next(element for element in elements if element.label == label)


def everything(app):
    """All the text on the page."""
    kinds = (app.title, app.subheader, app.markdown, app.caption, app.info, app.warning,
             app.success, app.error)
    return " | ".join([str(e.value) for kind in kinds for e in kind]
                      + [e.label for e in app.expander])


@pytest.fixture(autouse=True)
def real_switch_page(monkeypatch):
    """page() replaces st.switch_page. Put the real one back after each test."""
    import streamlit
    monkeypatch.setattr(streamlit, "switch_page", streamlit.switch_page)


# ---------- Dashboard ----------

def test_dashboard_shows_only_this_employees_figures(path, asha, ravi, meena):
    first = submit_receipt(path, asha, travel("a1"), PNG)
    submit_receipt(path, ravi, travel("r1", total_amount=999, amount_before_gst=999, line_items=[
        LineItem(description="Taxi fare", amount=999, kind=ItemKind.TRAVEL)]), PNG)
    decide_claim(path, meena, first.claim.id, first.version, APPROVED)
    app = page(path, asha, "employee_dashboard", "show_dashboard")
    figures = {metric.label.split(": ")[-1]: metric.value for metric in app.metric}
    assert figures == {"Your reply": "0", "In review": "0",
                       "Claimed": "₹640.00", "Approved": "₹640.00"}
    assert "Nothing to do" in everything(app)


def test_dashboard_for_a_new_employee(path, asha, ravi):
    submit_receipt(path, ravi, travel("r1"), PNG)
    app = page(path, asha, "employee_dashboard", "show_dashboard")
    assert "You have no claims yet" in everything(app) and not app.metric
    assert click(app, "Submit a receipt").session_state["went_to"] == "submit"


def test_dashboard_reply_opens_the_right_claim(path, asha, meena):
    record = submit_receipt(path, asha, travel("a1"), PNG)
    record = decide_claim(path, meena, record.claim.id, record.version, INFO, "Which client?")
    app = page(path, asha, "employee_dashboard", "show_dashboard")
    assert "Which client?" in everything(app)
    click(app, "Reply")
    assert app.session_state["open_claim"] == (record.claim.id, record.version)
    assert app.session_state["went_to"] == "claims"


# ---------- Submitting ----------

@pytest.fixture
def upload(monkeypatch):
    """A chosen file and a pretend AI. Returns the calls made to the AI."""
    file = io.BytesIO(PNG)
    file.name = "bill.png"
    monkeypatch.setattr(employee_submit.st, "file_uploader", lambda *args, **options: file)
    calls = []

    def read(file, name, note, submitted_on):
        calls.append((name, note))
        return travel(f"read-{len(calls)}", business_purpose=None, employee_name="From the bill")
    monkeypatch.setattr(employee_submit, "extract_receipt", read)
    return calls


def submit_page(path, user, **state):
    return page(path, user, "employee_submit", "show_submit", **state)


def test_submit_a_receipt(path, asha, upload):
    app = submit_page(path, asha)
    assert not any("name" in b.label.lower() for b in app.text_input)  # It uses the account
    box(app.text_input, "Purpose of the expense").input("Orion visit").run()
    click(app, "Read and submit")
    assert upload == [("Asha Rao", "Orion visit")]
    record = list_claims(path, asha)[0]
    receipt = record.claim.receipts[0]
    assert (receipt.employee_name, receipt.business_purpose) == ("Asha Rao", "Orion visit")
    assert get_receipt_file(path, asha, record.claim.id, receipt.id) == ("image/png", PNG)
    assert app.session_state["open_claim"] == (record.claim.id, record.version)
    assert app.session_state["editing"] == receipt.id and app.session_state["went_to"] == "claims"
    app.run()
    assert len(upload) == 1 and count_reads_left(path, asha) == DAILY_AI_READS - 1


def test_ai_is_never_called_after_the_daily_limit(path, asha, upload):
    for _ in range(DAILY_AI_READS):
        start_ai_read(path, asha, PNG)
    app = submit_page(path, asha)
    assert box(app.button, "Read and submit").disabled
    assert "try again tomorrow" in everything(app)
    submit_page(path, asha, reading=True)  # Even if the button is bypassed
    assert upload == [] and list_claims(path, asha) == []


def test_limit_reached_in_another_window_still_stops_the_ai(path, asha, upload, monkeypatch):
    app = submit_page(path, asha)
    for _ in range(DAILY_AI_READS):
        start_ai_read(path, asha, PNG)
    monkeypatch.setattr(employee_submit, "count_reads_left", lambda *args: 1)  # An old number
    click(app, "Read and submit")
    assert "used your" in everything(app) and upload == []


def test_failed_reading_is_explained_counted_and_not_saved(path, asha, upload, monkeypatch):
    def fail(*args):
        raise ExtractionError("This receipt is too blurry to read.")
    monkeypatch.setattr(employee_submit, "extract_receipt", fail)
    app = click(submit_page(path, asha), "Read and submit")
    assert "too blurry" in everything(app) and list_claims(path, asha) == []
    assert count_reads_left(path, asha) == DAILY_AI_READS - 1
    assert not box(app.button, "Read and submit").disabled


def test_small_claim_without_a_receipt_does_not_use_the_ai(path, asha, upload):
    app = click(submit_page(path, asha), "Submit small claim")
    assert "Please enter: amount, date, category, purpose." in everything(app)
    box(app.number_input, "Amount (₹)").set_value(150)
    box(app.date_input, "Date").set_value(date.today())
    box(app.selectbox, "Category").set_value(Category.LOCAL_TRAVEL)
    box(app.text_input, "City").input("Hyderabad")
    box(app.text_input, "Trip, client or project").input("Orion visit")
    click(app, "Submit small claim")
    receipt = list_claims(path, asha)[0].claim.receipts[0]
    assert not receipt.has_receipt and receipt.total_amount == 150
    assert upload == [] and count_reads_left(path, asha) == DAILY_AI_READS


# ---------- My claims ----------

def test_list_shows_status_and_comment_for_own_claims_only(path, asha, ravi, meena):
    mine = submit_receipt(path, asha, travel("a1"), PNG)
    other = submit_receipt(path, ravi, travel("r1"), PNG)
    decide_claim(path, meena, mine.claim.id, mine.version, ClaimStatus.REJECTED, "Personal *trip*")
    decide_claim(path, meena, other.claim.id, other.version, INFO, "Secret for Ravi")
    text = everything(my_claims(path, asha))
    assert "Rejected" in text and "Personal \\*trip\\*" in text  # Shown exactly as typed
    assert "Secret" not in text and "Info Requested" not in text


@pytest.mark.parametrize("editing", [None, "r1"])
def test_opening_someone_elses_claim_shows_nothing(path, asha, ravi, editing):
    other = submit_receipt(path, ravi, travel("r1"), PNG)
    app = my_claims(path, asha, open_claim=(other.claim.id, other.version), editing=editing)
    text = everything(app)
    assert "This claim was not found." in text and "You have no claims yet" in text
    assert "Cab r1" not in text and "Ravi" not in text
    assert "open_claim" not in app.session_state


def test_full_reply_workflow(path, asha, meena):
    record = submit_receipt(path, asha, travel("a1", business_purpose=None), PNG)
    claim_id = record.claim.id
    record = decide_claim(path, meena, claim_id, record.version, INFO, "Which client?")

    app = click(my_claims(path, asha), "Open")
    assert "The accountant asks:** Which client?" in everything(app)
    click(app, "Correct details")
    assert app.title[0].value == "Check the details" and "Which client?" in everything(app)
    box(app.text_input, "Trip, client or project").input("Orion, client Mehta")
    click(app, "Save and check policy")
    assert "Send the claim back when you are ready" in everything(app)
    saved = get_claim(path, meena, claim_id).claim
    assert saved.receipts[0].business_purpose == "Orion, client Mehta" and saved.status == INFO

    box(app.text_area, "Your reply").input("It was client Mehta")
    click(app, "Send back to the accountant")
    text = everything(app)
    assert "sent back to the accountant" in text and "Needs Review" in text
    assert not app.text_area  # Nothing left to reply to
    last = list_events(path, meena, claim_id)[-1]
    assert (last.action, last.comment, last.by) == ("Resubmitted", "It was client Mehta", "Asha Rao")

    record = get_claim(path, meena, claim_id)
    decide_claim(path, meena, claim_id, record.version, APPROVED, "Thank you")
    app.run()  # The next time the page runs, it notices the decision
    text = everything(click(app, "Load the latest version"))
    assert "Approved" in text and "Thank you" in text and "It was client Mehta" in text


def test_decided_claim_has_no_buttons_to_change_it(path, asha, meena):
    record = submit_receipt(path, asha, travel("a1"), PNG)
    record = decide_claim(path, meena, record.claim.id, record.version, APPROVED)
    app = my_claims(path, asha, open_claim=(record.claim.id, record.version), editing="a1")
    assert "can no longer be changed" in everything(app)
    assert {b.label for b in app.button} == {"All my claims"}


def test_change_by_the_accountant_is_not_overwritten(path, asha, meena):
    record = submit_receipt(path, asha, travel("a1"), PNG)
    app = my_claims(path, asha, open_claim=(record.claim.id, record.version), editing="a1")
    box(app.text_input, "Vendor").input("My unsaved change")
    decide_claim(path, meena, record.claim.id, record.version, INFO, "Which client?")
    click(app, "Save and check policy")
    assert "updated while you had it open" in everything(app)
    assert get_claim(path, meena, record.claim.id).claim.receipts[0].vendor == "Cab a1"
    assert "Which client?" in everything(click(app, "Load the latest version"))


def test_unreadable_detail_must_be_ticked(path, asha):
    record = submit_receipt(path, asha, travel("a1", unreadable_fields=["line_items"]), PNG)
    state = dict(open_claim=(record.claim.id, record.version), editing="a1")
    click(my_claims(path, asha, **state), "Save and check policy")
    record = get_claim(path, asha, record.claim.id)
    assert record.claim.results[0].outcome == Outcome.NEEDS_INFO
    state["open_claim"] = (record.claim.id, record.version)
    app = my_claims(path, asha, **state)
    app.checkbox[0].check()
    click(app, "Save and check policy")
    assert get_claim(path, asha, record.claim.id).claim.results[0].outcome == Outcome.WITHIN_POLICY


def test_remove_a_receipt(path, asha):
    record = submit_receipt(path, asha, travel("a1"), PNG)
    app = my_claims(path, asha, open_claim=(record.claim.id, record.version))
    click(app, "Yes, remove it")
    assert "The receipt was removed" in everything(app) and list_claims(path, asha) == []


def test_duplicate_does_not_name_the_other_employee(path, asha, ravi):
    bill = dict(vendor="City Cabs", bill_number="215")
    submit_receipt(path, ravi, travel("r1", **bill), PNG)
    record = submit_receipt(path, asha, travel("a1", **bill), PNG)
    text = everything(my_claims(path, asha, open_claim=(record.claim.id, record.version)))
    assert "already claimed" in text and "Ravi" not in text and "r1" not in text


# ---------- The whole portal ----------

@pytest.fixture
def portal(path, monkeypatch):
    monkeypatch.setenv("EXPENSE_TEST_FOLDER", str(path.parent))
    monkeypatch.setattr(employee_submit, "extract_receipt", extractor.extract_receipt)
    return AppTest.from_file(str(PROJECT / "tests" / "portal_preview.py"), default_timeout=20).run()


def sign_in(app, username):
    box(app.text_input, "Username").input(username)
    box(app.text_input, "Password").input(PASSWORD)
    return click(app, "Sign in")


def test_portal_needs_a_login_and_forgets_everything_after_it(path, asha, ravi, portal):
    submit_receipt(path, asha, travel("a1"), PNG)
    assert portal.title[0].value == "Expense Claim Auditor" and not portal.metric
    sign_in(portal, "asha")
    assert portal.title[0].value == "Hello, Asha Rao"
    portal.session_state["open_claim"] = ("private", 1)
    click(portal, "Sign out")
    assert portal.title[0].value == "Expense Claim Auditor"
    assert "open_claim" not in portal.session_state
    sign_in(portal, "ravi")
    assert portal.title[0].value == "Hello, Ravi Kumar"
    assert "You have no claims yet" in everything(portal)


def test_account_turned_off_while_signed_in(path, asha, portal):
    sign_in(portal, "asha")
    set_active(path, "asha", False)
    portal.run()
    assert portal.title[0].value == "Expense Claim Auditor"


def test_accountant_does_not_get_the_employee_pages(path, meena, portal):
    sign_in(portal, "meena")
    assert portal.title[0].value == "Accountant dashboard"
    assert not any(button.label == "Submit a receipt" for button in portal.button)


def test_employee_pages_only_use_the_protected_functions():
    """core.database has no permission checks, so these pages must not use it."""
    for name in ("employee_dashboard", "employee_claims", "employee_submit", "claim_parts", "portal",
                 "login"):
        tree = ast.parse((PROJECT / "views" / f"{name}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module in ("core", "core.database"):
                assert [item.name for item in node.names] == ["StorageError"], name
            if isinstance(node, ast.Import):
                assert not any(item.name.startswith("core") for item in node.names), name


def test_normal_app_does_not_use_the_portal():
    code = (PROJECT / "app.py").read_text(encoding="utf-8")
    assert "portal" not in code and "employee_" not in code and "login" not in code
