"""Finance review: approve, reject or ask for information."""

import streamlit as st

from core.database import (
    find_damaged_claims, get_claim_by_id, load_claims, load_original_receipts, load_policy,
    update_claim,
)
from core.extractor import get_warnings
from core.models import Claim, ClaimStatus, Receipt
from core.rules import employees_needing_finance_head
from views.shared import (
    STATUS_STYLES, claim_totals, field_label, money, plain, set_message, show_results,
)

# The button text for each decision
DECISIONS = {
    "Approve": ClaimStatus.APPROVED,
    "Reject": ClaimStatus.REJECTED,
    "Ask for info": ClaimStatus.NEEDS_REVIEW,  # The claim keeps waiting for a decision
}
# What the confirmation message says after each decision
CONFIRMATIONS = {
    ClaimStatus.APPROVED: "approved",
    ClaimStatus.REJECTED: "rejected",
    ClaimStatus.NEEDS_REVIEW: "waiting for information",
}


def save_decision(claim_id: str, status: ClaimStatus, note: str) -> None:
    claim = get_claim_by_id(claim_id)  # Get the latest version before changing it
    claim.status = status
    claim.finance_note = note.strip()
    update_claim(claim_id, claim)


def find_corrections(original: Receipt, current: Receipt) -> list[str]:
    """List the fields that a person changed after Gemini read the receipt."""
    return [field_label(name) for name in Receipt.model_fields
            if name != "unreadable_fields" and getattr(original, name) != getattr(current, name)]


def _open_receipt(claim_id: str, receipt_id: str) -> None:
    st.session_state.open_receipt = (claim_id, receipt_id)
    st.session_state.checked = True
    st.session_state.pop("photo", None)  # It belongs to a different receipt


def _show_claim(claim: Claim) -> None:
    claimed, allowed, undecided = claim_totals(claim)
    color, icon = STATUS_STYLES[claim.status]
    with st.container(border=True):
        st.badge(claim.status.value, color=color, icon=icon)
        st.subheader(f"{plain(claim.employee_name)} · {claim.month}")
        st.markdown(f"Claimed **{money(claimed)}** · Allowed by policy **{money(allowed)}**")
        if undecided:
            st.caption(f"{undecided} line(s) need information. They count as ₹0 until corrected.")

        originals = {r.id: r for r in load_original_receipts(claim.id)}
        with st.expander(f"Receipts and audit results ({len(claim.receipts)})"):
            for receipt in claim.receipts:
                day = receipt.expense_date.strftime("%d %b %Y") if receipt.expense_date else "No date"
                st.markdown(f"**{plain(receipt.vendor or 'Unknown vendor')}** · {day}")
                for warning in get_warnings(receipt):
                    st.caption(f":material/warning: {plain(warning)}")
                corrections = find_corrections(originals.get(receipt.id, receipt), receipt)
                if corrections:
                    st.caption(f"Corrected by a person: {', '.join(corrections)}")
                show_results(receipt, claim.results)
                if st.button("Correct details", key=f"open-{claim.id}-{receipt.id}"):
                    _open_receipt(claim.id, receipt.id)
                    st.switch_page(st.session_state.upload_page)

        with st.form(f"decision-{claim.id}", border=False):
            note = st.text_area("Finance note", claim.finance_note, height=80,
                                placeholder="Reason, or what the employee needs to send")
            for column, (label, status) in zip(st.columns(3), DECISIONS.items()):
                if column.form_submit_button(label, width="stretch"):
                    save_decision(claim.id, status, note)
                    set_message(f"{plain(claim.employee_name)}: {CONFIRMATIONS[status]}. "
                                "Decision saved.")
                    st.rerun()


def show_review():
    st.title("Finance review")
    claims = load_claims()

    damaged = find_damaged_claims()
    if damaged:
        st.error(f"These saved claims are damaged and cannot be shown: {', '.join(damaged)}")
    if not claims:
        st.info("There are no claims yet. Upload a receipt to start.")
        return

    receipts = [receipt for claim in claims for receipt in claim.receipts]
    for name, month in employees_needing_finance_head(receipts, load_policy()):
        st.warning(f"{plain(name)}'s expenses for {month} also need the finance head's approval "
                   "(rule P12).", icon=":material/supervisor_account:")

    waiting = [claim for claim in claims if claim.status == ClaimStatus.NEEDS_REVIEW]
    choice = st.radio("Show", ["Waiting", "All claims"], horizontal=True,
                      label_visibility="collapsed")
    shown = waiting if choice == "Waiting" else claims
    if not shown:
        st.success("Every claim has been decided.")
    for claim in shown:
        _show_claim(claim)
