---
name: dashboard-domain
description: >
  Open the user's reel-studio dashboard on their own domain with an email-and-password login (like
  Postiz), start to finish with the least work for the user: the Cloudflare tunnel, `tunnel dashboard`,
  the first account, the check. Also adds or removes people, resets a password and takes it off the
  domain. Use for /dashboard-domain, "dashboard on my domain", "open the studio from anywhere",
  "access the dashboard from my phone", "it's still localhost", "login to the dashboard", "add a user",
  "forgot the dashboard password", or when the dashboard's address shows a login nobody can pass.
---

# Dashboard on your domain

Goal: the user opens their tunnel's address (e.g. `https://studio.<their domain>`) from any device, signs
in with email and password, and gets their dashboard. The platforms' sign-in callbacks keep working on
the same address. `http://localhost:4020` on the studio computer asks for the same sign-in (24 hours).

How it works (so you can explain it): the Cloudflare tunnel sends `/oauth/...` to the sign-in port (4021)
and every other page to the dashboard (4020), which asks for a login there (studio/dashboard/auth.py).

## Rules

- Everything goes through `./studio.sh <command> --json`. Never read or edit `.env` or
  `.tunnel/cloudflared.yml` by hand. Never print a secret.
- **Passwords never go through the chat.** The user types them in the browser
  (http://localhost:4020/login) or in a hidden prompt in their own Terminal (`./studio.sh users add`).
  If they paste one into the chat, don't use it: tell them to pick another.
- Never put the dashboard on a domain any other way (no `DASHBOARD_BIND=0.0.0.0`, no tunnel rule by hand).
- One question at a time, short.

Order: **the account first, then the address.** One address serves the dashboard and the platforms'
callbacks (YouTube, Meta, TikTok register `<address>/oauth/<app>/callback`).

## 1. The account

New installs make it first thing in the setup chat (`./setup.sh`); `up` saves it. Check:
`./studio.sh users list --json`. If there is none, ask which email they want, then tell them, in one
message: "On this computer, open http://localhost:4020/login, enter your email and a password (at least
10 characters, twice) and press **Create account**." Open that page for them if they like; they type the
password themselves. Wait until they say done. (In a terminal instead: they run
`./studio.sh users add <email>` and type the password in the hidden prompt.)

## 2. Connect the address

Run `./studio.sh tunnel status --json`.

- **No address yet:** ask "Is your domain on Cloudflare?" It needs a domain whose DNS is on Cloudflare. If
  it isn't: Cloudflare dashboard → Add a site → Free, then change the name servers at their registrar as
  Cloudflare shows; continue when the domain is active. Ask which subdomain to use (example:
  `studio.<domain>`; they choose) and run in the background (the first time it opens the browser for the
  Cloudflare login and waits for Authorize):
  `./studio.sh tunnel auto --tool cloudflare --hostname <subdomain> --json`
  This makes the address and puts the dashboard on it (`"dashboard": "<url>"` in the result).
- **A Cloudflare address already, made before this feature** (`tunnel dashboard --json` answers with
  `"users"` but the address shows the old sign-in page): run `./studio.sh tunnel dashboard --json`.
- **An ngrok address:** the dashboard needs Cloudflare. Ask whether to switch (then `tunnel auto --tool
  cloudflare` as above).

Then `./studio.sh up --json` if the studio isn't running, and `./studio.sh tunnel start --json`.
If `tunnel dashboard` is unknown (`invalid choice: 'dashboard'`), the studio is older than this
feature: update it (docs/upgrading.md) and run it again.

## 3. Check and try it

`./studio.sh tunnel dashboard --json`. Done when `"reachable": true` and `"users"` is 1 or more.

Tell the user, in one message:
- Open `<url>` (on the phone too) and sign in with that email and password.
- This is also the address the platforms send sign-ins back to: `./studio.sh connect check <app> --json`
  prints the exact redirect URI to register in each developer app (the `connect` skill does that part).
- The tunnel must keep running for the address to work: `./studio.sh tunnel start` (again after the
  computer restarts).

## Later changes

- **Add a person:** they run `./studio.sh users add <email>` in their Terminal (hidden password prompt),
  then share the address and password with that person.
- **List:** `./studio.sh users list --json`.
- **Forgotten password:** `./studio.sh users password <email>` in their Terminal (signs that person out everywhere).
- **Remove a person:** `./studio.sh users remove <email> --yes --json` (ask first).
- **Off the domain:** `./studio.sh tunnel dashboard --off --json`.

## Troubleshooting

| What they see | Why | Fix |
|---|---|---|
| "No account yet" on the address | No account | Step 1 |
| "wrong email or password" | Typo, or another email | `users list`; `users password <email>` |
| "too many tries: wait 15 minutes" | 5 wrong tries | Wait, or reset the password |
| Cloudflare error 1033 / 530 / 502 | The tunnel or the studio isn't running | `./studio.sh up --json`, then `./studio.sh tunnel start --json` |
| The address shows "reel-studio sign-in" or 404 instead of the login | The tunnel still runs the old config | `./studio.sh tunnel dashboard --json` (restarts the tunnel) |
| `the dashboard needs the Cloudflare tunnel first` | No Cloudflare tunnel yet (or it is ngrok) | Step 2 |

Details: docs/dashboard.md#on-your-own-domain-login-with-email-and-password.
