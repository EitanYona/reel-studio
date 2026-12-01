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
2. Open your new bot and send it any message. Bots cannot start a conversation, so this step is required.
3. Find your chat id, either way:
   - open `https://api.telegram.org/bot<token>/getUpdates` in a browser and read `result[0].message.chat.id`, or
   - message **@userinfobot**, which replies with your numeric id.

   For a group, add the bot to the group and send a message there; group ids are negative (`-100…`).

Keep the token private: anyone with it controls the bot. reel-studio keeps it out of its logs and error messages.

## Size limits

| Channel | Video attached up to | Bigger videos |
|---|---|---|
| Telegram | 49 MB (bots can upload 50 MB) | Text message saying the video is too large; it stays in storage. |
| Email | 20 MB | Text only, noting the video is in storage. Many mail servers reject larger mails. |

Telegram captions are cut at 1024 characters and text messages at 4096. Email subjects are the first line of the message, cut at 80 characters and prefixed `[reel-studio]`.
