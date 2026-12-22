"""Decides which database the app uses.

Set EXPENSE_DATABASE to use another file, such as a test copy. The usual place
is outside the project folder, because OneDrive must not sync a live database.
"""

import os
import sqlite3
from contextlib import closing
from pathlib import Path

from core.migrations import LATEST_VERSION


def get_database_path() -> Path:
    chosen = os.environ.get("EXPENSE_DATABASE", "").strip()
    if chosen:
        return Path(chosen)
    folder = os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share"
    return Path(folder) / "ExpenseClaimAuditor" / "claims.db"


def find_setup_problem(path: Path) -> str | None:
    """Return why the database is not ready, or None. This never changes the file."""
    if not path.is_file():
        return "The app has not been set up yet. The README explains how to do it."
    try:
        address = f"{path.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(address, uri=True, timeout=10)) as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
    except sqlite3.Error as error:
        return f"The claims database could not be used: {error}"
    if version != LATEST_VERSION:
        return ("This database has not been upgraded for user accounts, so it was not used. "
                "The README explains how to make an upgraded copy.")
    return None
