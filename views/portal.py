"""The signed-in app: login first, then the pages for the person's role.

The normal app does not use this yet. Hiding a page is only for convenience.
What each person may do is decided in core/access.py.
"""

from pathlib import Path

import streamlit as st

from core.access import AccessError
from core.auth import Role
from core.database import StorageError
from views import accountant_dashboard, accountant_manage, accountant_review
from views import employee_claims, employee_dashboard, employee_submit
from views.login import current_user, show_login, sign_out
from views.shared import plain, show_message


def _run_portal(database: Path) -> None:
    user = current_user(database)

    def make_page(show, title: str, url: str, icon: str, home: bool = False):
        def run():
            show(database, user)
        return st.Page(run, title=title, url_path=url, icon=f":material/{icon}:", default=home)

    def employee_pages() -> dict:
        submit = make_page(employee_submit.show_submit, "Submit a receipt", "submit", "upload_file")
        claims = make_page(employee_claims.show_my_claims, "My claims", "my-claims", "folder_open")
        # Other screens use these to link to a page
        st.session_state.submit_page, st.session_state.claims_page = submit, claims
        return {"": [make_page(employee_dashboard.show_dashboard, "Dashboard", "home",
                               "dashboard", home=True), submit, claims]}

    def accountant_pages() -> dict:
        review = make_page(accountant_review.show_review, "Review claims", "review", "fact_check")
        employees = make_page(accountant_manage.show_employees, "Employees", "employees", "group")
        st.session_state.review_page, st.session_state.employees_page = review, employees
        return {
            "Overview": [make_page(accountant_dashboard.show_dashboard, "Dashboard", "home",
                                   "dashboard", home=True)],
            "Claims": [review],
            "Manage": [
                employees,
                make_page(accountant_manage.show_policy, "Policy", "policy", "tune"),
                make_page(accountant_manage.show_reports, "Reports", "reports", "summarize"),
            ],
        }

    if user is None:
        # Every address is known here, so refreshing any page leads to the login screen
        pages = [page for group in (*employee_pages().values(), *accountant_pages().values())
                 for page in group]
        st.navigation(list({page.url_path: page for page in pages}.values()), position="hidden")
        show_login(database)
        return
    page = st.navigation(employee_pages() if user.role == Role.EMPLOYEE else accountant_pages())
    with st.sidebar:
        st.markdown(f"**{plain(user.full_name)}**")
        st.caption(f"{user.role.value.capitalize()} · {plain(user.username)}")
        st.button("Sign out", on_click=sign_out, icon=":material/logout:", width="stretch")
    show_message()
    page.run()


def show_portal(database: Path) -> None:
    try:
        _run_portal(database)
    except (StorageError, AccessError) as error:  # Shown here once, for every page
        st.error(str(error))
