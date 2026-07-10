#!/usr/bin/env python3
"""Entry point: run the Telegram media / course batch bot."""

from __future__ import annotations

import logging
import sys

from telegram.ext import Application

from bot.handlers import BOT_TOKEN, BotApp
from core.config import load_settings
from core.downloader import DownloadManager, fmt_size
from core.session_store import SessionStore


def main() -> None:
    logging.basicConfig(
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        level=logging.INFO,
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    settings = load_settings()
    token = settings.telegram_bot_token or BOT_TOKEN

    sessions = SessionStore(settings.sessions_dir)
    downloader = DownloadManager(
        settings.download_dir,
        max_concurrent=settings.max_concurrent_downloads,
        max_bytes=settings.max_download_bytes,
    )
    app_logic = BotApp(settings, sessions, downloader)

    builder = (
        Application.builder()
        .token(token)
        .concurrent_updates(True)
        .connect_timeout(60.0)
        .read_timeout(settings.upload_timeout)
        .write_timeout(settings.upload_timeout)
        .pool_timeout(60.0)
        .get_updates_read_timeout(30.0)
    )

    # Local Bot API server enables multi‑GB uploads to Telegram DMs
    if settings.telegram_api_base_url:
        builder = builder.base_url(settings.telegram_api_base_url)
        # Local server also serves files from disk paths when configured
        local_file_url = settings.telegram_api_base_url.replace("/bot", "/file/bot")
        builder = builder.base_file_url(local_file_url)
        logging.info("Using LOCAL Bot API: %s", settings.telegram_api_base_url)
    else:
        logging.warning(
            "No TELEGRAM_API_BASE_URL set — DM uploads over ~50 MB will stay on disk only. "
            "Download-to-disk still supports up to %s.",
            fmt_size(settings.max_download_bytes),
        )

    application = builder.build()

    for handler in app_logic.build_handlers():
        application.add_handler(handler)

    logging.info(
        "Bot starting | token …%s | users %s | DL %s | UL %s | local_api=%s | dir %s",
        token[-8:],
        sorted(settings.allowed_user_ids),
        fmt_size(settings.max_download_bytes),
        fmt_size(settings.max_upload_bytes),
        settings.uses_local_bot_api,
        settings.download_dir,
    )
    application.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
