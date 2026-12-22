"""Sign in, create an employee account, and sign out."""

from pathlib import Path

import streamlit as st

from core.auth import (
    MIN_PASSWORD_LENGTH, AccountError, User, get_logged_in_user, get_login_stamp, log_in,
    register_employee,
)
from views.theme import SIDEBAR_LOGO, card, page_header


def current_user(database: Path) -> User | None:
    """Return the signed-in user. The account is checked again on every page run."""
    if "user_id" not in st.session_state:
        return None
    user = get_logged_in_user(database, st.session_state.user_id, st.session_state.login_stamp)
    if user is None:  # Turned off, or the password was reset
        sign_out()
    return user


def sign_out() -> None:
    """Forget everything, including receipts and photos that were open."""
    st.session_state.clear()


def _sign_in(database: Path, username: str, password: str) -> None:
    user = log_in(database, username, password)
    stamp = get_login_stamp(database, user.id)
    st.session_state.clear()  # Nothing from the last person may remain
    st.session_state.user_id = user.id
    st.session_state.login_stamp = stamp


def _show_sign_in(database: Path) -> None:
    with st.form("sign-in", border=False, clear_on_submit=True):
        st.markdown("**Welcome back**")
        username = st.text_input("Username", autocomplete="username")
        password = st.text_input("Password", type="password", autocomplete="current-password")
        if not st.form_submit_button("Sign in", type="primary", width="stretch"):
            return
    try:
        with st.spinner("Signing in…"):
            _sign_in(database, username, password)
    except AccountError as error:
        st.error(str(error), icon=":material/error:")
    else:
        st.rerun()


def _show_registration(database: Path) -> None:
    if st.session_state.get("registered"):
        st.success("**Your account was created.** An accountant must activate it before you can "
                   "sign in.", icon=":material/check_circle:")
        return
    with st.form("register", border=False):
        st.markdown("**Create your employee account**")
        st.caption("Next, an accountant activates your account. After that, you can sign in.")
        full_name = st.text_input("Full name", autocomplete="name")
        username = st.text_input("Choose a username", autocomplete="username")
        password = st.text_input("Choose a password", type="password",
                                 autocomplete="new-password",
                                 help=f"At least {MIN_PASSWORD_LENGTH} characters. A few "
                                      "unrelated words work well.")
        repeated = st.text_input("Repeat the password", type="password",
                                 autocomplete="new-password")
        if not st.form_submit_button("Create account", type="primary", width="stretch"):
            return
    if password != repeated:
        st.error("The two passwords are different.", icon=":material/error:")
        return
    try:
        with st.spinner("Creating your account…"):
            register_employee(database, username, full_name, password)
    except AccountError as error:
        st.error(str(error), icon=":material/error:")
    else:
        st.session_state.registered = True  # Hides the form, so the password is forgotten
        st.rerun()


def show_login(database: Path) -> None:
    with st.container(key="login"):
        brand, form = st.columns(2, gap="medium")
        with brand, st.container(key="login-brand"):
            st.image(SIDEBAR_LOGO, width=280)
            page_header("Expense Claim Auditor", "Sign in to submit or review expense claims.")
            with st.container(key="login-points"):
                st.markdown(":material/upload_file: Submit receipts as photos or PDFs")
                st.markdown(":material/fact_check: Every line is checked against the policy")
                st.markdown(":material/verified_user: An accountant makes each decision")
        with form, card("login"):
            sign_in, register = st.tabs(["Sign in", "Create employee account"])
            with sign_in:
                _show_sign_in(database)
            with register:
                _show_registration(database)
