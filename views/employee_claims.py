"""An employee's own claims: status, comments, corrections and resubmitting."""

from pathlib import Path

import streamlit as st

from core.access import (
    OPEN_STATUSES, AccessError, ClaimRecord, list_claims, resubmit_claim,
)
from core.auth import User
from core.models import Claim, ClaimStatus, Receipt
from views.claim_parts import (
    claim_number, close_claim, comment_text, filter_claims, find_open_receipt, first_rows,
    load_open_claim, month_name, newest_first, open_claim, remove_and_refresh, show_comment,
    show_correction, show_extracted, show_file, show_history, show_more_button, submitted_day,
)
from views.shared import STATUS_STYLES, claim_totals, money, plain, set_message, show_results
from views.theme import (
    Table, card, empty_state, page_header, page_header_with_button, show_facts, split, trail,
)


# ---------- Parts of the screen ----------

def _check_text(undecided: int) -> str:
    if not undecided:
        return "Every line has been checked against the policy."
    return f"{undecided} line(s) need more details. They count as ₹0 until then."


def show_claims_table(name: str, records: list[ClaimRecord]) -> bool:
    """List claims in the given order. Returns True after View opened one of them."""
    table = Table(name, {"Claim ID": 1.5, "Submitted": 1.2, "Claim month": 1.4, "Receipts": 0.8,
                         "Amount": 1.2, "Status": 1.5, "": 0.9}, numbers=("Receipts", "Amount"))
    opened = False
    for record in records:
        claim = record.claim
        color, icon = STATUS_STYLES[claim.status]
        claimed, _, undecided = claim_totals(claim)
        notes = [comment_text(claim, longest=200), _check_text(undecided) if undecided else ""]
        number, day, month, receipts, amount, status, action = table.row(
            claim.id, "  \n".join(filter(None, notes)))
        number.markdown(f"**{plain(claim_number(claim))}**")
        day.markdown(submitted_day(claim))
        month.markdown(month_name(claim))
        receipts.markdown(str(len(claim.receipts)))
        amount.markdown(f"**{money(claimed)}**")
        status.badge(claim.status.value, color=color, icon=icon)
        opened |= action.button("View", key=f"{name}-{claim.id}", width="stretch",
                                on_click=open_claim, args=(record,))
    return opened


def _show_overview(claim: Claim) -> None:
    claimed, allowed, undecided = claim_totals(claim)
    color, icon = STATUS_STYLES[claim.status]
    show_facts({
        "Status": f":{color}-badge[{icon} {claim.status.value}]",
        "Submitted": submitted_day(claim),
        "Receipts": str(len(claim.receipts)),
        "Claimed": f"**{money(claimed)}**",
        "Allowed by policy": f"**{money(allowed)}**",
    })
    st.caption(_check_text(undecided))
    show_comment(claim)


def _show_receipt(database: Path, user: User, record: ClaimRecord, receipt: Receipt) -> None:
    claim = record.claim
    day = receipt.expense_date.strftime("%d %b %Y") if receipt.expense_date else "No date"
    title = f"{plain(receipt.vendor or 'No vendor name')} · {day} · {money(receipt.total_amount)}"
    with st.expander(title, expanded=claim.status == ClaimStatus.INFO_REQUESTED):
        audit_side, details_side = split(f"receipt-{receipt.id}", [1, 1])
        with audit_side:
            st.markdown("**Audit results**")
            show_results(receipt, claim.results)
        with details_side:
            st.markdown("**Expense details**")
            show_extracted(receipt)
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
    trail("My Claims", plain(claim_number(record.claim)), back="All my claims",
          on_click=close_claim)
    page_header(f"Claim for {month_name(record.claim)}", plain(claim_number(record.claim)))
    with card("claim"):
        _show_overview(record.claim)
    if record.claim.status == ClaimStatus.INFO_REQUESTED:
        _show_reply_form(database, user, record)
    with card("receipts"):
        st.subheader("Receipts")
        if record.claim.status not in OPEN_STATUSES:
            st.caption("This claim has been decided, so it can no longer be changed.")
        for receipt in record.claim.receipts:
            _show_receipt(database, user, record, receipt)
    show_history(database, user, record.claim)


def _search_text(record: ClaimRecord) -> str:
    claim = record.claim
    vendors = [receipt.vendor or "" for receipt in claim.receipts]
    return " ".join([claim_number(claim), month_name(claim), *vendors])


def show_my_claims(database: Path, user: User) -> None:
    record = load_open_claim(database, user)
    if record:
        receipt = find_open_receipt(record)
        if receipt and record.claim.status in OPEN_STATUSES:
            show_correction(database, user, record, receipt)
        else:
            _show_claim(database, user, record)
        return
    if page_header_with_button("My Claims", "Only you and the accountants can see these.",
                               "Submit new expense", ":material/add:"):
        st.switch_page(st.session_state.submit_page)
    records = list_claims(database, user)
    if records:
        choices = {"All claims": lambda record: True} | {
            status.value: lambda record, status=status: record.claim.status == status
            for status in ClaimStatus}
        shown = filter_claims("mine", newest_first(records), choices, _search_text,
                              "Search", "Claim ID, month or vendor", "All claims")
        if shown:
            show_claims_table("claims", first_rows("mine", shown))
            show_more_button("mine", shown)
        else:
            with card("no-match"):
                empty_state("match", "No claims match", "Try another search or filter.",
                            ":material/search_off:")
        return
    with card("no-claims"):
        empty_state("claims", "You have no claims yet",
                    "Submit an expense, and its progress will appear here.", ":material/inbox:")
