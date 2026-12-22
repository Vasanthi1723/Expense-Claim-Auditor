"""Where an employee submits a receipt, or a small claim without one."""

from datetime import date
from pathlib import Path
from uuid import uuid4

import streamlit as st

from core.access import (
    DAILY_AI_READS, AccessError, count_reads_left, get_policy, start_ai_read, submit_receipt,
)
from core.auth import User
from core.extractor import MAX_FILE_MB, ExtractionError, extract_receipt
from core.models import Receipt
from views.employee_claims import open_claim
from views.shared import money, set_message
from views.theme import card, page_header
from views.upload import NO_RECEIPT_CATEGORIES, find_missing_details


def _start_reading() -> None:
    st.session_state.reading = True


def _read_and_submit(database: Path, user: User, file, purpose: str) -> None:
    """Count the reading, ask the AI, save the receipt, then open it for checking."""
    record = None
    try:
        start_ai_read(database, user, file.getvalue())  # Must stay before extract_receipt
        with st.spinner("Reading the receipt. This can take a minute…"):
            receipt = extract_receipt(file, user.full_name, purpose, date.today())
        if not receipt.business_purpose:
            receipt.business_purpose = purpose or None  # The employee typed this
        record = submit_receipt(database, user, receipt, file.getvalue())
    except (AccessError, ExtractionError) as error:
        st.session_state.reading_error = str(error)
    finally:
        st.session_state.reading = False
    if record is None:
        st.rerun()
    open_claim(record, receipt.id)
    set_message("Your receipt was submitted. Please check the details.")
    st.switch_page(st.session_state.claims_page)


def _show_receipt_form(database: Path, user: User) -> None:
    if "reading_error" in st.session_state:
        st.error(st.session_state.pop("reading_error"))
    left = count_reads_left(database, user)
    reading = st.session_state.get("reading", False)
    file = st.file_uploader("Receipt (JPG, PNG or PDF, one bill at a time)",
                            type=["jpg", "jpeg", "png", "pdf"], disabled=reading,
                            max_upload_size=MAX_FILE_MB)
    purpose = st.text_input(
        "Purpose of the expense", disabled=reading,
        placeholder="For example: Orion project visit, lunch with client",
        help="Name the trip, client or project. You can write in any language.").strip()
    ready = file is not None and left > 0
    st.button("Read and submit", type="primary", on_click=_start_reading,
              disabled=reading or not ready, width="stretch")
    if left:
        st.caption(f"{left} of {DAILY_AI_READS} receipt readings left today.")
    else:
        st.warning(f"You have used your {DAILY_AI_READS} receipt readings for today. "
                   "Please try again tomorrow.")

    if reading and ready:
        _read_and_submit(database, user, file, purpose)
    elif reading:  # The employee left the page while a receipt was being read
        st.session_state.reading = False
        st.rerun()


def _show_no_receipt_form(database: Path, user: User) -> None:
    policy = get_policy(database, user)
    st.caption(f"Up to {money(policy.receipt_required_above)} for each claim and "
               f"{money(policy.no_receipt_monthly_cap)} a month.")
    with st.form("no-receipt", border=False):
        left, right = st.columns(2)
        amount = left.number_input("Amount (₹)", min_value=0.0, value=None, step=1.0,
                                   format="%.2f")
        day = right.date_input("Date", value=None, format="DD/MM/YYYY")
        category = left.selectbox("Category", NO_RECEIPT_CATEGORIES, index=None,
                                  format_func=lambda c: c.value, placeholder="Choose")
        city = right.text_input("City", help="Needed for meals and local travel. Write it in "
                                             "English.").strip()
        purpose = st.text_input("Trip, client or project").strip()
        if not st.form_submit_button("Submit small claim", type="primary", width="stretch"):
            return
    missing = find_missing_details(user.full_name, amount, day, category, city, purpose)
    if missing:
        st.error(f"Please enter: {', '.join(missing)}.")
        return
    try:
        record = submit_receipt(database, user, Receipt(
            id=uuid4().hex, employee_name=user.full_name, submitted_on=date.today(),
            has_receipt=False, expense_date=day, category=category, city=city or None,
            total_amount=amount, business_purpose=purpose))
    except AccessError as error:
        st.error(str(error))
        return
    open_claim(record)
    set_message("Your claim was submitted.")
    st.switch_page(st.session_state.claims_page)


def show_submit(database: Path, user: User) -> None:
    page_header("Submit a receipt", "It is added to your claim for this month.")
    with card("submit"):
        with_receipt, without_receipt = st.tabs(["With a receipt", "No receipt"])
        with with_receipt:
            _show_receipt_form(database, user)
        with without_receipt:
            _show_no_receipt_form(database, user)
