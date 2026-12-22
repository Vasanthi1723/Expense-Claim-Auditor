"""An accountant's home page: what is waiting, and the figures for every employee."""

from pathlib import Path

import streamlit as st

from core.access import (
    ClaimRecord, find_damaged_claims, list_claims, list_employees, list_finance_head,
)
from core.auth import User
from core.models import ClaimStatus
from views.accountant_review import ALL_LIST, PENDING_LIST, most_urgent_first, show_claims_table
from views.charts import show_month_chart, show_status_chart
from views.claim_parts import close_claim, newest_first
from views.dashboard import MOST_CLAIMS_SHOWN
from views.reports import summarise
from views.shared import money, plain
from views.theme import card, empty_state, page_header, page_header_with_button, split, stat_row


def _show_totals(records: list[ClaimRecord]) -> None:
    summary = summarise([record.claim for record in records])

    def total(status: ClaimStatus) -> tuple[int, str]:
        """Return how many claims have this status, and how much they claim."""
        rows = summary[summary["Status"] == status.value]
        return len(rows), money(rows["Claimed"].sum())

    pending, pending_amount = total(ClaimStatus.NEEDS_REVIEW)
    rejected, rejected_amount = total(ClaimStatus.REJECTED)
    asked, asked_amount = total(ClaimStatus.INFO_REQUESTED)
    stat_row([
        ("total", "Total claims", len(records), "from every employee",
         ":material/receipt_long:", "blue"),
        ("pending", "Pending review", pending, f"{pending_amount} waiting",
         ":material/hourglass_empty:", "blue"),
        ("approved", "Approved", total(ClaimStatus.APPROVED)[0],
         f"{money(summary['Approved'].sum())} to be paid", ":material/check_circle:", "green"),
        ("rejected", "Rejected", rejected, f"{rejected_amount} not paid",
         ":material/cancel:", "red"),
        ("asked", "Info requested", asked, f"{asked_amount} with employees",
         ":material/help:", "orange"),
        ("claimed", "Total claimed", money(summary["Claimed"].sum()), "all claims",
         ":material/payments:", "blue"),
    ])


def _show_notices(database: Path, user: User, records: list[ClaimRecord]) -> None:
    damaged = find_damaged_claims(database, user)
    if damaged:
        st.error(f"These saved claims are damaged and cannot be shown: {', '.join(damaged)}",
                 icon=":material/error:")
    for name, month in list_finance_head(database, user):
        st.warning(f"{plain(name)}: expenses for {month} also need the finance head's approval "
                   "(rule P12).", icon=":material/supervisor_account:")
    inactive = sum(not employee.active for employee in list_employees(database, user))
    unowned = sum(record.owner_id is None for record in records)
    if not inactive and not unowned:
        return
    with card("alerts"):
        if inactive:
            with st.container(horizontal=True, vertical_alignment="center"):
                st.markdown(f":material/person_add: **{inactive}** employee account(s) not active")
                if st.button("Open Employees"):
                    st.switch_page(st.session_state.employees_page)
        if unowned:
            st.markdown(f":material/link_off: **{unowned}** older claim(s) without an account. "
                        "Open one in All Claims to link it.")


def _go_to(page: str, claim_list: str) -> None:
    st.session_state.claim_list = claim_list
    st.switch_page(st.session_state[page])


def show_dashboard(database: Path, user: User) -> None:
    title, subtitle = "Accountant dashboard", "Claims from every employee."
    records = list_claims(database, user)
    if not records:
        page_header(title, subtitle)
        _show_notices(database, user, records)
        with card("no-claims"):
            empty_state("dashboard", "There are no claims yet",
                        "Claims appear here after employees submit them.", ":material/inbox:")
        return
    if page_header_with_button(title, subtitle, "See all claims", ":material/folder_open:"):
        close_claim()
        _go_to("all_claims_page", ALL_LIST)
    _show_totals(records)
    _show_notices(database, user, records)

    st.subheader("Waiting for your review")
    waiting = most_urgent_first(
        [r for r in records if r.claim.status == ClaimStatus.NEEDS_REVIEW])
    if not waiting:
        with card("nothing-waiting"):
            empty_state("waiting", "Nothing is waiting for you", "Every claim has been looked at.",
                        ":material/task_alt:")
    elif show_claims_table("waiting", waiting[:MOST_CLAIMS_SHOWN]):
        _go_to("review_page", PENDING_LIST)
    if len(waiting) > MOST_CLAIMS_SHOWN:
        st.caption(f"And {len(waiting) - MOST_CLAIMS_SHOWN} more waiting.")

    claims = [record.claim for record in records]
    left, right = split("charts", [1, 1])
    with left, card("status-chart"):
        st.subheader("Claims by status")
        show_status_chart(claims)
    with right, card("month-chart"):
        st.subheader("Claimed and approved by month")
        show_month_chart(claims)

    st.subheader("Recent submissions")
    if show_claims_table("recent", newest_first(records)[:MOST_CLAIMS_SHOWN]):
        _go_to("all_claims_page", ALL_LIST)
