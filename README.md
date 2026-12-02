# Potato Firebase Link Monitor

Userbot + admin bot. Watches your chats for `firebaseio.com` links.

**Railway only needs 2 env vars.** Everything else (API_ID, API_HASH, phone, OTP, 2FA) is entered inside the bot.

---

## Railway variables (only these)

| Variable   | Required | Notes                          |
|------------|----------|--------------------------------|
| BOT_TOKEN  | yes      | from @BotFather                |
| ADMIN_ID   | yes      | your numeric id (@userinfobot) |
| LOG_LEVEL  | no       | default INFO                   |

No `API_ID`, no `API_HASH`, no `TELETHON_SESSION` in env.

---

## First-run flow (inside the bot)

1. Open bot → `/start`
2. **Setup / Login** → **Set API_ID + API_HASH**
   - send API_ID
   - send API_HASH  
   (from https://my.telegram.org/apps)
3. **Setup / Login** → **Login**
   - send phone `+91…`
   - send OTP (fast — codes expire)
   - send 2FA password if asked
4. Session is saved to `/app/data/creds.json` on the server
5. Monitoring starts. New unique links → instant DM to you

On restart the bot reloads API + session from disk — no re-login.

**Mount a Railway volume on `/app/data`** so creds + SQLite survive redeploys.

---

## Features

- Deduped `firebaseio.com` collection
- Instant admin notification with Open / Copy
- Inline panel: status, links, search, export CSV, manual add, purge
- Resend OTP button + auto-resend on expiry
- Only `ADMIN_ID` can use the panel

---

## Local run

```bash
pip install -r requirements.txt
cp .env.example .env   # fill BOT_TOKEN + ADMIN_ID
python main.py
```

Then same in-bot setup as above.

---

## Files

```
main.py
config.py          # BOT_TOKEN + ADMIN_ID only from env
db.py
user_client.py
bot_panel.py
Dockerfile
requirements.txt
data/              # creds.json + firebase_links.db (volume this)
```
