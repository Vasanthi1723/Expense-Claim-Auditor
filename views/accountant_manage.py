"""Accountant pages for employee accounts, the policy and reports."""

from pathlib import Path

import streamlit as st

from core.access import (
    AccessError, change_policy, export_csv, get_policy, list_claims, list_employees,
    set_employee_active,
)
from core.auth import User
from core.models import Policy
from views.policy import show_policy_page
from views.reports import show_reports_page
from views.shared import plain, sent_back_text, set_message
from views.theme import Table, card, empty_state, page_header


# ---------- Employees ----------

def _set_active(database: Path, user: User, employee: User, active: bool) -> None:
    try:
        set_employee_active(database, user, employee.username, active)
    except AccessError as error:
        st.error(str(error))
        return
    done = "can now sign in" if active else "can no longer sign in"
    set_message(f"{plain(employee.full_name)} ({plain(employee.username)}) {done}.")
    st.rerun()


def show_employees(database: Path, user: User) -> None:
    page_header("Employee Management", "Activate a new account only when you know who it belongs to.")
    employees = list_employees(database, user)
    if not employees:
        with card("no-employees"):
            empty_state("employees", "There are no employee accounts yet",
                        "Employees create their own account on the sign-in page.",
                        ":material/group:")
        return
    active = sum(employee.active for employee in employees)
    st.caption(f"{active} active · {len(employees) - active} not active")
    table = Table("employees", {"Employee": 2, "Username": 1.6, "Role": 1.1, "Account": 1.3,
                                "": 1.3})
    for employee in sorted(employees, key=lambda e: e.active):  # Not active first
        name, username, role, account, action = table.row(str(employee.id))
        name.markdown(f"**{plain(employee.full_name)}**")
        username.markdown(plain(employee.username))
        role.markdown(employee.role.value.capitalize())
        if not employee.active:
            account.badge("Not active", color="orange", icon=":material/person_off:")
            if action.button("Activate", key=f"activate-{employee.id}", type="primary",
                             width="stretch"):
                _set_active(database, user, employee, True)
            continue
        account.badge("Active", color="green", icon=":material/check_circle:")
        with action.popover("Deactivate", width="stretch"):
            st.write("They will be signed out and cannot sign in. Their claims are kept.")
            if st.button("Yes, deactivate", key=f"deactivate-{employee.id}"):
                _set_active(database, user, employee, False)


# ---------- Policy ----------

def show_policy(database: Path, user: User) -> None:
    def load() -> Policy:
        policy = get_policy(database, user)
        seen = st.session_state.setdefault("seen_policy", policy.model_dump_json())
        if seen != policy.model_dump_json():
            st.warning("Another accountant changed the policy. Changes you had not saved were "
                       "not kept.", icon=":material/sync:")
            st.button("Load the latest policy", type="primary",
                      on_click=lambda: st.session_state.pop("seen_policy", None))
            st.stop()
        return policy

    def save(policy: Policy, message: str) -> None:
        seen = st.session_state.get("seen_policy")  # Missing if the saved policy is damaged
        expected = Policy.model_validate_json(seen) if seen else None
        try:
            sent_back = change_policy(database, user, policy, expected)
        except AccessError as error:
            st.error(str(error))
            return
        st.session_state.pop("seen_policy", None)
        set_message(message + " All claims were checked again." + sent_back_text(sent_back))
        st.rerun()

    show_policy_page(load, save)


# ---------- Reports ----------

def show_reports(database: Path, user: User) -> None:
    claims = [record.claim for record in list_claims(database, user)]
    show_reports_page(claims, lambda _, month: export_csv(database, user, month))
