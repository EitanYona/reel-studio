---
name: connect
description: >
  Connect a platform for direct posting, start to finish, with the least work for the user: the
  public sign-in address (tunnel), their own developer app (Claude clicks through the developer site
  in the browser), the keys, the check and the sign-in. Meta (Facebook + Instagram) first; YouTube
  and TikTok the same way. Use for /connect, "connect Facebook", "connect Instagram", "set up posting",
  "the tunnel", "Meta app", or when `account connect` fails with no_tunnel or no_app.
---

# Connect

Goal: the user's Facebook Page and Instagram account connected, with the user doing only what only
they can do: one browser login per service, approving each step that creates something or accepts
terms, and pasting secrets into a hidden Terminal prompt.

## Rules

- Everything goes through `./studio.sh <command> --json`. Never read `.env`, never print a secret.
- **Secrets never go in the chat.** The App Secret and the ngrok authtoken go in only through a hidden
  prompt the user runs in their own Terminal. If they paste one into the chat, don't use it: tell
  them to reset it (Meta: App settings → Basic → App Secret → Reset) and run the command again.
- **Ask before anything that creates or agrees to something** on a website (creating the app,
  accepting Meta's terms, saving settings): one line, what you are about to click, wait for yes.
  Never type a password; the user signs in themselves in the browser.
- One question at a time, short. Offer the default.
- Start with `./studio.sh connect check meta --json`. It says what is missing and the `next` step,
  so you can skip whatever is already done. Run it again after each step.

## 1. Sign-in address (tunnel)

Skip if `connect check` shows "tunnel reaches this studio" OK.

Ask: "Do you have a domain on Cloudflare? If not, I'll use ngrok (free, no domain)." Default: ngrok.

- **Cloudflare:** ask which subdomain (default `studio.<their domain>`). Run, in the background
  (the first time it opens the browser for the Cloudflare login and waits for Authorize):
  `./studio.sh tunnel auto --tool cloudflare --hostname studio.example.com --json`
- **ngrok:** open https://dashboard.ngrok.com/signup in the browser and let the user sign up or log in.
  Then open https://dashboard.ngrok.com/domains. If there is no domain, ask before pressing the
  button that claims the free one. Read the domain from the page (it is not a secret). The authtoken
  is: tell the user to run this in their own Terminal, in the reel-studio folder:
  `./studio.sh tunnel auto --tool ngrok --domain <their-domain>.ngrok-free.app`
  It asks for the authtoken (dashboard.ngrok.com → Your Authtoken) in a hidden prompt.

`tunnel auto` installs the tool with Homebrew when it is missing. If it says brew is missing,
pass on its `hint` link.

Then: `./studio.sh up --json` if the stack isn't running, and `./studio.sh tunnel start --json`.
It must end with `"reachable": true`; otherwise follow its `fix`.

## 2. The Meta app (Claude does the clicking)

Skip if `connect check meta` shows "meta app keys valid" OK.

Read the exact redirect URI from `connect check meta --json` (`redirect_uri`) before you start.

Use the built-in browser (or Claude in Chrome if the user prefers):

1. Open https://developers.facebook.com/apps. If it asks to sign in, the user signs in. If it asks
   to register as a developer, tell the user what it asks and let them accept it.
2. Ask, then: **Create app** → use case "Other" → app type **Business** → name it (default
   "reel-studio <their name>") → create. Meta may ask for the password again: the user types it.
3. Add the product **Facebook Login** (for Business or classic, whichever the page offers).
4. Facebook Login → Settings → **Valid OAuth Redirect URIs**: paste the `redirect_uri` exactly. Ask,
   then Save changes.
5. App settings → Basic: read the **App ID** (not a secret) and say it to the user. Don't reveal or
   copy the App Secret yourself.
6. Tell the user, in one message: "In your Terminal, in the reel-studio folder, run
   `./studio.sh auth meta-app`. Paste the App ID I gave you, then click **Show** next to App Secret
   on the page and paste it (it stays hidden)." Wait until they say done.
7. `./studio.sh connect check meta --json`. "meta app keys valid" must be OK.

The app stays in Development mode: that is fine, it posts for the accounts that are its admins.

## 3. Instagram must be Professional

Ask: "Is your Instagram a Business or Creator account, linked to your Facebook Page?" If not sure or
no, tell them: Instagram app → Settings → Account type and tools → Switch to professional account,
then link it to the Page (Instagram → Edit profile → Page). The sign-in in step 4 also catches this:
the error `personal_instagram` means it is not done yet.

## 4. Sign in and assign

1. `./studio.sh account connect facebook --channel <slug> --json` (ask which channel if there is more
   than one: `./studio.sh channel list --json`). Give the user the sign-in link it returns. They
   sign in and leave every permission ticked.
2. If it reports several Pages or Instagram accounts, ask which, then `./studio.sh account pick ...`.
3. Do the same for Instagram (`account connect instagram`); the same Facebook sign-in serves it.
4. `./studio.sh account list --json` to confirm both, then `./studio.sh tunnel stop --json`.

Tell the user in one line: done, and Meta will ask them to sign in again in about 60 days
(`account list` shows the date; run /connect again then: the tunnel and app are already there).

## YouTube and TikTok

The same shape: step 1 once, then `connect check youtube|tiktok`, the developer site in the browser
(steps in docs/providers/direct.md#youtube and #tiktok), the user runs
`./studio.sh auth youtube-app` or `auth tiktok-app`, then `account connect`.

## When it fails

| Says | Do |
|---|---|
| tunnel answered 502/530 | `./studio.sh up --json`, then `tunnel start` again |
| tunnel stopped right after starting | read the last lines of `.tunnel/tunnel.log` and say what it reports |
| Facebook refused the App ID / App Secret | user runs `./studio.sh auth meta-app` again with the values from App settings → Basic |
| `redirect_uri` error on the Facebook page | the Valid OAuth Redirect URI must equal `redirect_uri` exactly; fix it in step 2.4 |
| `permission_missing` | connect again and leave every permission ticked |
| `no_page` | the user needs a Facebook Page (facebook.com/pages/create), then connect again |
