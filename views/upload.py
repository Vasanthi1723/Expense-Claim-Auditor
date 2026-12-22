"""Upload one receipt, or enter a small claim that has no receipt."""

from datetime import date
from uuid import uuid4

import streamlit as st

from core.database import (
    get_claim_by_id, load_claims, load_policy, save_claim, update_claim,
)
from core.extractor import MAX_FILE_MB, ExtractionError, extract_receipt
from core.models import Category, Claim, Receipt
from core.text_tools import split_words
from views.receipt import show_receipt
from views.shared import audit_all_claims, money

# A hotel stay always needs an invoice, so it is not offered without a receipt
NO_RECEIPT_CATEGORIES = [category for category in Category if category != Category.HOTEL]
CATEGORIES_WITH_CITY = (Category.MEAL, Category.LOCAL_TRAVEL)


def add_to_claim(receipt: Receipt) -> Claim:
    """Save a new receipt. Each employee has one claim for each month."""
    month = receipt.submitted_on.strftime("%Y-%m")
    for claim in load_claims():
        same_person = split_words(claim.employee_name) == split_words(receipt.employee_name)
        if same_person and claim.month == month:
            claim.receipts.append(receipt)
            update_claim(claim.id, claim)
            return claim
    claim = Claim(id=uuid4().hex[:8], employee_name=receipt.employee_name,
                  month=month, receipts=[receipt])
    save_claim(claim)
    return claim


def _start_reading():
    st.session_state.reading = True


def _read_and_save(file, employee_name: str, purpose: str) -> None:
    """Read the file, save it straight away, then open it for checking."""
    try:
        with st.spinner("Reading the receipt. This can take a minute…"):
            receipt = extract_receipt(file, employee_name, purpose, date.today())
        if not receipt.business_purpose:
            receipt.business_purpose = purpose or None  # The employee typed this
        claim = add_to_claim(receipt)
        # Remember the receipt now, so a refresh can never save it again
        st.session_state.open_receipt = (claim.id, receipt.id)
        st.session_state.checked = False
        is_pdf = b"%PDF-" in file.getvalue()[:1024]
        st.session_state.photo = None if is_pdf else file.getvalue()
        audit_all_claims()
    except ExtractionError as error:
        st.session_state.reading_error = str(error)
    finally:
        st.session_state.reading = False
    st.rerun()


def _show_upload_form() -> None:
    st.title("Upload a receipt")
    if "reading_error" in st.session_state:
        st.error(st.session_state.pop("reading_error"))

    reading = st.session_state.get("reading", False)
    file = st.file_uploader("Receipt (JPG, PNG or PDF, one bill at a time)",
                            type=["jpg", "jpeg", "png", "pdf"], disabled=reading,
                            max_upload_size=MAX_FILE_MB)
    name = st.text_input("Employee name", value=st.session_state.get("last_employee", ""),
                         disabled=reading).strip()
    purpose = st.text_input(
        "Purpose of the expense", disabled=reading,
        placeholder="For example: Orion project visit, lunch with client",
        help="Name the trip, client or project. You can write in any language.").strip()

    ready = file is not None and name != ""
    st.button("Read receipt", type="primary", on_click=_start_reading,
              disabled=reading or not ready, width="stretch")
    if not ready:
        st.caption("Add a receipt and the employee's name to continue.")

    if reading and ready:
        st.session_state.last_employee = name
        _read_and_save(file, name, purpose)
    elif reading:  # The user left the page while a receipt was being read
        st.session_state.reading = False
        st.rerun()


def find_missing_details(name, amount, day, category, city, purpose) -> list[str]:
    """List what is still needed for a claim without a receipt."""
    missing = [label for label, value in (
        ("employee name", name), ("amount", amount), ("date", day),
        ("category", category), ("purpose", purpose)) if not value]
    if category in CATEGORIES_WITH_CITY and not city:
        missing.append("city")
    return missing


def _show_no_receipt_form() -> None:
    policy = load_policy()
    with st.expander("No receipt? Enter a small claim"):
        st.caption(f"Up to {money(policy.receipt_required_above)} for each claim and "
                   f"{money(policy.no_receipt_monthly_cap)} a month for each employee.")
        with st.form("no-receipt", border=False):
            name = st.text_input("Employee name", st.session_state.get("last_employee", ""),
                                 key="small-name").strip()
            left, right = st.columns(2)
            amount = left.number_input("Amount (₹)", min_value=0.0, value=None, step=1.0,
                                       format="%.2f", key="small-amount")
            day = right.date_input("Date", value=None, format="DD/MM/YYYY", key="small-date")
            category = left.selectbox("Category", NO_RECEIPT_CATEGORIES, index=None,
                                      format_func=lambda c: c.value, placeholder="Choose",
                                      key="small-category")
            city = right.text_input("City", help="Needed for meals and local travel. "
                                    "Write it in English.", key="small-city").strip()
            purpose = st.text_input("Trip, client or project", key="small-purpose").strip()
            if not st.form_submit_button("Save small claim", width="stretch"):
                return

        missing = find_missing_details(name, amount, day, category, city, purpose)
        if missing:
            st.error(f"Please enter: {', '.join(missing)}.")
            return
        receipt = Receipt(
            id=uuid4().hex[:8], employee_name=name, submitted_on=date.today(), has_receipt=False,
            expense_date=day, category=category, city=city or None, total_amount=amount,
            business_purpose=purpose)
        claim = add_to_claim(receipt)
        st.session_state.last_employee = name
        st.session_state.open_receipt = (claim.id, receipt.id)
        st.session_state.checked = True  # The details were typed, so show the results
        st.session_state.pop("photo", None)
        audit_all_claims()
        st.rerun()


def show_upload():
    if "open_receipt" in st.session_state:
        claim_id, receipt_id = st.session_state.open_receipt
        claim = get_claim_by_id(claim_id)
        receipt = next((r for r in claim.receipts if r.id == receipt_id), None) if claim else None
        if receipt:
            show_receipt(claim, receipt)
            return
        del st.session_state.open_receipt  # It has been deleted
    _show_upload_form()
    if not st.session_state.get("reading"):
        _show_no_receipt_form()
