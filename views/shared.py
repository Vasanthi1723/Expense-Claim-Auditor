"""Small helpers used by more than one screen. Owner: Member 4."""

import re

import streamlit as st

from core.database import load_claims, load_policy, update_claim
from core.models import AuditResult, Claim, ClaimStatus, Outcome, Receipt
from core.rules import check_claims

# Colour and icon for each outcome. The words are always shown too, so nobody
# has to rely on colour alone.
OUTCOME_STYLES = {
    Outcome.WITHIN_POLICY: ("green", ":material/check_circle:"),
    Outcome.OVER_LIMIT: ("orange", ":material/trending_up:"),
    Outcome.NEEDS_INFO: ("blue", ":material/help:"),
    Outcome.POSSIBLE_DUPLICATE: ("violet", ":material/content_copy:"),
    Outcome.NOT_REIMBURSABLE: ("red", ":material/block:"),
}
STATUS_STYLES = {
    ClaimStatus.NEEDS_REVIEW: ("blue", ":material/hourglass_empty:"),
    ClaimStatus.APPROVED: ("green", ":material/check_circle:"),
    ClaimStatus.REJECTED: ("red", ":material/cancel:"),
}


# ---------- Text ----------

def money(amount: float | None) -> str:
    return "Not decided" if amount is None else f"₹{amount:,.2f}"


def plain(text: str | None) -> str:
    """Show text from a receipt exactly, without treating symbols as formatting."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|$<>~:])", r"\\\1", text or "")


def field_label(name: str) -> str:
    """Turn "gst_amount" into "GST amount"."""
    label = name.replace("_", " ").capitalize()
    return re.sub("gstin", "GSTIN", re.sub(r"\bgst\b", "GST", label, flags=re.I), flags=re.I)


def set_message(text: str) -> None:
    """Remember a message, so that it still shows after the page refreshes."""
    st.session_state.message = text


def show_message() -> None:
    if "message" in st.session_state:
        st.success(st.session_state.pop("message"))


# ---------- Claims ----------

def claim_totals(claim: Claim) -> tuple[float, float, int]:
    """Return (claimed, allowed by the policy, number of lines not decided)."""
    claimed = sum(r.claimed_amount or 0 for r in claim.results)
    allowed = sum(r.allowed_amount or 0 for r in claim.results)
    return claimed, allowed, sum(r.allowed_amount is None for r in claim.results)


def _decisions(results: list[AuditResult]) -> list[tuple]:
    return [(r.receipt_id, r.line_index, r.outcome, r.claimed_amount, r.allowed_amount)
            for r in results]


def audit_all_claims() -> list[str]:
    """Check every claim together, so duplicates and daily caps are found.

    If the result of an approved or rejected claim changes, it goes back to
    Needs Review, because the decision was made on different results.
    Returns the names of the employees whose claims went back.
    """
    claims = load_claims()
    receipts = [receipt for claim in claims for receipt in claim.receipts]
    results = check_claims(receipts, load_policy())

    sent_back = []
    for claim in claims:
        ids = {receipt.id for receipt in claim.receipts}
        new_results = [r for r in results if r.receipt_id in ids]
        if new_results == claim.results:
            continue
        changed = _decisions(new_results) != _decisions(claim.results)
        if changed and claim.status != ClaimStatus.NEEDS_REVIEW:
            claim.status = ClaimStatus.NEEDS_REVIEW
            sent_back.append(claim.employee_name)
        claim.results = new_results
        update_claim(claim.id, claim)
    return sent_back


def sent_back_text(names: list[str]) -> str:
    if not names:
        return ""
    return f" Back to Needs Review because the audit changed: {plain(', '.join(names))}."


# ---------- Audit results ----------

def show_results(receipt: Receipt, results: list[AuditResult]) -> None:
    """Show the outcome of each line of one receipt."""
    for result in results:
        if result.receipt_id != receipt.id:
            continue
        name = "Whole bill"
        if result.line_index is not None and result.line_index < len(receipt.line_items):
            name = receipt.line_items[result.line_index].description or "Unreadable line"
        color, icon = OUTCOME_STYLES[result.outcome]
        with st.container(border=True):
            st.badge(result.outcome.value, color=color, icon=icon)
            st.markdown(f"**{plain(name)}**")
            st.markdown(f"Claimed {money(result.claimed_amount)} · "
                        f"Allowed **{money(result.allowed_amount)}**")
            rule = f" (rule {result.policy_ref})" if result.policy_ref else ""
            st.caption(plain(result.reason + rule))
