"""Small charts for the accountant pages. They only show figures from saved claims."""

import altair as alt
import pandas as pd
import streamlit as st

from core.models import Claim, ClaimStatus
from views.reports import summarise

BLUE, TEAL, INK, GRID = "#2563A8", "#0F9D8A", "#1F2937", "#E2E8F0"


def _show(chart) -> None:
    st.altair_chart(chart.properties(background="#FFFFFF"), height=210, width="stretch")


def show_status_chart(claims: list[Claim]) -> None:
    """How many claims have each status. Every bar has its number beside it."""
    counts = pd.DataFrame({
        "Status": [status.value for status in ClaimStatus],
        "Claims": [sum(claim.status == status for claim in claims) for status in ClaimStatus]})
    longest = max(counts["Claims"].max(), 1) * 1.1  # Leaves room for the number
    bars = alt.Chart(counts).encode(
        x=alt.X("Claims", axis=None, scale=alt.Scale(domain=[0, longest])),
        y=alt.Y("Status", sort=None, title=None,
                axis=alt.Axis(ticks=False, domain=False, labelColor=INK, labelLimit=140)),
        tooltip=["Status", "Claims"])
    _show(bars.mark_bar(color=BLUE, size=16, cornerRadiusEnd=4)
          + bars.mark_text(align="left", dx=6, color=INK).encode(text="Claims"))


def show_month_chart(claims: list[Claim], most: int = 6) -> None:
    """Claimed and approved amounts for the latest months."""
    months = summarise(claims).groupby("Month")[["Claimed", "Approved"]].sum().tail(most)
    months.index = [pd.Timestamp(month).strftime("%b %Y") for month in months.index]
    amounts = months.rename_axis("Month").reset_index().melt(
        "Month", var_name="Amount", value_name="Rupees")
    _show(
        alt.Chart(amounts).mark_bar(cornerRadiusEnd=4).encode(
            x=alt.X("Month", sort=None, title=None,
                    axis=alt.Axis(labelAngle=0, ticks=False, labelColor=INK)),
            xOffset=alt.XOffset("Amount", sort=["Claimed", "Approved"],
                                scale=alt.Scale(paddingInner=0.1)),
            y=alt.Y("Rupees", title=None, axis=alt.Axis(
                format="~s", labelExpr="'₹' + datum.label", tickCount=4, gridColor=GRID,
                domain=False, ticks=False, labelColor=INK)),
            color=alt.Color("Amount", title=None, legend=alt.Legend(orient="top"),
                            scale=alt.Scale(domain=["Claimed", "Approved"], range=[BLUE, TEAL])),
            tooltip=["Month", "Amount", alt.Tooltip("Rupees", format=",.2f")]))
