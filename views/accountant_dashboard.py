"""An accountant's home page: what is waiting, for every employee."""

from pathlib import Path

import streamlit as st

from core.access import (
    ClaimRecord, find_damaged_claims, list_claims, list_employees, list_finance_head,
)
from core.auth import User
from core.models import ClaimStatus
from views.accountant_review import show_claim_summary
from views.claim_parts import close_claim, open_claim
from views.dashboard import MOST_CLAIMS_SHOWN, count_problems
from views.reports import summarise
from views.shared import money, plain
from views.theme import card, page_header, stat_card


def _show_totals(records: list[ClaimRecord], waiting: list[ClaimRecord]) -> None:
    summary = summarise([record.claim for record in records])
    asked = sum(record.claim.status == ClaimStatus.INFO_REQUESTED for record in records)
    with st.container(key="stats"):
        first, second, third, fourth = st.columns(4)
        with first:
            stat_card("waiting", "To review", len(waiting), f"of {len(records)} claims",
                      ":material/hourglass_empty:")
        with second:
            stat_card("asked", "Info requested", asked, "with employees", ":material/help:")
        with third:
            stat_card("claimed", "Claimed", money(summary["Claimed"].sum()), "all claims",
                      ":material/receipt_long:")
        with fourth:
            stat_card("approved", "Approved", money(summary["Approved"].sum()), "to be paid",
                      ":material/check_circle:")


def _show_notices(database: Path, user: User, records: list[ClaimRecord]) -> None:
    damaged = find_damaged_claims(database, user)
    if damaged:
        st.error(f"These saved claims are damaged and cannot be shown: {', '.join(damaged)}")
    for name, month in list_finance_head(database, user):
        st.warning(f"{plain(name)}: expenses for {month} also need the finance head's approval "
                   "(rule P12).", icon=":material/supervisor_account:")
    inactive = sum(not employee.active for employee in list_employees(database, user))
    if inactive:
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f":material/person_add: **{inactive}** employee account(s) not active")
            if st.button("Open Employees"):
                st.switch_page(st.session_state.employees_page)
    unowned = sum(record.owner_id is None for record in records)
    if unowned:
        st.markdown(f":material/link_off: **{unowned}** older claim(s) without an account. "
                    "Open one in Review claims to link it.")


def show_dashboard(database: Path, user: User) -> None:
    page_header("Accountant dashboard", "Claims from every employee.")
    records = list_claims(database, user)
    if records:
        waiting = [r for r in records if r.claim.status == ClaimStatus.NEEDS_REVIEW]
        waiting.sort(key=lambda record: -count_problems(record.claim).total())
        _show_totals(records, waiting)
    _show_notices(database, user, records)
    if not records:
        st.info("There are no claims yet.")
        return

    with card("attention"):
        st.subheader("Waiting for your review")
        if not waiting:
            st.success("Nothing is waiting for you.")
        for position, record in enumerate(waiting[:MOST_CLAIMS_SHOWN]):
            if position > 0:
                st.divider()
            show_claim_summary(record)
            if st.button("Review", key=f"review-{record.claim.id}", icon=":material/fact_check:"):
                open_claim(record)
                st.switch_page(st.session_state.review_page)
        if len(waiting) > MOST_CLAIMS_SHOWN:
            st.caption(f"And {len(waiting) - MOST_CLAIMS_SHOWN} more waiting.")
    if st.button("See all claims", icon=":material/folder_open:"):
        close_claim()
        st.switch_page(st.session_state.review_page)
