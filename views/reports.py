"""Month-end totals and CSV download."""

import pandas as pd
import streamlit as st

from core.database import load_claims
from core.models import Claim, ClaimStatus
from core.reports import create_csv
from views.shared import claim_totals, money


def summarise(claims: list[Claim]) -> pd.DataFrame:
    """One row for each claim. Only approved claims have an approved amount."""
    rows = []
    for claim in claims:
        claimed, allowed, _ = claim_totals(claim)
        rows.append({
            "Employee": claim.employee_name, "Month": claim.month, "Status": claim.status.value,
            "Claimed": claimed, "Allowed by policy": allowed,
            "Approved": allowed if claim.status == ClaimStatus.APPROVED else 0.0,
        })
    return pd.DataFrame(rows)


def show_reports_page(claims: list[Claim], make_csv) -> None:
    """make_csv(claims, month) returns the CSV data. The month is None for all months."""
    st.title("Reports")
    if not claims:
        st.info("There are no claims to report yet.")
        return

    months = sorted({claim.month for claim in claims}, reverse=True)
    month = st.selectbox("Month", ["All months", *months])
    if month != "All months":
        claims = [claim for claim in claims if claim.month == month]

    summary = summarise(claims)
    left, right = st.columns(2)
    left.metric("Claimed", money(summary["Claimed"].sum()), border=True)
    right.metric("Approved", money(summary["Approved"].sum()), border=True)
    waiting = int((summary["Status"] == ClaimStatus.NEEDS_REVIEW.value).sum())
    if waiting:
        st.caption(f"{waiting} claim(s) are still waiting for a decision.")

    amount = st.column_config.NumberColumn(format="₹%.2f")
    st.dataframe(summary, hide_index=True, width="stretch", column_config={
        "Claimed": amount, "Allowed by policy": amount, "Approved": amount})

    name = "all-months" if month == "All months" else month
    st.download_button("Download CSV report", make_csv(claims, None if month == "All months" else month),
                       f"expense-report-{name}.csv",
                       "text/csv", type="primary", width="stretch")


def show_reports():
    show_reports_page(load_claims(), lambda claims, month: create_csv(claims))
