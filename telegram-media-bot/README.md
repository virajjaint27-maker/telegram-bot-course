# Telegram Course Media Bot

Private Telegram bot that:

1. Signs you in with **email → password → email OTP** (you paste the OTP)
2. Saves session cookies
3. **`/batch`** — lists your courses, asks which one, downloads all lessons, **uploads files to your DM**
4. **`/download`** — single page media picker
5. **Large downloads** — streams files **up to 5 GB each** to disk (resume + disk checks)

**Bot token** is pre-filled in `.env`, `core/config.py`, and `bot/handlers.py`:

`8775946657:AAExVW5zXC84duoXyqAnwDA8m2tFDX1jlM4`

---

## Quick start

```bash
cd telegram-media-bot
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 1) Put YOUR Telegram user id in .env (from @userinfobot)
#    ALLOWED_USER_IDS=123456789

# 2) Point site_config at your real website
nano sites/site_config.json

python main.py
```

Open Telegram → your bot → `/start` → `/login` → `/batch`.

---

## Commands

| Command | Action |
|---------|--------|
| `/login` | email → password → OTP |
| `/batch` or `/courses` | List courses → pick one (or all) → download every lesson → **upload to DM** |
| `/download` / `/dl` | Scan one URL, pick files, download + DM |
| `/status` | Session check |
| `/logout` | Clear cookies |
| `/cancel` | Abort conversation |
| paste `https://…` | Same as `/download` after login |

---

## `/batch` flow

1. You must be logged in (`/login`).
2. Bot opens `courses_path` from config (default `/courses`).
3. Inline buttons: each course + **Download ALL courses**.
4. For the chosen course(s):
   - crawl lesson links
   - discover videos/PDFs/images on each lesson
   - save under `downloads/<Course>/<NN_Lesson>/`
   - **send each file to your private chat (DM)** if under `MAX_UPLOAD_MB` (default 45)

Files over Telegram’s bot limit stay on disk only; the bot tells you the path.

---

## Configure the website

Edit `sites/site_config.json`:

```json
{
  "base_url": "https://your-site.com",
  "login_path": "/login",
  "password_path": "/login/password",
  "otp_path": "/login/otp",
  "courses_path": "/courses",
  "email_field": "email",
  "password_field": "password",
  "otp_field": "otp",
  "combined_email_password": false
}
```

Discover form fields:

```bash
python scripts/inspect_login_page.py https://your-site.com/login
```

Tune `courses_link_selectors` and `lesson_link_selectors` if the library/curriculum HTML uses different classes.

---

## Security

- Only `ALLOWED_USER_IDS` can use the bot.
- Do **not** share this repo with the token still inside — revoke via @BotFather if leaked.
- Use only on accounts/content you are allowed to access.
- Prefer keeping `.env` private; sessions/ and downloads/ are gitignored.

---

## Project layout

```
telegram-media-bot/
├── main.py
├── .env                 # token + ALLOWED_USER_IDS
├── bot/handlers.py      # /login /batch /download + DM upload
├── core/                # config, cookies, HTTP, downloader
├── sites/
│   ├── generic_form.py  # login + course crawl + media
│   └── site_config.json
├── sessions/
└── downloads/
```

---

## Size limits (5 GB download + 5 GB upload)

| Stage | Limit | Config |
|-------|--------|--------|
| **Download to disk** | **Up to 5 GB** per file | `MAX_DOWNLOAD_GB=5` |
| **Upload to Telegram DM** | **Up to 5 GB** (needs local Bot API) | `MAX_UPLOAD_GB=5` |
| Stream / upload timeouts | 6 hours | `HTTP_READ_TIMEOUT`, `UPLOAD_TIMEOUT` |

```env
MAX_DOWNLOAD_GB=5
MAX_UPLOAD_GB=5
# For multi‑GB DM uploads:
# TELEGRAM_API_BASE_URL=http://127.0.0.1:8081/bot
```

- Streaming downloads (1 MB chunks), resume, disk-space checks  
- Without local Bot API, cloud Telegram only accepts ~50 MB in chat; bigger files stay in `downloads/`  
- See **[HOW_TO_RUN.md](HOW_TO_RUN.md)** for full run instructions  

## Notes / limits

- Classic multi-step HTML forms work best.
- DRM, CAPTCHA, Cloudflare, or pure JS video players need a custom adapter (Playwright).
- `.m3u8` may save the playlist, not a merged MP4.
- Ensure enough free disk for course batches.
