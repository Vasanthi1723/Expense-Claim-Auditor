"""Accountants check every employee's claims here, and decide."""

from pathlib import Path

import streamlit as st

from core.access import (
    AccessError, ClaimRecord, IncompleteClaimError, decide_claim, find_damaged_claims,
    get_original_receipts, link_claim, list_claims, list_employees,
)
from core.auth import User
from core.extractor import get_warnings
from core.models import ClaimStatus, Receipt
from views.claim_parts import (
    claim_number, close_claim, filter_claims, find_open_receipt, first_rows, load_open_claim,
    month_name, newest_first, open_claim, remove_and_refresh, show_correction, show_extracted,
    show_file, show_history, show_more_button, submitted_day,
)
from views.dashboard import count_problems
from views.review import find_corrections
from views.shared import (
    OUTCOME_STYLES, STATUS_STYLES, claim_totals, field_label, money, plain, set_message,
    show_results,
)
from views.theme import Table, card, empty_state, page_header, show_facts, split, trail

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
FILTERS = {
    **{status.value: lambda record, status=status: record.claim.status == status
       for status in ClaimStatus},
    NO_OWNER: lambda record: record.owner_id is None,
    ALL: lambda record: True,
}
PENDING_FILTERS = {
    "All pending claims": lambda record: True,
    "With audit findings": lambda record: count_problems(record.claim).total() > 0,
    "Without audit findings": lambda record: count_problems(record.claim).total() == 0,
    NO_OWNER: FILTERS[NO_OWNER],
}
DECISION_ICONS = {
    ClaimStatus.APPROVED: ":material/check_circle:",
    ClaimStatus.REJECTED: ":material/cancel:",
    ClaimStatus.INFO_REQUESTED: ":material/help:",
}

# The two lists. Each remembers its own open claim
ALL_LIST, PENDING_LIST = "all", "pending"


def owner_name(record: ClaimRecord) -> str:
    """The username is included, because two people can have the same name."""
    return f"{record.claim.employee_name} ({record.username or 'no account'})"


# ---------- Summary ----------

def _problem_badges(record: ClaimRecord) -> str:
    """The lines that are not within policy, counted by outcome."""
    problems = count_problems(record.claim)
    return " ".join(f":{color}-badge[{icon} {problems[outcome]} {outcome.value}]"
                    for outcome, (color, icon) in OUTCOME_STYLES.items() if problems[outcome])


def most_urgent_first(records: list[ClaimRecord]) -> list[ClaimRecord]:
    """The claims with the most problems first. Newer claims come first when it is equal."""
    return sorted(newest_first(records), key=lambda r: -count_problems(r.claim).total())


def show_claims_table(name: str, records: list[ClaimRecord]) -> bool:
    """List claims in the given order. Returns True after Review opened one of them."""
    table = Table(name, {"Claim ID": 1.4, "Employee": 2, "Submitted": 1.2, "Amount": 1.2,
                         "Status": 1.5, "": 1}, numbers=("Amount",))
    opened = False
    for record in records:
        claim = record.claim
        color, icon = STATUS_STYLES[claim.status]
        number, employee, day, amount, status, action = table.row(
            claim.id, _problem_badges(record))
        number.markdown(f"**{plain(claim_number(claim))}**")
        employee.markdown(plain(owner_name(record)))
        day.markdown(submitted_day(claim))
        amount.markdown(f"**{money(claim_totals(claim)[0])}**")
        status.badge(claim.status.value, color=color, icon=icon)
        opened |= action.button("Review", key=f"{name}-{claim.id}", width="stretch",
                                on_click=open_claim, args=(record,))
    return opened


# ---------- One receipt ----------

def _show_receipt(database: Path, user: User, record: ClaimRecord, receipt: Receipt,
                  original: Receipt) -> None:
    with card(f"receipt-{receipt.id}"):
        st.subheader(plain(receipt.vendor or "No vendor name"))
        for warning in get_warnings(receipt):
            st.warning(plain(warning), icon=":material/warning:")
        if receipt.unreadable_fields:
            names = ", ".join(field_label(name) for name in receipt.unreadable_fields)
            st.warning(f"Nobody has confirmed: {names}", icon=":material/visibility_off:")
        file_side, details_side = split(f"receipt-{receipt.id}", [2, 3])
        with file_side:
            st.markdown("**Receipt**")
            show_file(database, user, record.claim, receipt)
        with details_side:
            st.markdown("**Expense details**")
            show_extracted(receipt)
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
                with column, st.container(key=f"decide-{status.name.lower()}"):
                    if st.form_submit_button(label, type=kind, width="stretch",
                                             icon=DECISION_ICONS[status]):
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
    pending = st.session_state.get("claim_list") == PENDING_LIST
    trail("Pending Review" if pending else "All Claims", plain(claim_number(claim)),
          back="Back to the list", on_click=close_claim)
    page_header(plain(claim.employee_name), f"Claim for {month_name(claim)}")
    claimed, allowed, undecided = claim_totals(claim)
    color, icon = STATUS_STYLES[claim.status]
    with card("claim"):
        show_facts({
            "Status": f":{color}-badge[{icon} {claim.status.value}]",
            "Submitted": submitted_day(claim),
            "Receipts": str(len(claim.receipts)),
            "Claimed": f"**{money(claimed)}**",
            "Allowed by policy": f"**{money(allowed)}**",
        })
        st.markdown(_problem_badges(record) or "Every line is within policy.")
        if undecided:
            st.caption(f"{undecided} line(s) need more details. They count as ₹0 until then.")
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
    decision_side, history_side = split("decision", [3, 2])
    with decision_side:
        _show_decision(database, user, record)
    with history_side:
        show_history(database, user, claim)


def _search_text(record: ClaimRecord) -> str:
    return f"{owner_name(record)} {claim_number(record.claim)}"


def _show_open_claim(database: Path, user: User, claim_list: str) -> bool:
    """Show the open claim or receipt. Returns False when the list should be shown."""
    if st.session_state.get("claim_list", claim_list) != claim_list:
        close_claim()  # It was opened from the other list
        _cancel_approval()
    st.session_state.claim_list = claim_list
    record = load_open_claim(database, user)
    if not record:
        return False
    receipt = find_open_receipt(record)
    if receipt:
        show_correction(database, user, record, receipt)
    else:
        _show_claim(database, user, record)
    return True


def _show_damaged(database: Path, user: User) -> None:
    damaged = find_damaged_claims(database, user)
    if damaged:
        st.error(f"These saved claims are damaged and cannot be shown: {', '.join(damaged)}",
                 icon=":material/error:")


def _show_list(name: str, records: list[ClaimRecord], choices: dict, first: str) -> None:
    shown = filter_claims(name, records, choices, _search_text, "Employee name or username",
                          "Name, username or claim ID", first)
    if shown:
        show_claims_table(name, first_rows(name, shown))
        show_more_button(name, shown)
    else:
        with card("no-match"):
            empty_state("match", "There are no claims to show here",
                        "Try another search or filter.", ":material/search_off:")


def show_review(database: Path, user: User, first: str = ClaimStatus.NEEDS_REVIEW.value) -> None:
    """Every claim, with filters. first is the filter that is chosen at the start."""
    if _show_open_claim(database, user, ALL_LIST):
        return
    page_header("All Claims", "Claims from every employee.")
    _show_damaged(database, user)
    _show_list("all", newest_first(list_claims(database, user)), FILTERS, first)


def show_all_claims(database: Path, user: User) -> None:
    show_review(database, user, first=ALL)


def show_pending(database: Path, user: User) -> None:
    """Only the claims that wait for a decision. The ones with the most problems are first."""
    if _show_open_claim(database, user, PENDING_LIST):
        return
    page_header("Pending Review", "Claims with the most audit findings come first.")
    _show_damaged(database, user)
    waiting = most_urgent_first([record for record in list_claims(database, user)
                                 if record.claim.status == ClaimStatus.NEEDS_REVIEW])
    if not waiting:
        with card("nothing-waiting"):
            empty_state("waiting", "Nothing is waiting for you", "Every claim has been looked at.",
                        ":material/task_alt:")
        return
    findings = sum(count_problems(record.claim).total() > 0 for record in waiting)
    with card("queue"):
        show_facts({
            "Waiting for a decision": f"**{len(waiting)}**",
            "Amount waiting": f"**{money(sum(claim_totals(r.claim)[0] for r in waiting))}**",
            "With audit findings": f"**{findings}**",
        })
    _show_list("pending", waiting, PENDING_FILTERS, "All pending claims")
