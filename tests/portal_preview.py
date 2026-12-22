"""Try the employee and accountant portal with a separate test database.

Run with: python -m streamlit run tests/portal_preview.py
It never opens data/claims.db, and it is not part of the normal app.

The AI is pretend here, so no Gemini or Groq quota is used. To use the real AI,
set EXPENSE_REAL_AI=1 before starting.
"""

import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import streamlit as st

sys.path.insert(0, str(Path(__file__).parent.parent))

from core import auth  # noqa: E402
from core.database import CREATE_TABLES, keep_original_receipts, load_default_policy  # noqa: E402
from core.migrations import migrate_database  # noqa: E402
from core.models import Category, Claim, ItemKind, LineItem, Receipt  # noqa: E402
from core.rules import check_claims  # noqa: E402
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


def add_older_claim():
    """A made-up claim from before accounts existed, so linking can be tried."""
    today = date.today()
    receipt = pretend_to_read(SimpleNamespace(name=None), "Asha Rao", "", today).model_copy(
        update={"has_receipt": False, "unreadable_fields": [], "business_purpose": "Orion visit"})
    claim = Claim(id=uuid4().hex, employee_name="Asha Rao", month=f"{today:%Y-%m}",
                  receipts=[receipt], results=check_claims([receipt], load_default_policy()))
    with auth.open_accounts(DATABASE) as connection:
        connection.execute("INSERT INTO claims (id, data) VALUES (?, ?)",
                           (claim.id, claim.model_dump_json()))
        keep_original_receipts(connection, claim)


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
    st.caption("To create a test accountant, run this in a terminal:")
    st.code(f'python manage_users.py --database "{DATABASE}" create-accountant meena "Meena Iyer"',
            language=None)
    st.button("Add an older claim without an account", on_click=add_older_claim)
