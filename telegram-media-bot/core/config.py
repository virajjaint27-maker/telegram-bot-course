"""Load settings from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

# Built-in fallback token (same as .env).
DEFAULT_BOT_TOKEN = "8775946657:AAExVW5zXC84duoXyqAnwDA8m2tFDX1jlM4"

# 5 GiB for both download-to-disk and upload-to-DM (upload needs local Bot API).
DEFAULT_MAX_GB = 5.0
DEFAULT_HTTP_READ_TIMEOUT = 6 * 60 * 60  # 6 hours
DEFAULT_UPLOAD_TIMEOUT = 6 * 60 * 60  # 6 hours for multi-GB Telegram uploads


def _parse_ids(raw: str) -> set[int]:
    ids: set[int] = set()
    for part in (raw or "").split(","):
        part = part.strip()
        if not part or part.upper().startswith("REPLACE"):
            continue
        try:
            ids.add(int(part))
        except ValueError as exc:
            raise SystemExit(
                f"Invalid ALLOWED_USER_IDS entry: {part!r}. "
                "Use comma-separated numeric Telegram user IDs from @userinfobot."
            ) from exc
    return ids


def _gb_to_bytes(gb: float) -> int:
    return int(float(gb) * 1024**3)


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str
    allowed_user_ids: set[int]
    download_dir: Path
    sessions_dir: Path
    max_concurrent_downloads: int = 2
    http_connect_timeout: float = 30.0
    http_read_timeout: float = DEFAULT_HTTP_READ_TIMEOUT
    http_timeout: float = DEFAULT_HTTP_READ_TIMEOUT
    max_download_bytes: int = _gb_to_bytes(DEFAULT_MAX_GB)
    max_upload_bytes: int = _gb_to_bytes(DEFAULT_MAX_GB)
    upload_timeout: float = DEFAULT_UPLOAD_TIMEOUT
    # Empty = official Telegram cloud API (~50 MB upload limit).
    # Set to local Bot API, e.g. http://127.0.0.1:8081/bot  for up to 5 GB uploads.
    telegram_api_base_url: str | None = None
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    )
    extra: dict = field(default_factory=dict)

    @property
    def uses_local_bot_api(self) -> bool:
        return bool(self.telegram_api_base_url)


def load_settings() -> Settings:
    token = (os.getenv("TELEGRAM_BOT_TOKEN") or DEFAULT_BOT_TOKEN).strip()
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is missing.")

    allowed = _parse_ids(os.getenv("ALLOWED_USER_IDS", ""))
    if not allowed:
        raise SystemExit(
            "ALLOWED_USER_IDS is empty or still a placeholder.\n"
            "1) Message @userinfobot on Telegram\n"
            "2) Put your numeric ID into .env as ALLOWED_USER_IDS=123456789"
        )

    dl = Path(os.getenv("DOWNLOAD_DIR", "downloads"))
    if not dl.is_absolute():
        dl = ROOT / dl
    dl.mkdir(parents=True, exist_ok=True)

    sessions = ROOT / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)

    # Prefer GB settings; keep MB as optional override for upload only.
    max_download_gb = float(os.getenv("MAX_DOWNLOAD_GB", str(DEFAULT_MAX_GB)))
    max_upload_gb = float(
        os.getenv("MAX_UPLOAD_GB", os.getenv("MAX_DOWNLOAD_GB", str(DEFAULT_MAX_GB)))
    )
    if max_download_gb <= 0 or max_upload_gb <= 0:
        raise SystemExit("MAX_DOWNLOAD_GB / MAX_UPLOAD_GB must be > 0 (e.g. 5).")

    # Legacy: if only MAX_UPLOAD_MB is set and MAX_UPLOAD_GB is not, ignore MB when GB is defaulted.
    # Explicit MAX_UPLOAD_MB still works as override if you set USE_UPLOAD_MB=1
    if os.getenv("USE_UPLOAD_MB", "").strip() in ("1", "true", "yes"):
        max_upload_bytes = int(float(os.getenv("MAX_UPLOAD_MB", "45")) * 1024 * 1024)
    else:
        max_upload_bytes = _gb_to_bytes(max_upload_gb)

    connect_timeout = float(os.getenv("HTTP_CONNECT_TIMEOUT", "30"))
    read_timeout = float(
        os.getenv(
            "HTTP_READ_TIMEOUT",
            os.getenv("HTTP_TIMEOUT", str(DEFAULT_HTTP_READ_TIMEOUT)),
        )
    )
    if read_timeout < 600:
        read_timeout = DEFAULT_HTTP_READ_TIMEOUT

    upload_timeout = float(os.getenv("UPLOAD_TIMEOUT", str(DEFAULT_UPLOAD_TIMEOUT)))
    if upload_timeout < 600:
        upload_timeout = DEFAULT_UPLOAD_TIMEOUT

    api_base = (os.getenv("TELEGRAM_API_BASE_URL") or "").strip() or None
    # Normalize: python-telegram-bot expects base like http://host:port/bot
    if api_base and not api_base.rstrip("/").endswith("/bot"):
        api_base = api_base.rstrip("/") + "/bot"

    return Settings(
        telegram_bot_token=token,
        allowed_user_ids=allowed,
        download_dir=dl,
        sessions_dir=sessions,
        max_concurrent_downloads=max(1, int(os.getenv("MAX_CONCURRENT_DOWNLOADS", "2"))),
        http_connect_timeout=connect_timeout,
        http_read_timeout=read_timeout,
        http_timeout=read_timeout,
        max_download_bytes=_gb_to_bytes(max_download_gb),
        max_upload_bytes=max_upload_bytes,
        upload_timeout=upload_timeout,
        telegram_api_base_url=api_base,
    )
