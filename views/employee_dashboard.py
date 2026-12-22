"""An employee's home page: what they need to do, and their totals."""

from pathlib import Path

import streamlit as st

from core.access import ClaimRecord, list_claims
from core.auth import User
from core.models import ClaimStatus
from views.claim_parts import open_claim
from views.employee_claims import show_claim_summary
from views.reports import summarise
from views.shared import money, plain
from views.theme import card, page_header, stat_card


def _show_totals(records: list[ClaimRecord]) -> None:
    summary = summarise([record.claim for record in records])
    count = [record.claim.status for record in records].count
    with st.container(key="stats"):
        first, second, third, fourth = st.columns(4)
        with first:
            stat_card("reply", "Your reply", count(ClaimStatus.INFO_REQUESTED), "claims need it",
                      ":material/help:")
        with second:
            stat_card("review", "In review", count(ClaimStatus.NEEDS_REVIEW), "with accountant",
                      ":material/hourglass_empty:")
        with third:
            stat_card("claimed", "Claimed", money(summary["Claimed"].sum()), "all your claims",
                      ":material/receipt_long:")
        with fourth:
            stat_card("approved", "Approved", money(summary["Approved"].sum()), "to be paid",
                      ":material/check_circle:")


def show_dashboard(database: Path, user: User) -> None:
    page_header(f"Hello, {plain(user.full_name)}", "Submit receipts and follow your claims.")
    if st.button("Submit a receipt", type="primary", icon=":material/upload_file:"):
        st.switch_page(st.session_state.submit_page)

    records = list_claims(database, user)
    if not records:
        st.info("You have no claims yet. Submit a receipt to start.")
        return
    _show_totals(records)

    waiting = [r for r in records if r.claim.status == ClaimStatus.INFO_REQUESTED]
    with card("attention"):
        st.subheader("Needs your reply")
        if not waiting:
            st.success("Nothing to do. The accountant has not asked for more information.")
        for position, record in enumerate(waiting):
            if position > 0:
                st.divider()
            show_claim_summary(record)
            if st.button("Reply", key=f"reply-{record.claim.id}", icon=":material/reply:"):
                open_claim(record)
                st.switch_page(st.session_state.claims_page)
    if st.button("See all my claims", icon=":material/folder_open:"):
        st.session_state.pop("open_claim", None)
        st.switch_page(st.session_state.claims_page)
