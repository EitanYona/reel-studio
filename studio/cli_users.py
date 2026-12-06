"""`studio users ...`: who may sign in to the dashboard on its public address (studio/dashboard/auth.py).

Passwords are typed in a hidden prompt in the terminal, never passed as an argument or printed.
The first account can also be made in the browser on this computer (http://localhost:4020/login)."""
from __future__ import annotations

import sys

from studio import config
from studio.cli_common import CliError, Out
from studio.dashboard import auth


def _conn(args):
    from studio import db
    return db.connect(config.load_settings(args.config))


def _password(email: str) -> str:
    from studio.cli_setup import _read_hidden
    if not sys.stdin.isatty():
        raise CliError("the password is typed in a hidden prompt: run this in a terminal",
                       f"./studio.sh users ... {email}")
    first = _read_hidden(f"Password for {email} (at least {auth.MIN_PASSWORD} characters, hidden)")
    second = _read_hidden("The same password again")
    if first != second:
        raise CliError("the two passwords are not the same", "run the command again")
    return first


def cmd_users(args, out: Out) -> int:
    action = args.users_cmd
    if action == "import":
        import json
        try:
            data = json.loads(sys.stdin.read(4096) or "{}")
        except ValueError as e:
            raise CliError("stdin is not the held account (JSON)", "./studio.sh up imports .studio-account") from e
        try:
            with _conn(args) as c:
                email, added = auth.import_held(c, data if isinstance(data, dict) else {})
        except auth.AuthError as e:
            raise CliError(str(e), e.hint) from e
        out.set(email=email, added=added)
        out.say(f"{email} can sign in" + ("" if added else " (new password)"))
        return 0
    try:
        with _conn(args) as c:
            if action == "list":
                rows = auth.list_users(c)
                out.set(users=[{"email": r["email"], "created_at": r["created_at"],
                                "last_login_at": r["last_login_at"]} for r in rows])
                out.say("\n".join(f"{r['email']}  (last sign-in: {r['last_login_at'] or 'never'})" for r in rows)
                        or "no accounts yet: ./studio.sh users add <email>")
                return 0
            email = auth.email_ok(args.email)
            if action == "remove":
                if not args.yes:
                    raise CliError(f"this signs {email} out and removes the account", "add --yes")
                gone = auth.remove_user(c, email)
                out.set(email=email, removed=gone)
                out.say(f"removed {email}" if gone else f"no account for {email}")
                return 0
            if action == "add" and c.execute("select 1 from dashboard_users where email = %s", (email,)).fetchone():
                raise CliError(f"{email} already has an account", f"./studio.sh users password {email}")
            if action == "password" and not c.execute("select 1 from dashboard_users where email = %s",
                                                      (email,)).fetchone():
                raise CliError(f"no account for {email}", f"./studio.sh users add {email}")
            password = _password(email)
            (auth.add_user if action == "add" else auth.set_password)(c, email, password)
    except auth.AuthError as e:
        raise CliError(str(e), e.hint) from e
    out.set(email=email, saved=True)
    out.say(f"{email} can sign in" if action == "add" else f"new password saved for {email}; signed out everywhere")
    return 0


def add_parsers(sub, leaf) -> None:
    u = sub.add_parser("users", help="Who may sign in to the dashboard on its own address (email and password)")
    usub = u.add_subparsers(dest="users_cmd", required=True, metavar="{list,add,password,import,remove}")
    leaf(usub, "list", cmd_users, "The dashboard's accounts and their last sign-in",
         "--json: {users: [{email, created_at, last_login_at}]}")
    p = leaf(usub, "add", cmd_users, "Let one more person sign in (asks for the password, hidden)",
             "The password is typed twice in a hidden prompt (at least 10 characters). The first account can "
             "also be made in the browser on this computer: http://localhost:4020/login.")
    p.add_argument("email")
    p = leaf(usub, "password", cmd_users, "Set a new password (hidden prompt); signs that person out everywhere", "")
    p.add_argument("email")
    leaf(usub, "import", cmd_users, "Add the account the setup chat made (JSON on stdin: email, password_hash)",
         "`./studio.sh up` runs it with .studio-account, then deletes that file. An existing email gets the new "
         "password and is signed out everywhere.")
    p = leaf(usub, "remove", cmd_users, "Remove an account and sign it out", "")
    p.add_argument("email")
    p.add_argument("--yes", action="store_true", help="really remove it")
