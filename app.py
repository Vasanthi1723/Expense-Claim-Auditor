"""Starts the app. Run with: python -m streamlit run app.py"""

import streamlit as st

from core.settings import find_setup_problem, get_database_path
from views.portal import show_portal
from views.theme import apply_theme, page_header

st.set_page_config(page_title="Expense Claim Auditor", page_icon=":material/receipt_long:",
                   layout="wide")
apply_theme()

database = get_database_path()
problem = find_setup_problem(database)
if problem:
    page_header("Expense Claim Auditor", "The app cannot start yet.")
    st.error(problem)
else:
    show_portal(database)
