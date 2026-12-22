"""Starts the app. Run with: python -m streamlit run app.py"""

import streamlit as st

from core.database import StorageError
from views.dashboard import show_dashboard
from views.policy import show_policy
from views.reports import show_reports
from views.review import show_review
from views.shared import show_message
from views.theme import apply_theme
from views.upload import show_upload

st.set_page_config(page_title="Expense Claim Auditor", page_icon=":material/receipt_long:",
                   layout="wide")
apply_theme()

upload_page = st.Page(show_upload, title="Upload receipt", url_path="upload",
                      icon=":material/upload_file:")
review_page = st.Page(show_review, title="Finance review", url_path="review",
                      icon=":material/fact_check:")
# Other screens use these to link to a page
st.session_state.upload_page = upload_page
st.session_state.review_page = review_page

page = st.navigation({
    "Overview": [st.Page(show_dashboard, title="Dashboard", url_path="dashboard",
                         icon=":material/dashboard:", default=True)],
    "Claims": [upload_page, review_page],
    "Manage": [
        st.Page(show_policy, title="Policy", url_path="policy", icon=":material/tune:"),
        st.Page(show_reports, title="Reports", url_path="reports", icon=":material/summarize:"),
    ],
}, position="sidebar")

show_message()
try:
    page.run()
except StorageError as error:  # Shown here once, so every screen handles it the same way
    st.error(str(error))
