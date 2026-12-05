"""`studio account ...` (Direct Connect accounts) and `studio auth youtube-app|meta-app|tiktok-app`
(the user's own developer app per platform). See docs/providers/direct.md."""
from __future__ import annotations

import argparse
import sys
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from studio import config, envfile
from studio.cli_common import CliError, Out
from studio.connect import APP_KEYS, PLATFORMS, ConnectError, http_client, redirect_uri
from studio.connect import accounts as A
from studio.connect.store import TokenStore, TokenStoreError, new_key

APPS = {"youtube": ("Google OAuth client id (Desktop app, ends in .apps.googleusercontent.com)",
                    "Google OAuth client secret"),
        "meta": ("Meta App ID (developers.facebook.com → your app → App settings → Basic)", "Meta App Secret"),
        "tiktok": ("TikTok Client key (developers.tiktok.com → your app)", "TikTok Client secret")}


# ---------- auth <app>-app ----------

def cmd_auth_app(args, out: Out) -> int:
    from studio.cli_setup import _need_env, read_secret
    from pathlib import Path
    app = args.auth_cmd[: -len("-app")]
    path = Path(args.env_file)
    env = _need_env(path)
    id_key, secret_key = APP_KEYS[app]
    cid = (args.client_id or "").strip()
    if not cid:
        if not sys.stdin.isatty():
            raise CliError("--client-id is needed when stdin is not a terminal",
                           f"./studio.sh auth {app}-app --client-id ID")
        print(f"{APPS[app][0]}: ", end="", file=sys.stderr, flush=True)
        cid = sys.stdin.readline().strip()
    if not cid or any(ch.isspace() for ch in cid):
        raise CliError("the client id is empty or has spaces", f"docs/providers/direct.md#{app}")
    secret = read_secret(args, APPS[app][1])
    values = {id_key: cid, secret_key: secret}
    if not envfile.is_set(env, "ACCOUNTS_KEY"):
        values["ACCOUNTS_KEY"] = new_key()        # encrypts the token store; back it up with secrets/accounts
    if (env.get("PUBLISH_PROVIDER") or "none") in ("", "none"):
        values["PUBLISH_PROVIDER"] = "direct"
    changed = envfile.set_keys(path, values)
    shown = [k if k in (secret_key, "ACCOUNTS_KEY") else f"{k}={values[k]}" for k in values]
    try:
        redirect = redirect_uri(app, env=env)
    except ConnectError:          # no tunnel yet: the platforms don't accept localhost
        redirect = ""
    nxt = (f"./studio.sh up, then ./studio.sh account connect {'facebook' if app == 'meta' else app}" if redirect
           else "./studio.sh tunnel set https://<your-address> (docs/providers/direct.md#tunnel)")
    out.set(saved=sorted(values), changed=sorted(changed), redirect_uri=redirect or None, next=nxt)
    out.say(f"saved in {path}: {', '.join(shown)}" + ("" if changed else " (unchanged)"))
    if redirect:
        out.say(f"in your {app} app, the redirect URI must be exactly: {redirect}")
    else:
        out.say("the sign-in needs a public https address first (no platform accepts localhost)")
    out.say(f"next: {nxt}")
    return 0


# ---------- account ----------

def _ctx(args):
    from studio import db
    settings = config.load_settings(args.config)
    return db.connect(settings), settings


def _store() -> TokenStore:
    try:
        return TokenStore()
    except TokenStoreError as e:
        raise CliError(str(e), "./studio.sh auth youtube-app (or meta-app, tiktok-app) creates it; "
                               "then ./studio.sh up") from None


def _say_account(out: Out, a: dict[str, Any]) -> None:
    chans = ", ".join(a["channels"]) or "no channel yet"
    exp = f", sign in again by {a['expires_at'][:10]}" if a.get("expires_at") else ""
    out.say(f"#{a['id']:<4} {a['platform']:<10} {a['handle']:<28} {a['status']:<12} posts for: {chans}{exp}")


def _say_result(out: Out, res: dict[str, Any]) -> None:
    out.set(**{k: v for k, v in res.items() if k != "status"}, status=res["status"])
    if res["status"] == "candidates":
        out.say("choose which one posts:")
        for c in res["candidates"]:
            mark = " (already connected)" if c.get("connected") else ""
            out.say(f"  ./studio.sh account pick {res['pending']} {c['remote_id']}    # {c['handle']}{mark}")
    elif res["status"] == "done":
        _say_account(out, res["account"])
        if res.get("requeued"):
            out.say(f"{res['requeued']} waiting posts are back in the queue")
        if not res["account"]["channels"]:
            out.say(f"next: ./studio.sh account assign {res['account']['id']} <channel>")
    elif res["status"] == "failed":
        raise CliError(res.get("error", "the sign-in failed"), res.get("hint", ""))


def _wait(conn, out: Out, state: str, seconds: float) -> dict[str, Any]:
    end = time.monotonic() + seconds
    while True:
        row = A.pending(conn, state)
        if row["status"] != "waiting" or time.monotonic() >= end:
            return A.view(row)
        time.sleep(2)


def cmd_account(args, out: Out) -> int:
    conn, settings = _ctx(args)
    try:
        return _run(args, out, conn, settings)
    except ConnectError as e:
        out.set(kind=e.kind)
        raise CliError(str(e), e.hint) from None
    finally:
        conn.close()


def _run(args, out: Out, conn, settings) -> int:
    which = args.account_cmd
    if which == "list":
        rows = A.list_accounts(conn)
        out.set(accounts=rows)
        for a in rows:
            _say_account(out, a)
        if not rows:
            out.say("no accounts connected yet: ./studio.sh account connect youtube --channel <slug>")
        return 0
    if which in ("connect", "reconnect"):
        if which == "connect":
            res = A.start(conn, args.platform, args.channel, settings=settings)
        else:
            acc = A.get(conn, args.id)
            res = A.start(conn, acc["platform"], reconnect=acc["id"], settings=settings)
        _store()                                 # fail now, not after the sign-in, when the key is missing
        out.set(url=res["url"], pending=res["pending"], redirect_uri=res["redirect_uri"])
        out.say(f"open this address and sign in:\n  {res['url']}")
        if not args.no_browser:
            try:
                import webbrowser
                webbrowser.open(res["url"])
            except Exception:  # noqa: BLE001 - no browser in the container: the printed address is enough
                pass
        if args.no_wait:
            out.say(f"then: ./studio.sh account finish {res['pending']}")
            return 0
        out.say("waiting for the sign-in (the dashboard at "
                f"{res['redirect_uri'].split('/oauth/')[0]} receives it) ...")
        view = _wait(conn, out, res["pending"], args.wait)
        if view["status"] == "waiting":
            out.set(status="waiting", hint="")
            out.say("still waiting. If the browser ended on a page that didn't load, copy its address and run:\n"
                    f"  ./studio.sh account finish {res['pending']} --url '<that address>'")
            return 0
        _say_result(out, view)
        return 0
    if which == "finish":
        if args.url:
            q = parse_qs(urlparse(args.url).query)
            one = lambda k: (q.get(k) or [None])[0]  # noqa: E731
            if one("state") and one("state") != args.pending:
                raise CliError("that address belongs to another sign-in", "copy the address of the latest try")
            res = A.finish(conn, _store(), http_client(), args.pending, code=one("code"), error=one("error"),
                           error_description=one("error_description") or one("error_reason"))
        else:
            res = A.view(A.pending(conn, args.pending))
        _say_result(out, res)
        if res["status"] == "waiting":
            out.say("not signed in yet")
        return 0
    if which == "pick":
        _say_result(out, A.pick(conn, _store(), args.pending, args.remote_id))
        return 0
    if which == "assign":
        res = A.assign(conn, args.id, args.channels, args.include_booked)
        out.set(**res)
        _say_account(out, res["account"])
        if args.include_booked:
            out.say(f"{res['booked_added']} booked posts go there too")
        return 0
    if which == "unassign":
        res = A.unassign(conn, args.id, args.channel)
        out.set(**res)
        _say_account(out, res["account"])
        return 0
    if which in ("pause", "resume"):
        a = A.set_status(conn, args.id, "paused" if which == "pause" else "connected")
        out.set(account=a)
        _say_account(out, a)
        return 0
    if which == "disconnect":
        acc = A.get(conn, args.id)
        n = A.booked_count(conn, acc["id"])
        if not args.yes:
            out.set(booked=n)
            raise CliError(f"disconnecting {acc['handle']} stops {n} booked posts going there",
                           f"./studio.sh account disconnect {acc['id']} --yes")
        try:
            store = TokenStore()
        except TokenStoreError:
            store = None
        res = A.disconnect(conn, store, acc["id"])
        out.set(**res)
        out.say(f"disconnected {acc['handle']}; {res['booked_stopped']} booked posts no longer go there")
        return 0
    raise CliError(f"unknown account command {which}")


def add_parsers(sub, leaf) -> None:
    # auth <app>-app joins the existing `auth` group (studio/cli_setup.py)
    auth = sub.choices.get("auth")
    if auth is not None:
        asub = next(a for a in auth._actions if isinstance(a, argparse._SubParsersAction))
        for app, label in (("youtube", "Google (YouTube)"), ("meta", "Meta (Facebook Pages and Instagram)"),
                           ("tiktok", "TikTok")):
            a = leaf(asub, f"{app}-app", cmd_auth_app,
                     f"Your own {label} developer app: client id and secret (hidden) → .env",
                     f"Saves {APP_KEYS[app][0]} and {APP_KEYS[app][1]}, creates ACCOUNTS_KEY when missing and prints "
                     f"the redirect URI to register. Setup steps: docs/providers/direct.md#{app}.")
            a.add_argument("--env-file", default=".env", help="the .env file to update")
            a.add_argument("--client-id", help="the app's client id / app id / client key (not secret)")
            a.add_argument("--from-env", metavar="VAR", help="read the secret from this environment variable")

    ac = sub.add_parser("account", help="Accounts reel-studio posts to itself (Direct Connect)")
    asub = ac.add_subparsers(dest="account_cmd", required=True,
                             metavar="{list,connect,finish,pick,assign,unassign,pause,resume,reconnect,disconnect}")
    leaf(asub, "list", cmd_account, "Connected accounts, their state and the channels they post for",
         "--json: {accounts: [{id, platform, handle, kind, status, expires_at, channels, waiting_posts}]}")
    p = leaf(asub, "connect", cmd_account, "Sign in to a platform and connect an account",
             "Prints the sign-in address; the dashboard receives the answer and this waits for it. "
             "--json: {url, pending, status, candidates | account}. Errors carry kind: cancelled, "
             "personal_instagram, no_page, permission_missing, already_connected, no_app.")
    p.add_argument("platform", choices=PLATFORMS, help="where to post")
    p.add_argument("--channel", help="the channel that posts there (more with account assign)")
    p.add_argument("--no-browser", action="store_true", help="only print the address")
    p.add_argument("--no-wait", action="store_true", help="return {url, pending} at once; then account finish")
    p.add_argument("--wait", type=float, default=300, help="seconds to wait for the sign-in (default 300)")
    p = leaf(asub, "finish", cmd_account, "Finish a sign-in: its state, or the address the browser ended on",
             "Without the dashboard the platform sends the browser to a page that doesn't load; pass its "
             "address with --url and the sign-in finishes here.")
    p.add_argument("pending", help="the pending id from account connect")
    p.add_argument("--url", help="the full address the browser ended on")
    p = leaf(asub, "pick", cmd_account, "Choose the account, when the sign-in offers several",
             "YouTube channels, Facebook Pages or Instagram accounts.")
    p.add_argument("pending", help="the pending id")
    p.add_argument("remote_id", help="the id from the candidates list")
    p = leaf(asub, "assign", cmd_account, "Make channels post to this account",
             "New videos from now on; --include-booked also sends the posts already booked.")
    p.add_argument("id", help="account id")
    p.add_argument("channels", nargs="+", help="channel slugs")
    p.add_argument("--include-booked", action="store_true", help="also the posts already booked")
    p = leaf(asub, "unassign", cmd_account, "Stop a channel posting to this account", "")
    p.add_argument("id", help="account id")
    p.add_argument("channel", help="channel slug")
    for verb, summary in (("pause", "Pause posting here (posts skip this account)"),
                          ("resume", "Post here again"),
                          ("reconnect", "Sign in again; posts that waited go back in the queue")):
        p = leaf(asub, verb, cmd_account, summary, "")
        p.add_argument("id", help="account id")
        if verb == "reconnect":
            p.add_argument("--no-browser", action="store_true", help="only print the address")
            p.add_argument("--no-wait", action="store_true", help="return {url, pending} at once")
            p.add_argument("--wait", type=float, default=300, help="seconds to wait (default 300)")
    p = leaf(asub, "disconnect", cmd_account, "Disconnect an account and delete its tokens",
             "Without --yes it only reports how many booked posts would stop going there.")
    p.add_argument("id", help="account id")
    p.add_argument("--yes", action="store_true", help="really disconnect")
