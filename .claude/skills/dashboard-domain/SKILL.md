---
name: dashboard-domain
description: >
  Put the user's reel-studio dashboard on a subdomain of their own domain, behind a Cloudflare Access
  sign-in, start to finish with the least work for the user: the Cloudflare tunnel, the subdomain they
  choose, the Access application (Claude clicks through Cloudflare Zero Trust in the browser), the
  `tunnel dashboard` command and the check. Also adds or removes who may sign in, and takes it off the
  domain. Use for /dashboard-domain, "dashboard on my domain", "open the studio from anywhere",
  "access the dashboard from my phone", "it's still localhost", "Cloudflare Access", or when the
  dashboard's address answers 403 "sign in through Cloudflare Access first".
---

# Dashboard on your domain

Goal: the user opens `https://<subdomain they chose>.<their domain>` from any device, signs in with
an email Cloudflare lets in, and gets their dashboard. Nobody else gets past Cloudflare's login page.
The user does only what only they can do: sign in to Cloudflare, approve each step that creates
something, and choose the subdomain and who may sign in.

Why Access: the dashboard has no login of its own. It must never be put on a domain any other way
(no `DASHBOARD_BIND=0.0.0.0`, no tunnel rule to port 4020 by hand, no `DASHBOARD_HOSTS` for a public name).

## Rules

- Everything goes through `./studio.sh <command> --json`. Never read or edit `.env` or
  `.tunnel/cloudflared.yml` by hand. Never print a secret.
- **Ask before anything that creates, saves or agrees to something** in Cloudflare (Zero Trust
  setup, choosing a plan, adding the application, saving a policy): one line, what you are about to
  click, wait for yes. Never type a password or a card number; the user signs in and, if Cloudflare
  asks for a card for the Free plan, enters it themselves.
- **The user chooses the subdomain.** Ask; don't pick one for them. Suggest only as an example.
- One question at a time, short.
- The AUD tag and the team domain are not secrets: you may read them from the page.

## 0. What is there already

Run `./studio.sh tunnel status --json`.

- If `url` is set and the user made it with Cloudflare (`connect check` or earlier chat says so),
  go to step 1 and remember the sign-in subdomain: the dashboard needs a different one.
- If there is no address yet: ask "Is your domain on Cloudflare?" This needs a domain whose DNS is
  on Cloudflare (ngrok is not enough here). If it isn't, tell them: add the domain in the Cloudflare
  dashboard (Add a site → Free) and change the name servers at their registrar as Cloudflare shows;
  continue when Cloudflare says the domain is active. Then make the tunnel; ask which subdomain to use
  for sign-ins (example: `studio.<domain>`) and run, in the background (the first time it opens the
  browser for the Cloudflare login and waits for Authorize):
  `./studio.sh tunnel auto --tool cloudflare --hostname <sign-in subdomain> --json`
- If the existing tunnel is ngrok, say so: the dashboard needs a Cloudflare tunnel. Ask whether to
  switch sign-ins to Cloudflare too (then run `tunnel auto --tool cloudflare` as above; the platforms'
  redirect URIs change, so `connect check <app>` shows the new ones to register).

## 1. The subdomain

Ask: "Which address do you want for the dashboard? Any subdomain of `<domain>`, for example
`reels.<domain>`." It must not be the sign-in subdomain and must be on the same Cloudflare domain.
Repeat back the full address and go on.

Then ask: "Which emails may sign in?" (their own by default; they can add more later).

## 2. The Access application (Claude does the clicking)

Use the built-in browser (or Claude in Chrome if the user prefers).

1. Open https://one.dash.cloudflare.com. The user signs in to Cloudflare if asked.
2. First time in Zero Trust only: it asks for a **team name** and a **plan**. Ask the user for the
   team name (default: their domain's name without dots). Ask, then choose the **Free** plan. If it
   asks for a payment method, the user enters it; tell them Free costs nothing for up to 50 users.
3. Access → Applications → **Add an application** → **Self-hosted**.
4. Application name: `reel-studio dashboard`. Application domain: the subdomain from step 1 and
   their domain, path empty. Session duration: keep the default (24 hours).
5. Policy: name `people`, Action **Allow**, Include → **Emails** → the emails from step 1.
6. Login methods: keep **One-time PIN** (a code sent to the email). Add Google only if they ask.
7. Ask, then save the application.
8. Open the application again and read the **Application Audience (AUD) Tag** (a long hex string,
   on the Overview / Basic information). Read the **team domain** from Settings
   (`<team>.cloudflareaccess.com`). Say both to the user in one line.

Cloudflare moves these menus now and then: if a name differs, look for the closest match and tell
the user what you clicked.

## 3. Connect the subdomain to the dashboard

Run:

`./studio.sh tunnel dashboard --hostname <subdomain.domain> --team <team> --aud <AUD tag> --json`

It points the subdomain at the dashboard through the tunnel, saves the address, restarts the tunnel
and the stack, and checks the address. Then `./studio.sh tunnel start --json` if the result says the
tunnel is not running, and run `tunnel dashboard` again with the same flags (it changes nothing the
second time, only re-checks).

Done when the result has `"protected": true`. If not, follow `fix` (see Troubleshooting).

If the command is unknown (`invalid choice: 'dashboard'`), the studio is older than this feature:
update it (docs/upgrading.md), then run it again.

## 4. Try it

Tell the user, in one message:

- Open `https://<their subdomain>` (on the phone too). Cloudflare asks for the email, sends a code,
  and then the dashboard opens.
- The tunnel must keep running for the address to work: `./studio.sh tunnel start` (again after the
  computer restarts). `http://localhost:4020` keeps working on this computer.

## Later changes

- **Add or remove a person:** Zero Trust → Access → Applications → reel-studio dashboard → Policies →
  `people` → edit the emails. Ask before saving. Nothing to run in the studio.
- **Another subdomain:** change the Application domain in Cloudflare (ask before saving), then run
  `tunnel dashboard` with the new `--hostname` and the same `--team`/`--aud`.
- **Take it off the domain:** `./studio.sh tunnel dashboard --off --json`. Offer to delete the Access
  application too (ask first).

## Troubleshooting

| What they see | Why | Fix |
|---|---|---|
| `"protected": false`, answered 200/403 without a sign-in | No Access application on that exact subdomain, or the policy is off | Check the Application domain matches exactly (step 2.4) and the app is saved |
| The page says 403 "sign in through Cloudflare Access first" after signing in | The AUD tag or team saved in the studio doesn't match the application | Read both again (step 2.8) and rerun `tunnel dashboard` |
| Cloudflare error 1033 / 530 / 502 | The tunnel or the studio isn't running | `./studio.sh up --json`, then `./studio.sh tunnel start --json` |
| Cloudflare says "That account does not have access" | The email isn't in the policy | Add it (Later changes) |
| `could not point … at the tunnel` | The domain isn't on this Cloudflare account, or the DNS name is taken | Use a subdomain of a domain on the account that `tunnel auto` logged in to; free the name in Cloudflare → DNS |
| `the dashboard needs the Cloudflare tunnel first` | No Cloudflare tunnel yet (or it is ngrok) | Step 0 |

Details: docs/dashboard.md#on-your-own-domain-cloudflare-access.
