"""An employee's own claims: status, comments, corrections and resubmitting."""

from datetime import datetime
from pathlib import Path

import streamlit as st
from pydantic import ValidationError

from core.access import (
    OPEN_STATUSES, AccessError, ClaimRecord, NotAllowed, correct_receipt, get_claim,
    get_receipt_file, list_claims, list_events, remove_receipt, resubmit_claim,
)
from core.auth import User
from core.models import Claim, ClaimStatus, Receipt
from views.receipt import apply_values, confirm_unreadable, show_inputs
from views.shared import (
    STATUS_STYLES, claim_totals, field_label, money, plain, set_message, show_results,
)
from views.theme import card, page_header


# ---------- Which claim is open ----------

def open_claim(record: ClaimRecord, receipt_id: str | None = None) -> None:
    """Open a claim, or one of its receipts for correcting.

    The version is remembered, so a change made by someone else is noticed.
    """
    st.session_state.open_claim = (record.claim.id, record.version)
    st.session_state.editing = receipt_id


def _close_claim() -> None:
    st.session_state.pop("open_claim", None)
    st.session_state.pop("editing", None)


# ---------- Parts of the screen ----------

def _month_name(claim: Claim) -> str:
    return datetime.strptime(claim.month, "%Y-%m").strftime("%B %Y")


def _show_comment(claim: Claim) -> None:
    if not claim.finance_note:
        return
    if claim.status == ClaimStatus.INFO_REQUESTED:
        st.warning(f"**The accountant asks:** {plain(claim.finance_note)}",
                   icon=":material/help:")
    else:
        st.info(f"**Accountant's comment:** {plain(claim.finance_note)}",
                icon=":material/comment:")


def show_claim_summary(record: ClaimRecord) -> None:
    claim = record.claim
    claimed, allowed, undecided = claim_totals(claim)
    color, icon = STATUS_STYLES[claim.status]
    st.badge(claim.status.value, color=color, icon=icon)
    st.markdown(f"**{_month_name(claim)}** · {len(claim.receipts)} receipt(s)")
    st.markdown(f"Claimed **{money(claimed)}** · Allowed by policy **{money(allowed)}**")
    if undecided:
        st.caption(f"{undecided} line(s) need more details. They count as ₹0 until then.")
    _show_comment(claim)


def _show_file(database: Path, user: User, claim: Claim, receipt: Receipt) -> None:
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


def _show_receipt(database: Path, user: User, record: ClaimRecord, receipt: Receipt) -> None:
    claim = record.claim
    day = receipt.expense_date.strftime("%d %b %Y") if receipt.expense_date else "No date"
    title = f"{plain(receipt.vendor or 'No vendor name')} · {day} · {money(receipt.total_amount)}"
    with st.expander(title, expanded=claim.status == ClaimStatus.INFO_REQUESTED):
        show_results(receipt, claim.results)
        if claim.status in OPEN_STATUSES:
            with st.container(horizontal=True):
                st.button("Correct details", key=f"correct-{receipt.id}", icon=":material/edit:",
                          on_click=open_claim, args=(record, receipt.id))
                with st.popover("Remove"):
                    st.write("This deletes the receipt and its details.")
                    if st.button("Yes, remove it", key=f"remove-{receipt.id}"):
                        _remove(database, user, record, receipt)
        if st.toggle("Show the receipt", key=f"show-{receipt.id}"):
            _show_file(database, user, claim, receipt)


def _remove(database: Path, user: User, record: ClaimRecord, receipt: Receipt) -> None:
    try:
        updated = remove_receipt(database, user, record.claim.id, record.version, receipt.id)
    except AccessError as error:
        st.error(str(error))
        return
    if updated:
        open_claim(updated)
    else:
        _close_claim()
    set_message("The receipt was removed.")
    st.rerun()


def _show_history(database: Path, user: User, claim: Claim) -> None:
    with card("history"):
        st.subheader("History")
        for event in reversed(list_events(database, user, claim.id)):
            time = event.created_at.astimezone().strftime("%d %b %Y, %H:%M")
            st.markdown(f"**{plain(event.action)}** · {plain(event.by)}")
            st.caption(f"{time}  \n{plain(event.comment)}" if event.comment else time)


# ---------- Sending back ----------

def _show_reply_form(database: Path, user: User, record: ClaimRecord) -> None:
    with card("reply"):
        st.subheader("Reply to the accountant")
        st.caption("Correct any details below first. Then send the claim back.")
        with st.form(f"reply-{record.claim.id}", border=False):
            comment = st.text_area("Your reply", height=90, max_chars=1000,
                                   placeholder="For example: this was the Orion client visit")
            if not st.form_submit_button("Send back to the accountant", type="primary",
                                         width="stretch"):
                return
        try:
            updated = resubmit_claim(database, user, record.claim.id, record.version, comment)
        except AccessError as error:
            st.error(str(error))
        else:
            open_claim(updated)
            set_message("Your claim was sent back to the accountant.")
            st.rerun()


# ---------- Correcting ----------

def _show_correction(database: Path, user: User, record: ClaimRecord, receipt: Receipt) -> None:
    page_header("Check the details", "The receipt is saved. Correct anything that is wrong.")
    st.button("Back to the claim", icon=":material/arrow_back:", on_click=open_claim,
              args=(record,))
    if record.claim.status == ClaimStatus.INFO_REQUESTED:
        _show_comment(record.claim)
    file_side, details_side = st.columns([2, 3])
    with file_side, card("file"):
        st.subheader("Receipt")
        _show_file(database, user, record.claim, receipt)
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


# ---------- The page ----------

def _show_claim(database: Path, user: User, record: ClaimRecord) -> None:
    page_header(f"Claim for {_month_name(record.claim)}", "Status, comments and receipts.")
    st.button("All my claims", icon=":material/arrow_back:", on_click=_close_claim)
    with card("claim"):
        show_claim_summary(record)
    if record.claim.status == ClaimStatus.INFO_REQUESTED:
        _show_reply_form(database, user, record)
    with card("receipts"):
        st.subheader("Receipts")
        if record.claim.status not in OPEN_STATUSES:
            st.caption("This claim has been decided, so it can no longer be changed.")
        for receipt in record.claim.receipts:
            _show_receipt(database, user, record, receipt)
    _show_history(database, user, record.claim)


def _show_open_claim(database: Path, user: User) -> bool:
    """Show the open claim. Returns False if there is none to show."""
    if "open_claim" not in st.session_state:
        return False
    claim_id, version = st.session_state.open_claim
    try:
        record = get_claim(database, user, claim_id)
    except NotAllowed as error:
        _close_claim()
        st.error(str(error))
        return False
    if record.version != version:
        page_header(f"Claim for {_month_name(record.claim)}", "This claim has changed.")
        st.warning("This claim was updated while you had it open. Changes you had not saved were "
                   "not kept.", icon=":material/sync:")
        st.button("Load the latest version", type="primary", on_click=open_claim, args=(record,))
        return True
    receipt = next((r for r in record.claim.receipts if r.id == st.session_state.get("editing")),
                   None)
    if receipt and record.claim.status in OPEN_STATUSES:
        _show_correction(database, user, record, receipt)
    else:
        _show_claim(database, user, record)
    return True


def show_my_claims(database: Path, user: User) -> None:
    if _show_open_claim(database, user):
        return
    page_header("My claims", "Only you and the accountants can see these.")
    records = list_claims(database, user)
    if not records:
        st.info("You have no claims yet. Submit a receipt to start.")
    for record in reversed(records):  # Newest first
        with card(f"claim-{record.claim.id}"):
            show_claim_summary(record)
            st.button("Open", key=f"open-{record.claim.id}", icon=":material/folder_open:",
                      on_click=open_claim, args=(record,))
