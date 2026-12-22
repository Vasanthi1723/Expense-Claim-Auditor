"""Change limits and add rules."""

from datetime import date

import streamlit as st

from core.database import StorageError, load_default_policy, load_policy, save_policy
from core.models import Category, CustomRule, ItemKind, Outcome, Policy, TierLimits
from views.shared import audit_all_claims, plain, sent_back_text, set_message

TIERED_LIMITS = {
    "hotel_per_night": "Hotel per night, before GST",
    "meals_per_day": "Meals per day",
}
LIMITS = {
    "client_meal_per_head": "Client meal per head (₹)",
    "local_travel_per_day": "Local travel per day (₹)",
    "laundry_per_day": "Laundry per day (₹)",
    "laundry_trip_longer_than_nights": "Laundry: trip longer than (nights)",
    "flight_approval_above": "Flight needs approval above (₹)",
    "claim_window_days": "Days allowed to claim",
    "receipt_required_above": "Receipt required above (₹)",
    "no_receipt_monthly_cap": "Monthly cap without receipts (₹)",
    "finance_head_approval_above": "Finance head approval above (₹)",
}
LISTS = {
    "not_reimbursable_keywords": "Words that are not reimbursable",
    "tier_1_cities": "Tier 1 cities",
    "tier_2_cities": "Tier 2 cities (all other cities are Tier 3)",
}

# Fields that a new rule can check: name -> (label, kind of value)
RULE_FIELDS = {
    "total_amount": ("Total amount (₹)", "number"),
    "gst_amount": ("GST amount (₹)", "number"),
    "nights": ("Hotel nights", "number"),
    "attendees": ("Number of attendees", "number"),
    "expense_date": ("Expense date", "date"),
    "vendor": ("Vendor", "text"),
    "city": ("City", "text"),
    "meal_type": ("Meal type", "text"),
    "travel_class": ("Travel class", "text"),
    "bill_number": ("Bill number", "text"),
    "approval_reference": ("Approval reference", "text"),
    "employee_note": ("Expense purpose note", "text"),
}
OPERATORS = {">": "is more than", "<": "is less than", "=": "is exactly", "is missing": "is missing"}


def apply_policy(policy: Policy, message: str) -> None:
    """Save the policy, check every claim again, then refresh the page."""
    save_policy(policy)
    set_message(message + " All claims were checked again." + sent_back_text(audit_all_claims()))
    st.rerun()


def find_rule_problem(field: str, operator: str, value: str) -> str | None:
    """Check a new rule before it is saved."""
    if operator == "is missing":
        return None
    kind = RULE_FIELDS[field][1]
    if not value:
        return "Enter a value to compare with."
    if kind == "text" and operator != "=":
        return "Text can only use “is exactly” or “is missing”."
    try:
        if kind == "number":
            float(value.replace(",", ""))
        elif kind == "date":
            date.fromisoformat(value)
    except ValueError:
        return "Enter a number." if kind == "number" else "Enter the date like 2026-12-31."
    return None


def _show_limits(policy: Policy, save) -> None:
    with st.form("limits"):
        changes = {}
        for name, label in TIERED_LIMITS.items():
            st.markdown(f"**{label}**")
            tiers = {}
            for number, column in enumerate(st.columns(3), start=1):
                tier = f"tier_{number}"
                tiers[tier] = column.number_input(
                    f"Tier {number} (₹)", min_value=0.0, step=100.0, format="%.0f",
                    value=float(getattr(getattr(policy, name), tier)), key=f"{name}-{tier}")
            changes[name] = TierLimits(**tiers)

        st.markdown("**Other limits**")
        columns = st.columns(2)
        for position, (name, label) in enumerate(LIMITS.items()):
            value = getattr(policy, name)
            is_whole = isinstance(value, int)
            changes[name] = columns[position % 2].number_input(
                label, min_value=0 if is_whole else 0.0, step=1 if is_whole else 100.0,
                format="%d" if is_whole else "%.0f", value=value, key=name)

        with st.expander("Company GSTIN, cities and words"):
            changes["company_gstin"] = st.text_input(
                "Company GSTIN", policy.company_gstin, key="company_gstin").strip()
            changes["not_reimbursable_kinds"] = st.multiselect(
                "Kinds of item that are not reimbursable",
                [kind for kind in ItemKind if kind != ItemKind.OTHER],
                policy.not_reimbursable_kinds, format_func=lambda kind: kind.value,
                key="not_reimbursable_kinds")
            for name, label in LISTS.items():
                text = st.text_area(f"{label}, separated by commas",
                                    ", ".join(getattr(policy, name)), key=name)
                changes[name] = [item.strip() for item in text.split(",") if item.strip()]

        if st.form_submit_button("Save and check all claims", type="primary", width="stretch"):
            save(policy.model_copy(update=changes), "Policy saved.")


def _show_rules(policy: Policy, save) -> None:
    st.header("Extra rules")
    st.caption("Extra rules can make the policy stricter, but never more generous.")
    for position, rule in enumerate(policy.custom_rules):
        with st.container(border=True):
            label = RULE_FIELDS.get(rule.field, (rule.field, ""))[0]
            value = "" if rule.operator == "is missing" else f" {rule.value}"
            st.markdown(f"**{plain(rule.name)}**")
            st.caption(plain(
                f"{rule.category.value if rule.category else 'Any category'}: if {label} "
                f"{OPERATORS.get(rule.operator, rule.operator)}{value}, then {rule.outcome.value}"))
            if st.button("Delete rule", key=f"delete-rule-{position}"):
                del policy.custom_rules[position]
                save(policy, "Rule deleted.")

    with st.expander("Add a rule", expanded=not policy.custom_rules):
        with st.form("new-rule", border=False):
            name = st.text_input("Rule name", placeholder="For example: Large cab bills").strip()
            left, right = st.columns(2)
            category = left.selectbox("Category", [None, *Category],
                                      format_func=lambda c: c.value if c else "Any category")
            field = right.selectbox("If this", list(RULE_FIELDS),
                                    format_func=lambda f: RULE_FIELDS[f][0])
            operator = left.selectbox("Condition", list(OPERATORS), format_func=OPERATORS.get)
            value = right.text_input("Value", help="Write dates like 2026-12-31").strip()
            outcome = st.selectbox("Then the outcome is",
                                   [o for o in Outcome if o != Outcome.WITHIN_POLICY],
                                   format_func=lambda o: o.value)
            reason = st.text_input("Reason to show").strip()
            if st.form_submit_button("Add rule and check all claims", width="stretch"):
                problem = "Enter a name for the rule." if not name else (
                    find_rule_problem(field, operator, value))
                if problem:
                    st.error(problem)
                else:
                    policy.custom_rules.append(CustomRule(
                        name=name, category=category, field=field, operator=operator,
                        value=value or None, outcome=outcome, reason=reason or name))
                    save(policy, "Rule added.")


def show_policy_page(load, save) -> None:
    """load() returns the policy. save(policy, message) stores it and refreshes the page."""
    st.title("Policy")
    try:
        policy = load()
    except StorageError as error:
        st.error(str(error))
        policy = None
    if policy:
        _show_limits(policy, save)
        _show_rules(policy, save)

    st.divider()
    with st.popover("Go back to the starting policy"):
        st.write("This removes your changed limits and extra rules.")
        if st.button("Yes, use the starting policy"):
            for name in [*LIMITS, *LISTS, "company_gstin", "not_reimbursable_kinds",
                         *(f"{n}-tier_{t}" for n in TIERED_LIMITS for t in (1, 2, 3))]:
                st.session_state.pop(name, None)  # Forget what was typed in the boxes
            save(load_default_policy(), "Starting policy restored.")


def show_policy():
    show_policy_page(load_policy, apply_policy)
