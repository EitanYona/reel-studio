# Notifications

reel-studio can message you on Telegram, by email, or both. Notifications are optional; with none configured, nothing is sent.

## What you get messages about

| Event | Message |
|---|---|
| Episode produced | Title and caption, **with the video attached** when it fits the size limit. |
| Uploaded / scheduled | Which platforms, and the slot time it will go out. |
| Production problem | A story failed, or was parked and needs you to look at it. |

A failed notification never fails a video: the error is logged and production carries on.

## Turning it on

Set these in `.env` (`./setup.sh` asks for the Telegram values):

| Variable | Default | Meaning |
|---|---|---|
| `NOTIFY_PROVIDERS` | empty | Comma-separated: `telegram`, `email`, or `telegram,email`. |
| `TELEGRAM_BOT_TOKEN` | none | Bot token from @BotFather. |
| `TELEGRAM_CHAT_ID` | none | Chat that receives the messages (your user id, or a group id). |
| `SMTP_HOST` | none | Mail server, e.g. `smtp.gmail.com`. |
| `SMTP_PORT` | `587` | `587` for STARTTLS, `465` for SSL. |
| `SMTP_USER` | none | Login. Leave empty for a server that needs no login. |
| `SMTP_PASSWORD` | none | Password (for Gmail, an app password). |
| `SMTP_FROM` | `SMTP_USER` | Sender address. |
| `SMTP_TLS` | `starttls` | `starttls`, `ssl` (usually port 465) or `none`. |
| `NOTIFY_EMAIL_TO` | none | Recipients, comma-separated. |

Run `studio doctor` afterwards: it checks the bot token and chat (`telegram bot @name → chat 42`) and connects and logs in to the mail server (`smtp host:port → you@example.com`) without sending anything.

## Telegram setup

1. In Telegram, open **@BotFather**, send `/newbot`, pick a name and a username. It replies with the token: that is `TELEGRAM_BOT_TOKEN`.
2. Save the token: `./studio.sh auth telegram` (hidden prompt; the chat id is optional now).
3. Link your chat: `./studio.sh notify telegram link --start` prints a link and a QR code (valid 15
   minutes). Open it in Telegram and press **Start**, then run `./studio.sh notify telegram link --wait`;
   it saves the chat once your `/start` arrives. The setup chat does both for you.
4. Pick the messages: `./studio.sh notify events --made on --posted on --problem on`, then
   `./studio.sh notify test`. `./studio.sh notify status` shows what is linked (never the token);
   `./studio.sh notify telegram unlink` forgets the chat.

   For a group, `--chat-id -100…` on `auth telegram` still works (group ids are negative).

Keep the token private: anyone with it controls the bot. reel-studio keeps it out of its logs and error messages.

## Size limits

| Channel | Video attached up to | Bigger videos |
|---|---|---|
| Telegram | 49 MB (bots can upload 50 MB) | A 720p copy that fits; if that is still too big, the cover and a line. |
| Email | 20 MB | Text only, noting the video is in storage. Many mail servers reject larger mails. |

Telegram captions are cut at 1024 characters and text messages at 4096. Email subjects are the first line of the message, cut at 80 characters and prefixed `[reel-studio]`.
