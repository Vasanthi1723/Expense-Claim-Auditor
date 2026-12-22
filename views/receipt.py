"""Check and correct one receipt, then see its audit results."""

from datetime import date

import pandas as pd
import streamlit as st
from pydantic import ValidationError

from core.database import delete_claim, get_claim_by_id, update_claim
from core.extractor import get_warnings
from core.models import Category, Claim, ItemKind, LineItem, Receipt
from views.shared import (
    audit_all_claims, field_label, plain, sent_back_text, set_message, show_results,
)

MEAL_TYPES = ["Breakfast", "Lunch", "Dinner", "Snack"]
CATEGORIES_WITH_DETAILS = (Category.HOTEL, Category.MEAL, Category.CLIENT_MEAL,
                           Category.INTERCITY_TRAVEL, Category.LAUNDRY)


# ---------- Line items ----------

def lines_to_table(items: list[LineItem]) -> pd.DataFrame:
    return pd.DataFrame({
        "Description": pd.Series([item.description for item in items], dtype="object"),
        "Amount": pd.Series([item.amount for item in items], dtype="float"),
        "Kind": pd.Series([item.kind.value if item.kind else None for item in items],
                          dtype="object"),
    })


def table_to_lines(table: pd.DataFrame) -> list[LineItem]:
    """Blank rows are ignored. A missing amount stays None, never zero.

    A missing kind becomes Other, so the rules ask a person to choose one.
    """
    items = []
    for description, amount, kind in zip(table["Description"], table["Amount"], table["Kind"]):
        description = "" if pd.isna(description) else str(description).strip()
        amount = None if pd.isna(amount) else float(amount)
        if description or amount is not None:
            kind = ItemKind.OTHER if pd.isna(kind) else ItemKind(kind)
            items.append(LineItem(description=description, amount=amount, kind=kind))
    return items


# ---------- Input boxes. Each returns None when it is left blank ----------

class Inputs:
    """Draws input boxes for one receipt and collects what the user enters."""

    def __init__(self, receipt: Receipt):
        self.receipt = receipt
        self.values = {}

    def _options(self, name, label):
        return {"label": label or field_label(name), "key": f"{self.receipt.id}-{name}"}

    def text(self, name, label=None, **options):
        value = st.text_input(value=getattr(self.receipt, name) or "",
                              **self._options(name, label), **options)
        self.values[name] = value.strip() or None

    def amount(self, name, label=None):
        value = getattr(self.receipt, name)
        self.values[name] = st.number_input(
            value=None if value is None else float(value), min_value=0.0, step=1.0,
            format="%.2f", **self._options(name, label))

    def whole_number(self, name, label=None):
        self.values[name] = st.number_input(
            value=getattr(self.receipt, name), min_value=0, step=1, **self._options(name, label))

    def day(self, name, label=None):
        value = getattr(self.receipt, name)
        self.values[name] = st.date_input(
            value=value, format="DD/MM/YYYY",
            min_value=min(value or date.max, date(2000, 1, 1)),
            max_value=max(value or date.min, date(2100, 12, 31)), **self._options(name, label))

    def choice(self, name, choices, label=None, show=str):
        value = getattr(self.receipt, name)
        if value is not None and value not in choices:
            choices = [*choices, value]
        self.values[name] = st.selectbox(
            options=choices, index=None if value is None else choices.index(value),
            format_func=show, placeholder="Choose", **self._options(name, label))


def show_inputs(receipt: Receipt) -> dict:
    """Show the boxes that matter for this category. Hidden fields keep their values."""
    inputs = Inputs(receipt)
    st.markdown("**Bill details**")
    left, right = st.columns(2)
    with left:
        inputs.text("vendor")
        inputs.day("expense_date", "Date")
        inputs.text("city", help="Write the city in English, because hotel and meal limits use it.")
    with right:
        inputs.text("bill_number")
        inputs.choice("category", list(Category), show=lambda c: c.value)
        inputs.text("business_purpose", "Trip, client or project")

    st.markdown("**Line items**")
    table = st.data_editor(
        lines_to_table(receipt.line_items), num_rows="dynamic", hide_index=True, width="stretch",
        key=f"{receipt.id}-lines",
        column_config={
            "Amount": st.column_config.NumberColumn("Amount (₹)", format="%.2f"),
            "Kind": st.column_config.SelectboxColumn(options=[kind.value for kind in ItemKind]),
        })
    inputs.values["line_items"] = table_to_lines(table)

    st.markdown("**Amounts**")
    before, gst, total = st.columns(3)
    with before:
        inputs.amount("amount_before_gst", "Before GST (₹)")
    with gst:
        inputs.amount("gst_amount", "GST (₹)")
    with total:
        inputs.amount("total_amount", "Total (₹)")

    category = inputs.values["category"]
    if category in CATEGORIES_WITH_DETAILS:
        st.markdown(f"**{category.value} details**")
    if category == Category.HOTEL:
        left, right = st.columns(2)
        with left:
            inputs.day("check_in_date", "Check-in date")
            inputs.text("guest_name")
        with right:
            inputs.whole_number("nights")
            inputs.text("company_gstin", "Company GSTIN on the bill")
        inputs.choice("breakfast_included", [True, False], show=lambda x: "Yes" if x else "No")
    elif category == Category.MEAL:
        inputs.choice("meal_type", MEAL_TYPES)
    elif category == Category.CLIENT_MEAL:
        names = st.text_input("Attendees, separated by commas", ", ".join(receipt.attendees),
                              key=f"{receipt.id}-attendees")
        inputs.values["attendees"] = [n.strip() for n in names.split(",") if n.strip()]
    elif category == Category.INTERCITY_TRAVEL:
        inputs.text("travel_class", placeholder="For example Economy or 2nd AC")
    elif category == Category.LAUNDRY:
        inputs.whole_number("trip_nights", "Length of the trip (nights)")

    with st.expander("Amount in words and approval"):
        inputs.text("amount_in_words", "Amount in words, as written on the bill")
        inputs.text("approval_reference", "Approval reference, if there is one")
    return inputs.values


# ---------- Unreadable fields ----------

def confirm_unreadable(receipt: Receipt) -> list[str]:
    """Return the fields still not confirmed. Only a tick can remove a field."""
    for warning in get_warnings(receipt):
        st.warning(plain(warning), icon=":material/warning:")
    if not receipt.unreadable_fields:
        return []
    st.markdown("**Tick each one after checking it against the bill**")
    return [name for name in receipt.unreadable_fields
            if not st.checkbox(f"I have checked: {field_label(name)}",
                               key=f"{receipt.id}-checked-{name}")]


# ---------- Saving ----------

def apply_values(receipt: Receipt, values: dict) -> Receipt:
    """Return a corrected copy. Raises ValidationError if a value is not valid."""
    return Receipt.model_validate({**receipt.model_dump(), **{
        name: [item.model_dump() for item in value] if name == "line_items" else value
        for name, value in values.items()}})


def save_correction(claim_id: str, receipt: Receipt, values: dict) -> list[str]:
    """Save the corrected receipt, then audit every claim again."""
    corrected = apply_values(receipt, values)
    claim = get_claim_by_id(claim_id)  # Get the latest version before changing it
    claim.receipts = [corrected if r.id == receipt.id else r for r in claim.receipts]
    update_claim(claim_id, claim)
    return audit_all_claims()


def _remove_receipt(claim_id: str, receipt_id: str) -> None:
    claim = get_claim_by_id(claim_id)
    claim.receipts = [r for r in claim.receipts if r.id != receipt_id]
    if claim.receipts:
        update_claim(claim_id, claim)
    else:
        delete_claim(claim_id)
    audit_all_claims()


def _close_receipt() -> None:
    for name in ("open_receipt", "checked", "photo"):
        st.session_state.pop(name, None)


# ---------- The screen ----------

def show_receipt(claim: Claim, receipt: Receipt) -> None:
    st.title("Check the details")
    st.caption(f"{plain(claim.employee_name)} · claim for {claim.month} · saved")
    if st.session_state.get("photo"):
        with st.expander("Show the receipt"):
            st.image(st.session_state.photo)

    not_confirmed = confirm_unreadable(receipt)
    values = show_inputs(receipt)
    values["unreadable_fields"] = not_confirmed

    if st.button("Save and check policy", type="primary", width="stretch"):
        try:
            sent_back = save_correction(claim.id, receipt, values)
        except ValidationError as error:
            fields = ", ".join(field_label(str(e["loc"][0])) for e in error.errors())
            st.error(f"Please check: {fields}")
        else:
            st.session_state.checked = True
            set_message("Saved and checked against the policy." + sent_back_text(sent_back))
            st.rerun()

    if st.session_state.get("checked"):
        st.header("Audit results")
        st.caption("These results use the details you last saved.")
        show_results(receipt, claim.results)

    st.divider()
    left, right = st.columns(2)
    left.button("Upload another receipt", on_click=_close_receipt, width="stretch")
    with right.popover("Remove this receipt", width="stretch"):
        st.write("This deletes the receipt and its original details.")
        if st.button("Yes, remove it"):
            _remove_receipt(claim.id, receipt.id)
            _close_receipt()
            set_message("The receipt was removed.")
            st.rerun()
