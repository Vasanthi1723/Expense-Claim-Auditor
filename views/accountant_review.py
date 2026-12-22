"""Accountants check every employee's claims here, and decide."""

from collections import Counter
from pathlib import Path

import pandas as pd
import streamlit as st

from core.access import (
    AccessError, ClaimRecord, IncompleteClaimError, decide_claim, find_damaged_claims,
    get_original_receipts, link_claim, list_claims, list_employees,
)
from core.auth import User
from core.extractor import get_warnings
from core.models import ClaimStatus, Receipt
from views.claim_parts import (
    close_claim, find_open_receipt, load_open_claim, month_name, open_claim, remove_and_refresh,
    show_correction, show_file, show_history,
)
from views.dashboard import count_problems
from views.review import find_corrections
from views.shared import (
    OUTCOME_STYLES, STATUS_STYLES, claim_totals, field_label, money, plain, set_message,
    show_results,
)
from views.theme import card, page_header

DECISIONS = {
    "Approve": ClaimStatus.APPROVED,
    "Reject": ClaimStatus.REJECTED,
    "Ask for info": ClaimStatus.INFO_REQUESTED,
}
CONFIRMATIONS = {
    ClaimStatus.APPROVED: "approved",
    ClaimStatus.REJECTED: "rejected",
    ClaimStatus.INFO_REQUESTED: "sent back to the employee for information",
}
NO_OWNER, ALL = "Older claims without an account", "All claims"
FILTERS = [*[status.value for status in ClaimStatus], NO_OWNER, ALL]

# These are shown in their own way, or are not useful to an accountant
HIDDEN_FIELDS = {"id", "employee_name", "line_items", "unreadable_fields", "has_receipt"}


def owner_name(record: ClaimRecord) -> str:
    """The username is included, because two people can have the same name."""
    return f"{record.claim.employee_name} ({record.username or 'no account'})"


# ---------- Summary ----------

def show_claim_summary(record: ClaimRecord) -> None:
    claim = record.claim
    claimed, allowed, _ = claim_totals(claim)
    color, icon = STATUS_STYLES[claim.status]
    st.badge(claim.status.value, color=color, icon=icon)
    st.markdown(f"**{plain(owner_name(record))}** · {month_name(claim)} · "
                f"{len(claim.receipts)} receipt(s)")
    st.markdown(f"Claimed **{money(claimed)}** · Allowed by policy **{money(allowed)}**")
    problems: Counter = count_problems(claim)
    with st.container(horizontal=True, gap="small"):
        for outcome, (color, icon) in OUTCOME_STYLES.items():
            if problems[outcome]:
                st.badge(f"{problems[outcome]} {outcome.value}", color=color, icon=icon)


# ---------- One receipt ----------

def _show_value(value) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float):
        return money(value)
    if isinstance(value, list):
        return ", ".join(value)
    return value.strftime("%d %b %Y") if hasattr(value, "strftime") else (
        str(getattr(value, "value", value)))


def _show_extracted(receipt: Receipt) -> None:
    """Show every detail that was read from the receipt or typed by a person."""
    left, right = st.columns(2)
    shown = [(name, getattr(receipt, name)) for name in Receipt.model_fields
             if name not in HIDDEN_FIELDS]
    shown = [(name, value) for name, value in shown if value not in (None, "", [])]
    for position, (name, value) in enumerate(shown):
        (left if position % 2 == 0 else right).markdown(
            f"{field_label(name)}  \n**{plain(_show_value(value))}**")
    if receipt.line_items:
        st.dataframe(pd.DataFrame({
            "Description": [item.description or "Unreadable" for item in receipt.line_items],
            "Amount": [money(item.amount) if item.amount is not None else "Unreadable"
                       for item in receipt.line_items],
            "Kind": [item.kind.value if item.kind else "Not set" for item in receipt.line_items],
        }), hide_index=True, width="stretch")


def _show_receipt(database: Path, user: User, record: ClaimRecord, receipt: Receipt,
                  original: Receipt) -> None:
    with card(f"receipt-{receipt.id}"):
        st.subheader(plain(receipt.vendor or "No vendor name"))
        for warning in get_warnings(receipt):
            st.warning(plain(warning), icon=":material/warning:")
        if receipt.unreadable_fields:
            names = ", ".join(field_label(name) for name in receipt.unreadable_fields)
            st.warning(f"Nobody has confirmed: {names}", icon=":material/visibility_off:")
        file_side, details_side = st.columns([2, 3])
        with file_side:
            show_file(database, user, record.claim, receipt)
        with details_side:
            _show_extracted(receipt)
            corrections = find_corrections(original, receipt)
            if corrections:
                st.caption(f"Corrected by a person: {', '.join(corrections)}")
        st.markdown("**Audit results**")
        show_results(receipt, record.claim.results)
        with st.container(horizontal=True):
            st.button("Correct details", key=f"correct-{receipt.id}", icon=":material/edit:",
                      on_click=open_claim, args=(record, receipt.id))
            with st.popover("Remove"):
                st.write("This deletes the receipt and its details.")
                if st.button("Yes, remove it", key=f"remove-{receipt.id}"):
                    remove_and_refresh(database, user, record, receipt)


# ---------- Deciding ----------

def _decide(database: Path, user: User, record: ClaimRecord, status: ClaimStatus, note: str,
            even_if_incomplete: bool = False) -> None:
    try:
        decide_claim(database, user, record.claim.id, record.version, status, note,
                     even_if_incomplete)
    except IncompleteClaimError as error:
        # Keep the note, so it is not typed again when the approval is confirmed
        st.session_state.unconfirmed = (record.claim.id, record.version, note, error.problems)
        st.rerun()
    except AccessError as error:
        st.error(str(error))
    else:
        st.session_state.pop("unconfirmed", None)
        close_claim()
        set_message(f"{plain(owner_name(record))}: {CONFIRMATIONS[status]}. Decision saved.")
        st.rerun()


def _cancel_approval() -> None:
    st.session_state.pop("unconfirmed", None)


def _confirm_approval(database: Path, user: User, record: ClaimRecord) -> bool:
    """Warn before approving incomplete lines. Returns False if there is nothing to confirm."""
    claim_id, version, note, problems = st.session_state.get("unconfirmed", (None, None, "", []))
    if (claim_id, version) != (record.claim.id, record.version):
        _cancel_approval()  # It was about another claim, or an older version
        return False
    with card("confirm"):
        st.subheader("Approve an incomplete claim?")
        st.warning("These details are incomplete or nobody has checked them:\n\n"
                   + "\n".join(f"- {plain(problem)}" for problem in problems),
                   icon=":material/warning:")
        _, allowed, undecided = claim_totals(record.claim)
        text = f"If you approve now, the employee is paid {money(allowed)}."
        if undecided:
            text += f" {undecided} undecided line(s) are paid as ₹0."
        st.write(text)
        with st.container(horizontal=True):
            st.button("Go back", type="primary", on_click=_cancel_approval)
            if st.button("Approve anyway"):
                _decide(database, user, record, ClaimStatus.APPROVED, note, True)
    return True


def _show_decision(database: Path, user: User, record: ClaimRecord) -> None:
    if _confirm_approval(database, user, record):
        return
    with card("decision"):
        st.subheader("Decision")
        # An earlier comment is in the history. The box starts empty after a reply
        with st.form(f"decision-{record.claim.id}", border=False):
            note = st.text_area("Comment for the employee", height=90, max_chars=1000,
                                placeholder="Reason, or what the employee needs to send")
            pressed = None
            for column, (label, status) in zip(st.columns(3), DECISIONS.items()):
                kind = "primary" if status == ClaimStatus.APPROVED else "secondary"
                if column.form_submit_button(label, type=kind, width="stretch"):
                    pressed = status
        if pressed:
            _decide(database, user, record, pressed, note)


# ---------- Older claims ----------

def _show_link_form(database: Path, user: User, record: ClaimRecord) -> None:
    with card("link"):
        st.subheader("Link to an employee")
        st.caption("This claim was saved before accounts existed, so employees cannot see it. "
                   "Two people can have the same name, so check with the employee first. "
                   "A link cannot be changed later.")
        employees = {employee.username: employee for employee in list_employees(database, user)}
        if not employees:
            st.info("There are no employee accounts yet.")
            return
        with st.form("link-form", border=False):
            username = st.selectbox(
                "Employee account", list(employees), index=None, placeholder="Choose",
                format_func=lambda name: f"{employees[name].full_name} ({name})")
            sure = st.checkbox("I have checked that this claim belongs to this employee")
            if not st.form_submit_button("Link this claim"):
                return
        if not username or not sure:
            st.error("Please choose the employee and tick the box.")
            return
        try:
            updated = link_claim(database, user, record.claim.id, record.version, username)
        except AccessError as error:
            st.error(str(error))
        else:
            open_claim(updated)
            set_message(f"The claim now belongs to {plain(owner_name(updated))}.")
            st.rerun()


# ---------- The page ----------

def _show_claim(database: Path, user: User, record: ClaimRecord) -> None:
    claim = record.claim
    page_header(plain(claim.employee_name), f"Claim for {month_name(claim)}")
    st.button("All claims", icon=":material/arrow_back:", on_click=close_claim)
    with card("claim"):
        show_claim_summary(record)
        employee = next((e for e in list_employees(database, user) if e.id == record.owner_id),
                        None)
        if employee:
            state = "active" if employee.active else "not active"
            st.caption(f"Account: {plain(employee.full_name)} · {plain(employee.username)} · "
                       f"{state}")
        if claim.finance_note:
            st.info(f"**Last comment:** {plain(claim.finance_note)}", icon=":material/comment:")
    if record.owner_id is None:
        _show_link_form(database, user, record)
    originals = {r.id: r for r in get_original_receipts(database, user, claim.id)}
    for receipt in claim.receipts:
        _show_receipt(database, user, record, receipt, originals.get(receipt.id, receipt))
    _show_decision(database, user, record)
    show_history(database, user, claim)


def _matches(record: ClaimRecord, choice: str, search: str) -> bool:
    if choice == NO_OWNER and record.owner_id is not None:
        return False
    if choice not in (NO_OWNER, ALL) and record.claim.status.value != choice:
        return False
    return search.lower() in owner_name(record).lower()


def show_review(database: Path, user: User) -> None:
    record = load_open_claim(database, user)
    if record:
        receipt = find_open_receipt(record)
        if receipt:
            show_correction(database, user, record, receipt)
        else:
            _show_claim(database, user, record)
        return

    page_header("Review claims", "Claims from every employee.")
    damaged = find_damaged_claims(database, user)
    if damaged:
        st.error(f"These saved claims are damaged and cannot be shown: {', '.join(damaged)}")
    records = list_claims(database, user)
    left, right = st.columns(2)
    choice = left.selectbox("Show", FILTERS)
    search = right.text_input("Employee name or username").strip()
    shown = [r for r in records if _matches(r, choice, search)]
    st.caption(f"{len(shown)} of {len(records)} claims")
    if not shown:
        st.info("There are no claims to show here.")
    for record in shown:
        with card(f"claim-{record.claim.id}"):
            show_claim_summary(record)
            st.button("Review", key=f"review-{record.claim.id}", icon=":material/fact_check:",
                      on_click=open_claim, args=(record,))
