"""Month-end totals and CSV download."""

import pandas as pd
import streamlit as st

from core.database import load_claims
from core.models import Claim, ClaimStatus
from core.reports import create_csv
from views.shared import claim_totals, money
from views.theme import card, page_header, show_facts, split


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
    from views.charts import show_month_chart, show_status_chart  # They use summarise too

    page_header("Reports", "Totals for the month, and a file for payroll or accounts.")
    if not claims:
        st.info("There are no claims to report yet.", icon=":material/inbox:")
        return

    months = sorted({claim.month for claim in claims}, reverse=True)
    month = split("report-month", [1, 2])[0].selectbox("Month", ["All months", *months])
    if month != "All months":
        claims = [claim for claim in claims if claim.month == month]
    summary = summarise(claims)

    left, right = split("report-totals", [1, 1])
    with left, card("total-claimed"):
        st.metric(":material/payments: Claimed", money(summary["Claimed"].sum()))
    with right, card("total-approved"):
        st.metric(":material/check_circle: Approved", money(summary["Approved"].sum()))
    counts = summary["Status"].value_counts()
    with card("report-counts"):
        show_facts({"Total claims": f"**{len(claims)}**"} | {
            status.value: f"**{counts.get(status.value, 0)}**" for status in ClaimStatus})
        waiting = counts.get(ClaimStatus.NEEDS_REVIEW.value, 0)
        if waiting:
            st.caption(f"{waiting} claim(s) are still waiting for a decision.")

    left, right = split("report-charts", [1, 1])
    with left, card("status-chart"):
        st.subheader("Claims by status")
        show_status_chart(claims)
    with right, card("month-chart"):
        st.subheader("Claimed and approved by month")
        show_month_chart(claims)

    with card("report-claims"):
        st.subheader("Claims in this report")
        amount = st.column_config.NumberColumn(format="₹%.2f")
        st.dataframe(summary, hide_index=True, width="stretch", column_config={
            "Claimed": amount, "Allowed by policy": amount, "Approved": amount})

    name = "all-months" if month == "All months" else month
    with card("export"):
        st.subheader("Export")
        st.caption("Every line of these claims, for a spreadsheet: the bill, the amounts, "
                   "the audit result and the status.")
        st.download_button(
            "Download CSV report", make_csv(claims, None if month == "All months" else month),
            f"expense-report-{name}.csv", "text/csv", type="primary", icon=":material/download:")


def show_reports():
    show_reports_page(load_claims(), lambda claims, month: create_csv(claims))
