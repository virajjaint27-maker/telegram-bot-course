"""Restrict bot usage to ALLOWED_USER_IDS."""

from __future__ import annotations

from functools import wraps
from typing import Any, Callable, Coroutine

from telegram import Update
from telegram.ext import ContextTypes

from core.config import Settings

Handler = Callable[..., Coroutine[Any, Any, Any]]


def restricted(settings: Settings) -> Callable[[Handler], Handler]:
    def decorator(func: Handler) -> Handler:
        @wraps(func)
        async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
            user = update.effective_user
            if not user or user.id not in settings.allowed_user_ids:
                if update.effective_message:
                    await update.effective_message.reply_text(
                        "⛔ Unauthorized. This bot is private.\n"
                        "Add your Telegram user ID to ALLOWED_USER_IDS in .env "
                        "(get it from @userinfobot)."
                    )
                return None
            return await func(update, context, *args, **kwargs)

        return wrapper

    return decorator
