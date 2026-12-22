"""Try the employee portal with a separate test database.

Run with: python -m streamlit run tests/portal_preview.py
It never opens data/claims.db, and it is not part of the normal app.

The AI is pretend here, so no Gemini or Groq quota is used. To use the real AI,
set EXPENSE_REAL_AI=1 before starting.
"""

import os
import secrets
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from uuid import uuid4

import streamlit as st

sys.path.insert(0, str(Path(__file__).parent.parent))

from core import access, auth  # noqa: E402
from core.database import CREATE_TABLES  # noqa: E402
from core.migrations import migrate_database  # noqa: E402
from core.models import Category, ClaimStatus, ItemKind, LineItem, Receipt  # noqa: E402
from views import employee_submit  # noqa: E402
from views.portal import show_portal  # noqa: E402
from views.theme import apply_theme  # noqa: E402

FOLDER = Path(os.environ.get("EXPENSE_TEST_FOLDER")
              or Path(tempfile.gettempdir()) / "expense-auditor-portal-test")
DATABASE = FOLDER / "test-portal.db"


def pretend_to_read(file, employee_name, note, submitted_on):
    """A made-up taxi bill, with one detail the AI "could not read"."""
    number = uuid4().hex[:6].upper()
    return Receipt(
        id=uuid4().hex, employee_name=employee_name, submitted_on=submitted_on,
        employee_note=note, file_name=file.name, vendor=f"Test Cabs {number}", bill_number=number,
        expense_date=submitted_on, category=Category.LOCAL_TRAVEL, city="Hyderabad",
        line_items=[LineItem(description="Taxi fare", amount=640, kind=ItemKind.TRAVEL)],
        amount_before_gst=640, gst_amount=0, total_amount=640, unreadable_fields=["line_items"])


def get_test_accountant():
    """An accountant nobody can sign in as. The password is random and is not kept."""
    for user in auth.list_users(DATABASE):
        if user.username == "test-accountant":
            return user
    return auth.create_accountant(DATABASE, "test-accountant", "Test Accountant",
                                  secrets.token_urlsafe(32))


def decide_newest(status, note):
    accountant = get_test_accountant()
    records = [r for r in access.list_claims(DATABASE, accountant)
               if r.claim.status == ClaimStatus.NEEDS_REVIEW]
    if records:
        access.decide_claim(DATABASE, accountant, records[-1].claim.id, records[-1].version,
                            status, note)


def activate_everyone():
    accountant = get_test_accountant()
    for user in access.list_employees(DATABASE, accountant):
        access.set_employee_active(DATABASE, accountant, user.username, True)


if not DATABASE.exists():
    FOLDER.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATABASE)) as connection:
        connection.executescript(CREATE_TABLES)
migrate_database(DATABASE)  # Does nothing if it is already upgraded
if os.environ.get("EXPENSE_REAL_AI") != "1":
    employee_submit.extract_receipt = pretend_to_read

st.set_page_config(page_title="Portal test", page_icon=":material/receipt_long:", layout="wide")
apply_theme()
show_portal(DATABASE)

with st.expander("Test tools (only in this preview)"):
    st.caption("These act as an accountant, because the accountant pages are not ready yet. "
               "They use the newest claim that is in review.")
    with st.container(horizontal=True):
        st.button("Activate new accounts", on_click=activate_everyone)
        st.button("Ask for info", on_click=decide_newest,
                  args=(ClaimStatus.INFO_REQUESTED, "Which client did you visit?"))
        st.button("Approve", on_click=decide_newest, args=(ClaimStatus.APPROVED, "Thank you"))
        st.button("Reject", on_click=decide_newest, args=(ClaimStatus.REJECTED, "Personal trip"))
