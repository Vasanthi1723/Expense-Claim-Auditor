"""Upload one receipt and read it with Gemini. Owner: Member 4."""

from datetime import date
from uuid import uuid4

import streamlit as st

from core.database import get_claim_by_id, load_claims, save_claim, update_claim
from core.extractor import MAX_FILE_MB, ExtractionError, extract_receipt
from core.models import Claim, Receipt
from core.text_tools import split_words
from views.receipt import show_receipt
from views.shared import audit_all_claims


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
