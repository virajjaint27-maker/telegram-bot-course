# How to run this bot & how it works

## What the bot does (simple flow)

```
You (Telegram DM)
   │
   ├─ /login  → email → password → OTP (you paste code from email)
   │              └─ bot saves cookies in sessions/
   │
   ├─ /batch  → bot lists your courses → you tap which course
   │              └─ for each lesson: find videos/files
   │                    ├─ DOWNLOAD to disk (up to 5 GB each)
   │                    └─ UPLOAD into this same DM (up to 5 GB*)
   │
   └─ /download → paste one page URL → pick files → same download+DM
```

\* **5 GB upload to Telegram only works with a local Bot API server.**  
Without it, download still works up to 5 GB; Telegram cloud only accepts ~50 MB into chat.

---

## One-time setup

### 1) Install Python packages

On your PC or VPS (Linux / macOS / Windows with Python 3.10+):

```bash
cd telegram-media-bot
python3 -m venv .venv

# Linux/macOS:
source .venv/bin/activate

# Windows PowerShell:
# .venv\Scripts\Activate.ps1

pip install -r requirements.txt
```

### 2) Put your Telegram user ID in `.env`

1. Open Telegram and message **@userinfobot**
2. Copy your numeric **Id** (example: `7123456789`)
3. Edit `.env`:

```env
ALLOWED_USER_IDS=7123456789
```

Your bot token is already set:

```env
TELEGRAM_BOT_TOKEN=8775946657:AAExVW5zXC84duoXyqAnwDA8m2tFDX1jlM4
```

### 3) Configure your website

Edit `sites/site_config.json`:

```json
{
  "base_url": "https://YOUR-SITE.com",
  "login_path": "/login",
  "password_path": "/login/password",
  "otp_path": "/login/otp",
  "courses_path": "/courses",
  "email_field": "email",
  "password_field": "password",
  "otp_field": "otp"
}
```

Helper to see form field names:

```bash
python scripts/inspect_login_page.py https://YOUR-SITE.com/login
```

### 4) Size limits (already set to 5 GB)

```env
MAX_DOWNLOAD_GB=5
MAX_UPLOAD_GB=5
```

---

## Start the bot

```bash
cd telegram-media-bot
source .venv/bin/activate   # or Windows activate
python main.py
```

Leave this terminal **open**. You should see a log like:

```text
Bot starting | ... | DL 5.00 GB | UL 5.00 GB | ...
```

Then open Telegram → find your bot → press **Start** or send `/start`.

---

## Using the bot (day to day)

| Step | What you type | What happens |
|------|----------------|--------------|
| 1 | `/start` | Welcome + limits |
| 2 | `/login` | Bot asks for email |
| 3 | your email | Bot asks for password |
| 4 | your password | Bot asks for OTP |
| 5 | OTP from your email | Session saved |
| 6 | `/batch` | Buttons: which course? |
| 7 | Tap a course (or ALL) | Downloads lessons → sends files to **this DM** |
| optional | `/download` + URL | One page only |
| optional | `/status` | Check login + limits |
| optional | `/logout` | Clear cookies |

Password and OTP messages are deleted from the chat when possible.

Files land in:

```text
telegram-media-bot/downloads/<CourseName>/<Lesson>/...
```

---

## 5 GB upload into Telegram DM (important)

| Mode | Download 5 GB | Upload 5 GB to DM |
|------|----------------|-------------------|
| Default (cloud API) | ✅ Yes | ❌ Only ~50 MB; larger stay on disk |
| Local Bot API server | ✅ Yes | ✅ Yes (up to ~2–5 GB depending on server) |

### Option A — Cloud only (easiest)

1. Leave `TELEGRAM_API_BASE_URL` empty in `.env`
2. Run `python main.py`
3. Big files download to `downloads/`; bot tells you the path
4. Small files are sent in the DM

### Option B — Real multi‑GB DM uploads (advanced)

1. Run [Telegram Bot API server](https://github.com/tdlib/telegram-bot-api) on your machine/VPS  
   (Docker example often listens on `8081`)
2. In `.env`:

```env
TELEGRAM_API_BASE_URL=http://127.0.0.1:8081/bot
MAX_UPLOAD_GB=5
```

3. Restart: `python main.py`
4. `/start` should show API mode **local Bot API**

Official docs: https://core.telegram.org/bots/api#using-a-local-bot-api-server

---

## Commands cheat sheet

- `/login` — email → password → OTP  
- `/batch` or `/courses` — choose course, bulk download + DM  
- `/download` or `/dl` — one URL  
- `/status` — session + size limits  
- `/logout` — wipe cookies  
- `/help` — short guide inside Telegram  
- `/cancel` — stop current conversation  

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| Bot ignores you | Put your real ID in `ALLOWED_USER_IDS` |
| “base_url is not configured” | Edit `sites/site_config.json` |
| Login stuck | Check field names / paths with `inspect_login_page.py` |
| No courses in `/batch` | Fix `courses_path` / selectors |
| Big file not in DM | Normal on cloud API — use local Bot API or copy from `downloads/` |
| Bot stops when you close laptop | Run on a VPS, or use `tmux`/`screen` |

---

## Security reminder

- Only you (ALLOWED_USER_IDS) can use the bot  
- Do not share `.env` or your bot token  
- If the token leaked, revoke it in @BotFather and put a new one in `.env`  
- Only automate sites/accounts you are allowed to access  
