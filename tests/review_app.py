"""Run the real app.py with a pretend AI, so no Gemini or Groq quota is used.

Set EXPENSE_DATABASE to a test copy first, then run:
  python -m streamlit run tests/review_app.py
"""

import os
import runpy
import sys
from pathlib import Path

import streamlit as st

PROJECT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT))

from tests.pretend_ai import pretend_to_read  # noqa: E402
from views import employee_submit  # noqa: E402

employee_submit.extract_receipt = pretend_to_read
if os.environ.get("EXPENSE_DATABASE", "").strip():
    runpy.run_path(str(PROJECT / "app.py"), run_name="__main__")
    st.caption("Review copy: the AI is pretend.")
else:
    st.error("Set EXPENSE_DATABASE to a test copy first.")
