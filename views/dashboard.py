"""Home page: a short summary, and the claims that need attention."""

from collections import Counter

import streamlit as st

from core.database import find_damaged_claims, load_claims, load_policy
from core.models import Claim, ClaimStatus, Outcome
from core.rules import employees_needing_finance_head
from views.reports import summarise
from views.shared import OUTCOME_STYLES, money, plain
from views.theme import card, page_header, stat_card

MOST_CLAIMS_SHOWN = 5


def count_problems(claim: Claim) -> Counter:
    """Count the lines that are not within policy, for each outcome."""
    return Counter(r.outcome for r in claim.results if r.outcome != Outcome.WITHIN_POLICY)


def find_waiting_claims(claims: list[Claim]) -> list[Claim]:
    """Return the undecided claims, with the most problems first."""
    waiting = [claim for claim in claims if claim.status == ClaimStatus.NEEDS_REVIEW]
    return sorted(waiting, key=lambda claim: -count_problems(claim).total())


def _show_summary(claims: list[Claim], waiting: list[Claim]) -> None:
    summary = summarise(claims)
    problems = sum(count_problems(claim).total() for claim in waiting)
    with st.container(key="stats"):
        first, second, third, fourth = st.columns(4)
        with first:
            stat_card("waiting", "Waiting", len(waiting), f"of {len(claims)} saved claims",
                      ":material/hourglass_empty:")
        with second:
            stat_card("problems", "Flagged lines", problems, "in waiting claims",
                      ":material/flag:")
        with third:
            stat_card("claimed", "Claimed", money(summary["Claimed"].sum()), "all saved claims",
                      ":material/receipt_long:")
        with fourth:
            stat_card("approved", "Approved", money(summary["Approved"].sum()),
                      "in approved claims", ":material/check_circle:")


def _show_waiting_claim(claim: Claim) -> None:
    claimed = summarise([claim])["Claimed"].sum()
    st.markdown(f"**{plain(claim.employee_name)}** · {claim.month} · {money(claimed)}")
    problems = count_problems(claim)
    with st.container(horizontal=True, gap="small"):
        for outcome, (color, icon) in OUTCOME_STYLES.items():
            if problems[outcome]:
                st.badge(f"{problems[outcome]} {outcome.value}", color=color, icon=icon)
        if not problems:
            st.badge("No problems found", color="green", icon=":material/check_circle:")


def _show_attention(claims: list[Claim], waiting: list[Claim]) -> None:
    with card("attention"):
        st.subheader("Needs your attention")
        receipts = [receipt for claim in claims for receipt in claim.receipts]
        for name, month in employees_needing_finance_head(receipts, load_policy()):
            st.warning(f"{plain(name)}'s expenses for {month} also need the finance head's "
                       "approval (rule P12).", icon=":material/supervisor_account:")
        if not waiting:
            st.success("Every claim has been decided.")
            return

        for position, claim in enumerate(waiting[:MOST_CLAIMS_SHOWN]):
            if position > 0:
                st.divider()
            _show_waiting_claim(claim)
        hidden = len(waiting) - MOST_CLAIMS_SHOWN
        if hidden > 0:
            st.caption(f"And {hidden} more waiting.")
        if st.button("Open Finance review", icon=":material/fact_check:"):
            st.switch_page(st.session_state.review_page)


def show_dashboard():
    page_header("Dashboard", "See what is waiting, then decide in Finance review.")
    if st.button("Upload receipt", type="primary", icon=":material/upload_file:"):
        st.switch_page(st.session_state.upload_page)

    damaged = find_damaged_claims()
    if damaged:
        st.error(f"These saved claims are damaged and cannot be shown: {', '.join(damaged)}")
    claims = load_claims()
    if not claims:
        st.info("There are no claims yet. Upload a receipt to start.")
        return
    waiting = find_waiting_claims(claims)
    _show_summary(claims, waiting)
    _show_attention(claims, waiting)
