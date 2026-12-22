"""Try the login screen by itself, with a separate test database.

Run with: python -m streamlit run tests/login_preview.py
It never opens data/claims.db, and it is not part of the normal app.
"""

import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.database import CREATE_TABLES  # noqa: E402
from core.migrations import migrate_database  # noqa: E402
from views.login import current_user, show_login, sign_out  # noqa: E402
from views.theme import apply_theme, page_header  # noqa: E402

FOLDER = Path(os.environ.get("EXPENSE_TEST_FOLDER")
              or Path(tempfile.gettempdir()) / "expense-auditor-login-test")
DATABASE = FOLDER / "test-accounts.db"

if not DATABASE.exists():
    FOLDER.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATABASE)) as connection:
        connection.executescript(CREATE_TABLES)
migrate_database(DATABASE)  # Does nothing if it is already upgraded

st.set_page_config(page_title="Login test", page_icon=":material/lock:", layout="wide")
apply_theme()

user = current_user(DATABASE)
if user:
    page_header(f"Signed in as {user.username}", f"Role: {user.role.value}")
    st.button("Sign out", on_click=sign_out)
else:
    show_login(DATABASE)
st.caption("Test database:")
st.code(DATABASE, language=None)
