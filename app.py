"""Starts the app. Run with: python -m streamlit run app.py"""

import streamlit as st

from core.database import StorageError
from views.policy import show_policy
from views.reports import show_reports
from views.review import show_review
from views.shared import show_message
from views.upload import show_upload

st.set_page_config(page_title="Expense Claim Auditor", page_icon=":material/receipt_long:")

upload_page = st.Page(show_upload, title="Upload", url_path="upload",
                      icon=":material/upload_file:", default=True)
st.session_state.upload_page = upload_page  # The review screen links back to it

page = st.navigation([
    upload_page,
    st.Page(show_review, title="Finance review", url_path="review", icon=":material/fact_check:"),
    st.Page(show_policy, title="Policy", url_path="policy", icon=":material/tune:"),
    st.Page(show_reports, title="Reports", url_path="reports", icon=":material/summarize:"),
], position="top")

show_message()
try:
    page.run()
except StorageError as error:  # Shown here once, so every screen handles it the same way
    st.error(str(error))
