"""Parts of a claim that employees and accountants both use.

What each person may see or change is decided in core/access.py, not here.
"""

from datetime import datetime
from pathlib import Path

import streamlit as st
from pydantic import ValidationError

from core.access import (
    AccessError, ClaimRecord, NotAllowed, correct_receipt, get_claim, get_receipt_file,
    list_events, remove_receipt,
)
from core.auth import User
from core.models import Claim, ClaimStatus, Receipt
from views.receipt import apply_values, confirm_unreadable, show_inputs
from views.shared import field_label, plain, set_message
from views.theme import card, page_header


# ---------- Which claim is open ----------

def open_claim(record: ClaimRecord, receipt_id: str | None = None) -> None:
    """Open a claim, or one of its receipts for correcting.

    The version is remembered, so a change made by someone else is noticed.
    """
    st.session_state.open_claim = (record.claim.id, record.version)
    st.session_state.editing = receipt_id


def close_claim() -> None:
    st.session_state.pop("open_claim", None)
    st.session_state.pop("editing", None)


def load_open_claim(database: Path, user: User) -> ClaimRecord | None:
    """Return the open claim. Asks the person to reload if somebody changed it."""
    if "open_claim" not in st.session_state:
        return None
    claim_id, version = st.session_state.open_claim
    try:
        record = get_claim(database, user, claim_id)
    except NotAllowed as error:
        close_claim()
        st.error(str(error))
        return None
    if record.version != version:
        page_header(f"Claim for {month_name(record.claim)}", "This claim has changed.")
        st.warning("This claim was updated while you had it open. Changes you had not saved were "
                   "not kept.", icon=":material/sync:")
        st.button("Load the latest version", type="primary", on_click=open_claim, args=(record,))
        st.stop()
    return record


def find_open_receipt(record: ClaimRecord) -> Receipt | None:
    """Return the receipt that is open for correcting."""
    return next((r for r in record.claim.receipts if r.id == st.session_state.get("editing")), None)


# ---------- Parts of the screen ----------

def month_name(claim: Claim) -> str:
    return datetime.strptime(claim.month, "%Y-%m").strftime("%B %Y")


def show_comment(claim: Claim) -> None:
    if not claim.finance_note:
        return
    if claim.status == ClaimStatus.INFO_REQUESTED:
        st.warning(f"**The accountant asks:** {plain(claim.finance_note)}",
                   icon=":material/help:")
    else:
        st.info(f"**Accountant's comment:** {plain(claim.finance_note)}",
                icon=":material/comment:")


def show_file(database: Path, user: User, claim: Claim, receipt: Receipt) -> None:
    file = get_receipt_file(database, user, claim.id, receipt.id)
    if file is None:
        st.caption("This claim has no receipt file.")
        return
    media_type, content = file
    if media_type == "application/pdf":
        st.download_button("Download the receipt (PDF)", content, "receipt.pdf", media_type,
                           key=f"file-{receipt.id}")
    else:
        st.image(content)


def show_history(database: Path, user: User, claim: Claim) -> None:
    with card("history"):
        st.subheader("History")
        for event in reversed(list_events(database, user, claim.id)):
            time = event.created_at.astimezone().strftime("%d %b %Y, %H:%M")
            st.markdown(f"**{plain(event.action)}** · {plain(event.by)}")
            st.caption(f"{time}  \n{plain(event.comment)}" if event.comment else time)


# ---------- Changing a receipt ----------

def remove_and_refresh(database: Path, user: User, record: ClaimRecord, receipt: Receipt) -> None:
    try:
        updated = remove_receipt(database, user, record.claim.id, record.version, receipt.id)
    except AccessError as error:
        st.error(str(error))
        return
    if updated:
        open_claim(updated)
    else:
        close_claim()
    set_message("The receipt was removed.")
    st.rerun()


def show_correction(database: Path, user: User, record: ClaimRecord, receipt: Receipt) -> None:
    page_header("Check the details", "The receipt is saved. Correct anything that is wrong.")
    st.button("Back to the claim", icon=":material/arrow_back:", on_click=open_claim,
              args=(record,))
    if record.claim.status == ClaimStatus.INFO_REQUESTED:
        show_comment(record.claim)
    file_side, details_side = st.columns([2, 3])
    with file_side, card("file"):
        st.subheader("Receipt")
        show_file(database, user, record.claim, receipt)
    with details_side, card("details"):
        not_confirmed = confirm_unreadable(receipt)
        values = show_inputs(receipt)
        values["unreadable_fields"] = not_confirmed
        if not st.button("Save and check policy", type="primary", width="stretch"):
            return
        try:
            updated = correct_receipt(database, user, record.claim.id, record.version,
                                      apply_values(receipt, values))
        except ValidationError as error:
            fields = ", ".join(field_label(str(e["loc"][0])) for e in error.errors())
            st.error(f"Please check: {fields}")
        except AccessError as error:
            st.error(str(error))
        else:
            open_claim(updated)
            reminder = (" Send the claim back when you are ready."
                        if updated.claim.status == ClaimStatus.INFO_REQUESTED else "")
            set_message("Saved and checked against the policy." + reminder)
            st.rerun()
