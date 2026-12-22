"""Set up the database and manage accounts from the terminal.

This is the only way to create an accountant.

Examples:
  python manage_users.py --database "C:/path/claims.db" set-up
  python manage_users.py --database "C:/path/claims.db" set-up --copy-from data/claims.db
  python manage_users.py --database "C:/path/claims.db" create-accountant asha "Asha Rao"
  python manage_users.py --database "C:/path/claims.db" activate ravi
  python manage_users.py --database "C:/path/claims.db" deactivate ravi
  python manage_users.py --database "C:/path/claims.db" reset-password asha
  python manage_users.py --database "C:/path/claims.db" list

The password is asked for separately and hidden. Never type it in the command,
because terminals remember commands.
"""

import argparse
import sys
import warnings
from getpass import GetPassWarning, getpass
from pathlib import Path

from core.auth import (
    MIN_PASSWORD_LENGTH, AccountError, create_accountant, list_users, reset_password, set_active,
)
from core.database import StorageError
from core.migrations import create_database


def ask_for_password() -> str:
    """Ask twice, without showing it. Stops if the terminal cannot hide it."""
    if not sys.stdin.isatty():
        raise AccountError("Please run this in a terminal, so the password can be hidden.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            password = getpass(f"New password (at least {MIN_PASSWORD_LENGTH} characters, hidden): ")
            repeated = getpass("Repeat the password: ")
        except GetPassWarning:
            raise AccountError("This terminal cannot hide the password.") from None
    if password != repeated:
        raise AccountError("The two passwords are different.")
    return password


def read_arguments(arguments: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--database", type=Path, required=True, help="the database to change")
    commands = parser.add_subparsers(dest="command", required=True)
    set_up = commands.add_parser("set-up", help="make a new database, empty or from an older one")
    set_up.add_argument("--copy-from", type=Path, help="an older database, which is only read")
    create = commands.add_parser("create-accountant", help="create an active accountant")
    create.add_argument("username")
    create.add_argument("full_name")
    for name, text in (("activate", "let an account sign in"),
                       ("deactivate", "stop an account from signing in"),
                       ("reset-password", "set a new password and remove any lock")):
        commands.add_parser(name, help=text).add_argument("username")
    commands.add_parser("list", help="show every account")
    return parser.parse_args(arguments)


def main(arguments: list[str] | None = None) -> int:
    options = read_arguments(arguments)
    path = options.database
    try:
        if options.command == "set-up":
            report = create_database(path, options.copy_from)
            print(f"The database is ready: {path}")
            for table, check in report.tables.items():
                print(f"  {table}: {check.rows} row(s)")
            return 0
        if options.command == "list":
            for user in list_users(path):
                state = "active" if user.active else "not active"
                print(f"{user.username} | {user.full_name} | {user.role.value} | {state}")
            return 0
        if options.command == "create-accountant":
            user = create_accountant(path, options.username, options.full_name, ask_for_password())
            done = "created"
        elif options.command == "reset-password":
            user = reset_password(path, options.username, ask_for_password())
            done = "given a new password"
        else:
            user = set_active(path, options.username, options.command == "activate")
            done = f"{options.command}d"
    except (AccountError, StorageError) as error:
        print(f"Nothing was changed. {error}", file=sys.stderr)
        return 1
    print(f"{user.username} ({user.role.value}) was {done}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
