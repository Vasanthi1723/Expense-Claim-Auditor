"""The signed-in app: login first, then the pages for the person's role.

The normal app does not use this yet. The accountant pages come in Stage 5.
"""

from pathlib import Path

import streamlit as st

from core.access import AccessError
from core.auth import Role
from core.database import StorageError
from views.employee_claims import show_my_claims
from views.employee_dashboard import show_dashboard
from views.employee_submit import show_submit
from views.login import current_user, show_login, sign_out
from views.shared import plain, show_message


def _run_portal(database: Path) -> None:
    user = current_user(database)

    def dashboard():
        show_dashboard(database, user)

    def submit():
        show_submit(database, user)

    def claims():
        show_my_claims(database, user)

    submit_page = st.Page(submit, title="Submit a receipt", url_path="submit",
                          icon=":material/upload_file:")
    claims_page = st.Page(claims, title="My claims", url_path="my-claims",
                          icon=":material/folder_open:")
    is_employee = user is not None and user.role == Role.EMPLOYEE
    page = st.navigation([
        st.Page(dashboard, title="Dashboard", url_path="home", icon=":material/dashboard:",
                default=True),
        submit_page, claims_page,
    ], position="sidebar" if is_employee else "hidden")

    if user is None:
        show_login(database)
        return
    with st.sidebar:
        st.markdown(f"**{plain(user.full_name)}**")
        st.caption(f"{user.role.value.capitalize()} · {plain(user.username)}")
        st.button("Sign out", on_click=sign_out, icon=":material/logout:", width="stretch")
    if not is_employee:
        st.info("The accountant pages are not ready yet.")
        return

    # Other screens use these to link to a page
    st.session_state.submit_page = submit_page
    st.session_state.claims_page = claims_page
    show_message()
    page.run()


def show_portal(database: Path) -> None:
    try:
        _run_portal(database)
    except (StorageError, AccessError) as error:  # Shown here once, for every page
        st.error(str(error))
