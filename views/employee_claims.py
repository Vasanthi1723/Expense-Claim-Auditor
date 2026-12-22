"""An employee's own claims: status, comments, corrections and resubmitting."""

from pathlib import Path

import streamlit as st

from core.access import OPEN_STATUSES, AccessError, ClaimRecord, list_claims, resubmit_claim
from core.auth import User
from core.models import ClaimStatus, Receipt
from views.claim_parts import (
    close_claim, find_open_receipt, load_open_claim, month_name, open_claim, remove_and_refresh,
    show_comment, show_correction, show_file, show_history,
)
from views.shared import STATUS_STYLES, claim_totals, money, plain, set_message, show_results
from views.theme import card, page_header


# ---------- Parts of the screen ----------

def show_claim_summary(record: ClaimRecord) -> None:
    claim = record.claim
    claimed, allowed, undecided = claim_totals(claim)
    color, icon = STATUS_STYLES[claim.status]
    st.badge(claim.status.value, color=color, icon=icon)
    st.markdown(f"**{month_name(claim)}** · {len(claim.receipts)} receipt(s)")
    st.markdown(f"Claimed **{money(claimed)}** · Allowed by policy **{money(allowed)}**")
    if undecided:
        st.caption(f"{undecided} line(s) need more details. They count as ₹0 until then.")
    show_comment(claim)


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
                        remove_and_refresh(database, user, record, receipt)
        if st.toggle("Show the receipt", key=f"show-{receipt.id}"):
            show_file(database, user, claim, receipt)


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


# ---------- The page ----------

def _show_claim(database: Path, user: User, record: ClaimRecord) -> None:
    page_header(f"Claim for {month_name(record.claim)}", "Status, comments and receipts.")
    st.button("All my claims", icon=":material/arrow_back:", on_click=close_claim)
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
    show_history(database, user, record.claim)


def show_my_claims(database: Path, user: User) -> None:
    record = load_open_claim(database, user)
    if record:
        receipt = find_open_receipt(record)
        if receipt and record.claim.status in OPEN_STATUSES:
            show_correction(database, user, record, receipt)
        else:
            _show_claim(database, user, record)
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
