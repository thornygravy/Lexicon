"""Manage accounts from a terminal, for when you can't sign in.

    docker exec -it lexicon python -m app.users list
    docker exec -it lexicon python -m app.users add alex --admin
    docker exec -it lexicon python -m app.users password alex
    docker exec -it lexicon python -m app.users reset-two-step alex
    docker exec -it lexicon python -m app.users remove alex
    docker exec -it lexicon python -m app.users remove alex --force   # the last admin: turns sign-in off

docker exec runs as root, so any database file this makes is handed back to the user Lexicon runs as.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

from .auth import Auth, AuthError
from .config import load_settings
from .db import Database


def _ask_password(confirm: bool = True) -> str:
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\n")
    password = getpass.getpass("New password: ")
    if confirm and getpass.getpass("Again: ") != password:
        raise SystemExit("Those two don't match.")
    return password


def _match_owner(db_path: Path) -> None:
    """If this ran as root, give any database files it created the same owner as the main one."""
    if os.name != "posix" or os.geteuid() != 0 or not db_path.exists():
        return
    owner = db_path.stat()
    for suffix in ("", "-wal", "-shm"):
        path = Path(str(db_path) + suffix)
        if path.exists():
            os.chown(path, owner.st_uid, owner.st_gid)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.users", description="Manage Lexicon accounts.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="show every account")
    add = sub.add_parser("add", help="make an account")
    add.add_argument("username")
    add.add_argument("--admin", action="store_true", help="let it manage the other accounts")
    for name, text in (("password", "set a new password (signs that person out everywhere)"),
                       ("reset-two-step", "turn off two-step sign-in, for a lost phone")):
        sub.add_parser(name, help=text).add_argument("username")
    remove = sub.add_parser("remove", help="delete an account and its history")
    remove.add_argument("username")
    remove.add_argument("--force", action="store_true", help="even the last admin: with no accounts left, nobody has to sign in")
    args = parser.parse_args(argv)

    settings = load_settings()
    db = Database(settings.db_path)
    db.init()
    auth = Auth(db)

    try:
        if args.command == "list":
            rows = auth.users()
            if not rows:
                print("No accounts. Lexicon is open to anyone who can reach it.")
            for u in rows:
                flags = ", ".join(f for f, on in (("admin", u["admin"]), ("two-step", u["two_step"]), ("disabled", u["disabled"])) if on)
                print(f"{u['username']}" + (f"  ({flags})" if flags else ""))
            return 0
        if args.command == "add":
            auth.create_user(args.username, _ask_password(), admin=args.admin)
            print(f"Made {args.username}.")
            return 0
        row = auth.user_by_name(args.username)
        if not row:
            print(f"No account called {args.username}.", file=sys.stderr)
            return 1
        if args.command == "password":
            auth.set_password(row["id"], _ask_password())
            print(f"Changed {row['username']}'s password and signed them out everywhere.")
        elif args.command == "reset-two-step":
            auth.reset_totp(row["id"])
            auth.revoke_all(row["id"])
            print(f"Turned off two-step sign-in for {row['username']}.")
        elif args.command == "remove":
            auth.delete_user(row["id"], force=args.force)
            print(f"Removed {row['username']}.")
        return 0
    except AuthError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    finally:
        _match_owner(settings.db_path)


if __name__ == "__main__":
    raise SystemExit(main())
