"""An employee's home page: their totals, what they need to do, and recent claims."""

from pathlib import Path

import streamlit as st

from core.access import ClaimRecord, list_claims, list_events
from core.auth import User
from core.models import ClaimStatus
from views.claim_parts import (
    claim_number, newest_first, open_claim, show_comment, show_event,
)
from views.employee_claims import show_claims_table
from views.reports import summarise
from views.shared import money, plain
from views.theme import card, empty_state, page_header_with_button, stat_row

MOST_RECENT_SHOWN = 5
MOST_EVENTS_SHOWN = 4


def _show_totals(records: list[ClaimRecord]) -> None:
    summary = summarise([record.claim for record in records])

    def total(status: ClaimStatus) -> tuple[int, str]:
        """Return how many claims have this status, and how much they claim."""
        rows = summary[summary["Status"] == status.value]
        return len(rows), money(rows["Claimed"].sum())

    pending, pending_amount = total(ClaimStatus.NEEDS_REVIEW)
    rejected, rejected_amount = total(ClaimStatus.REJECTED)
    asked, _ = total(ClaimStatus.INFO_REQUESTED)
    figures = [
        ("submitted", "Total submitted", money(summary["Claimed"].sum()),
         f"{len(records)} claim(s)", ":material/receipt_long:", "blue"),
        ("pending", "Pending", pending, f"{pending_amount} in review",
         ":material/hourglass_empty:", "blue"),
        ("approved", "Approved", total(ClaimStatus.APPROVED)[0],
         f"{money(summary['Approved'].sum())} to be paid", ":material/check_circle:", "green"),
        ("rejected", "Rejected", rejected, f"{rejected_amount} not paid",
         ":material/cancel:", "red"),
        ("asked", "Info requested", asked, "need your reply", ":material/help:", "orange"),
    ]
    stat_row(figures)


def _show_waiting(records: list[ClaimRecord]) -> None:
    waiting = [r for r in records if r.claim.status == ClaimStatus.INFO_REQUESTED]
    if not waiting:
        st.caption(":material/task_alt: Nothing to do. The accountant has not asked for more "
                   "information.")
        return
    with card("attention"):
        st.subheader("Needs your reply")
        for record in waiting:
            left, right = st.columns([5, 1], vertical_alignment="center")
            with left:
                st.markdown(f"**{plain(claim_number(record.claim))}**")
                show_comment(record.claim)
            if right.button("Reply", key=f"reply-{record.claim.id}", icon=":material/reply:",
                            type="primary", width="stretch"):
                open_claim(record)
                st.switch_page(st.session_state.claims_page)


def _show_activity(database: Path, user: User, records: list[ClaimRecord]) -> None:
    """The latest things that happened to the newest claims."""
    events = [(event, claim_number(record.claim)) for record in records
              for event in list_events(database, user, record.claim.id)]
    events.sort(key=lambda item: item[0].created_at, reverse=True)
    with card("activity"):
        st.subheader("Recent activity")
        for number, (event, about) in enumerate(events[:MOST_EVENTS_SHOWN]):
            show_event(f"activity-{number}", event, about)


def show_dashboard(database: Path, user: User) -> None:
    if page_header_with_button(f"Hello, {plain(user.full_name)}",
                               "Submit expenses and follow your claims.",
                               "Submit new expense", ":material/add:"):
        st.switch_page(st.session_state.submit_page)

    records = list_claims(database, user)
    if not records:
        with card("no-claims"):
            empty_state("dashboard", "You have no claims yet",
                        "Submit your first expense to start.", ":material/inbox:")
        return
    _show_totals(records)
    _show_waiting(records)

    st.subheader("Recent claims")
    recent = newest_first(records)[:MOST_RECENT_SHOWN]
    if show_claims_table("recent", recent):
        st.switch_page(st.session_state.claims_page)
    if st.button("See all my claims", icon=":material/folder_open:"):
        st.session_state.pop("open_claim", None)
        st.switch_page(st.session_state.claims_page)
    _show_activity(database, user, recent)
