"""Command and conversation handlers — login, single download, batch courses."""

from __future__ import annotations

import html
import logging
import time
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from bot.auth_guard import restricted
from bot.states import (
    UD_ADAPTER,
    UD_BATCH_RUNNING,
    UD_LOGIN_CTX,
    UD_PENDING_COURSES,
    UD_PENDING_ITEMS,
    WAIT_BATCH_CHOICE,
    WAIT_DOWNLOAD_URL,
    WAIT_EMAIL,
    WAIT_MEDIA_CHOICE,
    WAIT_OTP,
    WAIT_PASSWORD,
)
from core.config import Settings
from core.downloader import DownloadManager, fmt_size, sanitize_dirname, upload_to_dm
from core.http_client import build_client, cookies_to_dict, merge_cookie_records
from core.session_store import SessionStore
from sites.base import AuthStep, Course, MediaItem
from sites.registry import get_adapter, list_adapters

logger = logging.getLogger(__name__)

# Token embedded here as requested (also in .env / config DEFAULT_BOT_TOKEN)
BOT_TOKEN = "8775946657:AAExVW5zXC84duoXyqAnwDA8m2tFDX1jlM4"


class BotApp:
    def __init__(
        self,
        settings: Settings,
        sessions: SessionStore,
        downloader: DownloadManager,
    ) -> None:
        self.settings = settings
        self.sessions = sessions
        self.downloader = downloader
        self.guard = restricted(settings)

    # ------------------------------------------------------------------ helpers
    def _adapter(self, context: ContextTypes.DEFAULT_TYPE, name: str | None = None):
        chosen = name or context.user_data.get(UD_ADAPTER) or "generic_form"
        context.user_data[UD_ADAPTER] = chosen
        return get_adapter(chosen)

    def _client_for_user(self, user_id: int, base_url: str | None = None):
        data = self.sessions.load(user_id) or {}
        cookies = data.get("cookies") if isinstance(data.get("cookies"), dict) else {}
        base = base_url or data.get("base_url")
        return build_client(self.settings, cookies=cookies, base_url=base)

    async def _save_auth(self, user_id: int, session_data: dict[str, Any]) -> None:
        existing = self.sessions.load(user_id) or {}
        merged = {**existing, **session_data, "authenticated": True}
        self.sessions.save(user_id, merged)

    def _require_login_msg(self) -> str:
        return "Not logged in. Run /login first (email → password → OTP)."

    # ------------------------------------------------------------------ handlers list
    def build_handlers(self) -> list:
        g = self.guard

        login_conv = ConversationHandler(
            entry_points=[CommandHandler("login", g(self.cmd_login))],
            states={
                WAIT_EMAIL: [
                    MessageHandler(filters.TEXT & ~filters.COMMAND, g(self.on_email))
                ],
                WAIT_PASSWORD: [
                    MessageHandler(filters.TEXT & ~filters.COMMAND, g(self.on_password))
                ],
                WAIT_OTP: [
                    MessageHandler(filters.TEXT & ~filters.COMMAND, g(self.on_otp))
                ],
            },
            fallbacks=[
                CommandHandler("cancel", g(self.cmd_cancel)),
                CommandHandler("logout", g(self.cmd_logout)),
            ],
            name="login_flow",
            persistent=False,
            allow_reentry=True,
        )

        download_conv = ConversationHandler(
            entry_points=[
                CommandHandler("download", g(self.cmd_download)),
                CommandHandler("dl", g(self.cmd_download)),
                MessageHandler(
                    filters.TEXT
                    & ~filters.COMMAND
                    & filters.Regex(r"(?i)^https?://\S+"),
                    g(self.on_bare_url),
                ),
            ],
            states={
                WAIT_DOWNLOAD_URL: [
                    MessageHandler(
                        filters.TEXT & ~filters.COMMAND, g(self.on_download_url)
                    )
                ],
                WAIT_MEDIA_CHOICE: [
                    CallbackQueryHandler(g(self.on_media_choice), pattern=r"^dl:"),
                    CommandHandler("cancel", g(self.cmd_cancel)),
                ],
            },
            fallbacks=[CommandHandler("cancel", g(self.cmd_cancel))],
            name="download_flow",
            persistent=False,
            allow_reentry=True,
        )

        batch_conv = ConversationHandler(
            entry_points=[
                CommandHandler("batch", g(self.cmd_batch)),
                CommandHandler("courses", g(self.cmd_batch)),
            ],
            states={
                WAIT_BATCH_CHOICE: [
                    CallbackQueryHandler(g(self.on_batch_choice), pattern=r"^batch:"),
                    CommandHandler("cancel", g(self.cmd_cancel)),
                ],
            },
            fallbacks=[CommandHandler("cancel", g(self.cmd_cancel))],
            name="batch_flow",
            persistent=False,
            allow_reentry=True,
        )

        return [
            CommandHandler("start", g(self.cmd_start)),
            CommandHandler("help", g(self.cmd_help)),
            CommandHandler("status", g(self.cmd_status)),
            CommandHandler("logout", g(self.cmd_logout)),
            CommandHandler("sites", g(self.cmd_sites)),
            CommandHandler("cancel", g(self.cmd_cancel)),
            login_conv,
            batch_conv,
            download_conv,
        ]

    # ------------------------------------------------------------------ basic cmds
    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        assert user
        logged = self.sessions.is_authenticated(user.id)
        max_dl = fmt_size(self.settings.max_download_bytes)
        max_up = fmt_size(self.settings.max_upload_bytes)
        api_mode = (
            "local Bot API (multi‑GB OK)"
            if self.settings.uses_local_bot_api
            else "cloud API (~50 MB unless local server)"
        )
        text = (
            f"Hi {html.escape(user.first_name or 'there')} 👋\n\n"
            "Private site media bot — login, then download courses to this DM.\n\n"
            f"Session: {'✅ logged in' if logged else '❌ not logged in'}\n"
            f"Download: <b>up to {html.escape(max_dl)}</b> per file\n"
            f"Upload to DM: <b>up to {html.escape(max_up)}</b>\n"
            f"API mode: <code>{html.escape(api_mode)}</code>\n\n"
            "<b>Commands</b>\n"
            "/login — email → password → email OTP\n"
            "/batch — pick a course → download all lessons → send to DM\n"
            "/download — paste a single page URL\n"
            "/status — session + size limits\n"
            "/logout — clear cookies\n"
            "/help — how to run & how it works\n"
            "/cancel — abort current step\n\n"
            "After login you can also paste a bare https:// URL."
        )
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)

    async def cmd_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        max_dl = fmt_size(self.settings.max_download_bytes)
        max_up = fmt_size(self.settings.max_upload_bytes)
        local = self.settings.uses_local_bot_api
        text = (
            "<b>How this bot works</b>\n"
            "1. /login → you send email, password, then OTP from your email\n"
            "2. Bot keeps session cookies\n"
            "3. /batch lists courses → you pick one → downloads all media\n"
            "4. Each file is saved under <code>downloads/</code> then uploaded to this DM\n\n"
            "<b>How to run</b>\n"
            "1. Set <code>ALLOWED_USER_IDS</code> in <code>.env</code> (@userinfobot)\n"
            "2. Edit <code>sites/site_config.json</code> with your website URLs\n"
            "3. <code>python main.py</code> (keep the terminal open)\n"
            "4. Chat with the bot on Telegram\n\n"
            "<b>Size limits (both 5 GB)</b>\n"
            f"• Download: {html.escape(max_dl)} (<code>MAX_DOWNLOAD_GB=5</code>)\n"
            f"• Upload to DM: {html.escape(max_up)} (<code>MAX_UPLOAD_GB=5</code>)\n"
            + (
                "• Local Bot API: <b>enabled</b> — large DM uploads allowed\n"
                if local
                else (
                    "• Local Bot API: <b>not set</b>\n"
                    "  Cloud Telegram only accepts ~50 MB per file.\n"
                    "  For real 5 GB uploads to DM, run a local Bot API server and set "
                    "<code>TELEGRAM_API_BASE_URL</code> (see README).\n"
                    "  Without it, big files still download to disk; bot sends the path.\n"
                )
            )
            + "\nStreaming + resume + disk checks are enabled for multi‑GB files."
        )
        await update.effective_message.reply_text(text, parse_mode=ParseMode.HTML)

    async def cmd_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        assert user
        data = self.sessions.load(user.id)
        if not data or not data.get("authenticated"):
            await update.effective_message.reply_text("❌ Not logged in. Use /login")
            return
        base = data.get("base_url") or "?"
        adapter = data.get("adapter") or "?"
        n_cookies = len(data.get("cookies") or {})
        async with self._client_for_user(user.id) as client:
            try:
                site = get_adapter(adapter if adapter != "?" else "generic_form")
                ok = await site.is_session_valid(client)
            except Exception as e:  # noqa: BLE001
                ok = False
                logger.warning("session check failed: %s", e)
        api_mode = (
            "local Bot API"
            if self.settings.uses_local_bot_api
            else "cloud (set TELEGRAM_API_BASE_URL for 5GB DM)"
        )
        await update.effective_message.reply_text(
            f"{'✅' if ok else '⚠️'} Session file present\n"
            f"Adapter: <code>{html.escape(str(adapter))}</code>\n"
            f"Base: <code>{html.escape(str(base))}</code>\n"
            f"Cookies: {n_cookies}\n"
            f"Live check: {'valid' if ok else 'maybe expired — try /login again'}\n"
            f"Max download: {fmt_size(self.settings.max_download_bytes)}\n"
            f"Max DM upload: {fmt_size(self.settings.max_upload_bytes)}\n"
            f"API: {html.escape(api_mode)}",
            parse_mode=ParseMode.HTML,
        )

    async def cmd_logout(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        user = update.effective_user
        assert user
        cleared = self.sessions.clear(user.id)
        context.user_data.clear()
        await update.effective_message.reply_text(
            "Logged out. Session cleared." if cleared else "No session was stored."
        )
        return ConversationHandler.END

    async def cmd_sites(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        lines = ["Available site adapters:"]
        for name, desc in list_adapters():
            lines.append(f"• <code>{html.escape(name)}</code> — {html.escape(desc)}")
        lines.append(
            "\nDefault: <code>generic_form</code> via <code>sites/site_config.json</code>."
        )
        await update.effective_message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)

    async def cmd_cancel(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        context.user_data.pop(UD_LOGIN_CTX, None)
        context.user_data.pop(UD_PENDING_ITEMS, None)
        context.user_data.pop(UD_PENDING_COURSES, None)
        context.user_data[UD_BATCH_RUNNING] = False
        await update.effective_message.reply_text("Cancelled.")
        return ConversationHandler.END

    # ------------------------------------------------------------------ login
    async def cmd_login(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        user = update.effective_user
        assert user
        await update.effective_message.reply_chat_action(ChatAction.TYPING)
        site = self._adapter(context)
        async with build_client(
            self.settings, base_url=getattr(site, "base_url", None)
        ) as client:
            result = await site.start_login(client)
            context.user_data["_cookie_bootstrap"] = cookies_to_dict(client)

        context.user_data[UD_LOGIN_CTX] = result.context
        if result.step == AuthStep.FAILED:
            await update.effective_message.reply_text(result.message)
            return ConversationHandler.END
        await update.effective_message.reply_text(result.message)
        if result.step == AuthStep.EMAIL:
            return WAIT_EMAIL
        if result.step == AuthStep.PASSWORD:
            return WAIT_PASSWORD
        return ConversationHandler.END

    def _restore_login_client(self, context: ContextTypes.DEFAULT_TYPE, site):
        cookies = context.user_data.get("_cookie_bootstrap") or {}
        return build_client(
            self.settings, cookies=cookies, base_url=getattr(site, "base_url", None)
        )

    async def on_email(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        user = update.effective_user
        assert user
        email = (update.effective_message.text or "").strip()
        try:
            await update.effective_message.delete()
        except Exception:  # noqa: BLE001
            pass
        await context.bot.send_message(user.id, "⏳ Submitting email…")

        site = self._adapter(context)
        ctx = context.user_data.get(UD_LOGIN_CTX) or {}
        async with self._restore_login_client(context, site) as client:
            result = await site.submit_email(client, email, ctx)
            context.user_data["_cookie_bootstrap"] = cookies_to_dict(client)

        context.user_data[UD_LOGIN_CTX] = result.context
        await context.bot.send_message(user.id, result.message)

        if result.step == AuthStep.PASSWORD:
            return WAIT_PASSWORD
        if result.step == AuthStep.OTP:
            return WAIT_OTP
        if result.step == AuthStep.DONE and result.authenticated:
            await self._save_auth(user.id, result.session_data)
            return ConversationHandler.END
        if result.step == AuthStep.EMAIL:
            return WAIT_EMAIL
        return ConversationHandler.END

    async def on_password(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        user = update.effective_user
        assert user
        password = update.effective_message.text or ""
        try:
            await update.effective_message.delete()
        except Exception:  # noqa: BLE001
            pass
        await context.bot.send_message(user.id, "⏳ Submitting password…")

        site = self._adapter(context)
        ctx = context.user_data.get(UD_LOGIN_CTX) or {}
        async with self._restore_login_client(context, site) as client:
            result = await site.submit_password(client, password, ctx)
            context.user_data["_cookie_bootstrap"] = cookies_to_dict(client)
            if result.authenticated and result.session_data:
                result.session_data = merge_cookie_records(result.session_data, client)
                result.session_data["authenticated"] = True

        context.user_data[UD_LOGIN_CTX] = result.context
        await context.bot.send_message(user.id, result.message)

        if result.step == AuthStep.OTP:
            return WAIT_OTP
        if result.step == AuthStep.PASSWORD:
            return WAIT_PASSWORD
        if result.step == AuthStep.DONE and result.authenticated:
            await self._save_auth(user.id, result.session_data)
            context.user_data.pop(UD_LOGIN_CTX, None)
            return ConversationHandler.END
        return ConversationHandler.END

    async def on_otp(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        user = update.effective_user
        assert user
        otp = (update.effective_message.text or "").strip()
        try:
            await update.effective_message.delete()
        except Exception:  # noqa: BLE001
            pass
        await context.bot.send_message(user.id, "⏳ Submitting OTP…")

        site = self._adapter(context)
        ctx = context.user_data.get(UD_LOGIN_CTX) or {}
        async with self._restore_login_client(context, site) as client:
            result = await site.submit_otp(client, otp, ctx)
            context.user_data["_cookie_bootstrap"] = cookies_to_dict(client)
            if result.authenticated and result.session_data:
                result.session_data = merge_cookie_records(result.session_data, client)
                result.session_data["authenticated"] = True

        context.user_data[UD_LOGIN_CTX] = result.context
        await context.bot.send_message(user.id, result.message)

        if result.step == AuthStep.OTP:
            return WAIT_OTP
        if result.step == AuthStep.DONE and result.authenticated:
            await self._save_auth(user.id, result.session_data)
            context.user_data.pop(UD_LOGIN_CTX, None)
            context.user_data.pop("_cookie_bootstrap", None)
            return ConversationHandler.END
        return ConversationHandler.END

    # ------------------------------------------------------------------ single download
    async def cmd_download(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        user = update.effective_user
        assert user
        if not self.sessions.is_authenticated(user.id):
            await update.effective_message.reply_text(self._require_login_msg())
            return ConversationHandler.END
        if context.args:
            return await self._process_page_url(update, context, context.args[0].strip())
        await update.effective_message.reply_text(
            "Send the page URL that contains the video/files you want."
        )
        return WAIT_DOWNLOAD_URL

    async def on_download_url(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> int:
        url = (update.effective_message.text or "").strip()
        return await self._process_page_url(update, context, url)

    async def on_bare_url(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        user = update.effective_user
        assert user
        if not self.sessions.is_authenticated(user.id):
            await update.effective_message.reply_text(
                "Looks like a URL. Log in first with /login, then paste it again."
            )
            return ConversationHandler.END
        url = (update.effective_message.text or "").strip().split()[0]
        return await self._process_page_url(update, context, url)

    async def _process_page_url(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE, url: str
    ) -> int:
        user = update.effective_user
        assert user
        if not url.lower().startswith(("http://", "https://")):
            await update.effective_message.reply_text("Please send a full http(s) URL.")
            return WAIT_DOWNLOAD_URL

        await update.effective_message.reply_chat_action(ChatAction.TYPING)
        status = await update.effective_message.reply_text(
            f"🔍 Scanning\n<code>{html.escape(url)}</code>",
            parse_mode=ParseMode.HTML,
        )

        data = self.sessions.load(user.id) or {}
        adapter_name = data.get("adapter") or "generic_form"
        site = get_adapter(adapter_name)

        try:
            async with self._client_for_user(user.id) as client:
                items = await site.discover_media(client, url)
                merged = merge_cookie_records(data, client)
                merged["authenticated"] = True
                self.sessions.save(user.id, merged)
        except Exception as e:  # noqa: BLE001
            logger.exception("discover failed")
            await status.edit_text(f"Failed to scan page: {e}")
            return ConversationHandler.END

        if not items:
            await status.edit_text(
                "No downloadable media found on that page.\n"
                "Try a lesson URL or tune media selectors in site_config.json."
            )
            return ConversationHandler.END

        items = items[:40]
        context.user_data[UD_PENDING_ITEMS] = [
            {
                "url": i.url,
                "title": i.title,
                "kind": i.kind,
                "filename": i.filename,
                "headers": i.headers,
            }
            for i in items
        ]

        keyboard = []
        for idx, item in enumerate(items):
            label = f"{item.kind}: {(item.title or item.filename or item.url)[:40]}"
            keyboard.append([InlineKeyboardButton(label, callback_data=f"dl:{idx}")])
        keyboard.append(
            [
                InlineKeyboardButton("⬇️ Download ALL + DM", callback_data="dl:all"),
                InlineKeyboardButton("❌ Cancel", callback_data="dl:cancel"),
            ]
        )

        await status.edit_text(
            f"Found <b>{len(items)}</b> item(s). Pick one or download all "
            f"(files are saved + uploaded to this DM when possible):",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return WAIT_MEDIA_CHOICE

    async def on_media_choice(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> int:
        query = update.callback_query
        await query.answer()
        user = update.effective_user
        assert user
        data_cb = query.data or ""
        raw = context.user_data.get(UD_PENDING_ITEMS) or []

        if data_cb == "dl:cancel":
            context.user_data.pop(UD_PENDING_ITEMS, None)
            await query.edit_message_text("Cancelled.")
            return ConversationHandler.END

        if data_cb == "dl:all":
            indices = list(range(len(raw)))
        elif data_cb.startswith("dl:"):
            try:
                indices = [int(data_cb.split(":", 1)[1])]
            except ValueError:
                await query.edit_message_text("Bad selection.")
                return ConversationHandler.END
        else:
            await query.edit_message_text("Unknown action.")
            return ConversationHandler.END

        await query.edit_message_text(f"Starting {len(indices)} download(s) → DM…")

        session = self.sessions.load(user.id) or {}
        adapter_name = session.get("adapter") or "generic_form"
        site = get_adapter(adapter_name)

        async with self._client_for_user(user.id) as client:
            for n, idx in enumerate(indices, start=1):
                if idx < 0 or idx >= len(raw):
                    continue
                meta = raw[idx]
                item = MediaItem(
                    url=meta["url"],
                    title=meta.get("title") or "file",
                    kind=meta.get("kind") or "file",
                    filename=meta.get("filename"),
                    headers=meta.get("headers") or {},
                )
                try:
                    item = await site.resolve_direct_url(client, item)
                except Exception:  # noqa: BLE001
                    logger.exception("resolve_direct_url failed")

                await self._download_and_dm(
                    context,
                    user.id,
                    client,
                    item,
                    dest_subdir="single",
                    progress_label=f"({n}/{len(indices)})",
                )

            merged = merge_cookie_records(session, client)
            merged["authenticated"] = True
            self.sessions.save(user.id, merged)

        context.user_data.pop(UD_PENDING_ITEMS, None)
        await context.bot.send_message(user.id, "✅ Done. Files sent to this chat when size allowed.")
        return ConversationHandler.END

    # ------------------------------------------------------------------ BATCH / courses
    async def cmd_batch(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
        user = update.effective_user
        assert user
        if not self.sessions.is_authenticated(user.id):
            await update.effective_message.reply_text(self._require_login_msg())
            return ConversationHandler.END
        if context.user_data.get(UD_BATCH_RUNNING):
            await update.effective_message.reply_text(
                "A batch job is already running. Wait or /cancel."
            )
            return ConversationHandler.END

        await update.effective_message.reply_chat_action(ChatAction.TYPING)
        status = await update.effective_message.reply_text(
            "📚 Loading your courses library…"
        )

        session = self.sessions.load(user.id) or {}
        adapter_name = session.get("adapter") or "generic_form"
        site = get_adapter(adapter_name)

        try:
            async with self._client_for_user(user.id) as client:
                courses = await site.list_courses(client)
                merged = merge_cookie_records(session, client)
                merged["authenticated"] = True
                self.sessions.save(user.id, merged)
        except Exception as e:  # noqa: BLE001
            logger.exception("list_courses failed")
            await status.edit_text(
                f"Could not list courses: {e}\n"
                "Set <code>courses_path</code> and selectors in site_config.json, "
                "or send a course URL with /download.",
                parse_mode=ParseMode.HTML,
            )
            return ConversationHandler.END

        if not courses:
            await status.edit_text(
                "No courses found on the library page.\n"
                "• Check <code>courses_path</code> in site_config.json\n"
                "• Or use /download with a course URL",
                parse_mode=ParseMode.HTML,
            )
            return ConversationHandler.END

        courses = courses[:40]
        context.user_data[UD_PENDING_COURSES] = [
            {
                "title": c.title,
                "url": c.url,
                "course_id": c.course_id,
                "description": c.description,
            }
            for c in courses
        ]

        keyboard: list[list[InlineKeyboardButton]] = []
        for idx, c in enumerate(courses):
            label = f"📘 {c.title[:50]}"
            keyboard.append(
                [InlineKeyboardButton(label, callback_data=f"batch:{idx}")]
            )
        keyboard.append(
            [
                InlineKeyboardButton(
                    "⬇️ Download ALL courses", callback_data="batch:all"
                )
            ]
        )
        keyboard.append(
            [InlineKeyboardButton("❌ Cancel", callback_data="batch:cancel")]
        )

        await status.edit_text(
            f"Found <b>{len(courses)}</b> course(s).\n"
            "Which course do you want to download?\n"
            "Everything is saved on disk and uploaded to <b>this DM</b>.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return WAIT_BATCH_CHOICE

    async def on_batch_choice(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> int:
        query = update.callback_query
        await query.answer()
        user = update.effective_user
        assert user
        data_cb = query.data or ""
        raw = context.user_data.get(UD_PENDING_COURSES) or []

        if data_cb == "batch:cancel":
            context.user_data.pop(UD_PENDING_COURSES, None)
            await query.edit_message_text("Batch cancelled.")
            return ConversationHandler.END

        if data_cb == "batch:all":
            indices = list(range(len(raw)))
        elif data_cb.startswith("batch:"):
            try:
                indices = [int(data_cb.split(":", 1)[1])]
            except ValueError:
                await query.edit_message_text("Bad selection.")
                return ConversationHandler.END
        else:
            await query.edit_message_text("Unknown action.")
            return ConversationHandler.END

        if not indices:
            await query.edit_message_text("Nothing selected.")
            return ConversationHandler.END

        courses = [
            Course(
                title=raw[i]["title"],
                url=raw[i]["url"],
                course_id=raw[i].get("course_id") or str(i),
                description=raw[i].get("description") or "",
            )
            for i in indices
            if 0 <= i < len(raw)
        ]

        await query.edit_message_text(
            f"🚀 Batch started for <b>{len(courses)}</b> course(s).\n"
            "I'll message progress in this DM…",
            parse_mode=ParseMode.HTML,
        )
        context.user_data[UD_BATCH_RUNNING] = True
        context.user_data.pop(UD_PENDING_COURSES, None)

        # Run batch (long job) — still inside handler; PTB allows concurrent_updates
        try:
            await self._run_batch(context, user.id, courses)
        finally:
            context.user_data[UD_BATCH_RUNNING] = False

        return ConversationHandler.END

    async def _run_batch(
        self,
        context: ContextTypes.DEFAULT_TYPE,
        user_id: int,
        courses: list[Course],
    ) -> None:
        session = self.sessions.load(user_id) or {}
        adapter_name = session.get("adapter") or "generic_form"
        site = get_adapter(adapter_name)

        total_files = 0
        total_uploaded = 0
        total_failed = 0

        async with self._client_for_user(user_id) as client:
            for ci, course in enumerate(courses, start=1):
                await context.bot.send_message(
                    user_id,
                    f"📘 Course {ci}/{len(courses)}: <b>{html.escape(course.title)}</b>\n"
                    f"<code>{html.escape(course.url)}</code>\n"
                    "Fetching lessons…",
                    parse_mode=ParseMode.HTML,
                )
                try:
                    lessons = await site.list_lessons(client, course)
                except Exception as e:  # noqa: BLE001
                    logger.exception("list_lessons failed")
                    await context.bot.send_message(
                        user_id, f"❌ Could not list lessons: {e}"
                    )
                    total_failed += 1
                    continue

                await context.bot.send_message(
                    user_id,
                    f"Found <b>{len(lessons)}</b> lesson(s). Downloading media…",
                    parse_mode=ParseMode.HTML,
                )

                course_dir = sanitize_dirname(course.title)
                for li, lesson in enumerate(lessons, start=1):
                    await context.bot.send_chat_action(user_id, ChatAction.TYPING)
                    try:
                        items = await site.discover_media(client, lesson.url)
                    except Exception as e:  # noqa: BLE001
                        logger.warning("lesson media fail %s: %s", lesson.url, e)
                        await context.bot.send_message(
                            user_id,
                            f"⚠️ Lesson {li}/{len(lessons)} "
                            f"<i>{html.escape(lesson.title)}</i>: scan failed ({e})",
                            parse_mode=ParseMode.HTML,
                        )
                        continue

                    if not items:
                        await context.bot.send_message(
                            user_id,
                            f"• Lesson {li}/{len(lessons)} "
                            f"<i>{html.escape(lesson.title)}</i>: no media found",
                            parse_mode=ParseMode.HTML,
                        )
                        continue

                    lesson_dir = f"{li:02d}_{sanitize_dirname(lesson.title)}"
                    sub = f"{course_dir}/{lesson_dir}"

                    await context.bot.send_message(
                        user_id,
                        f"• Lesson {li}/{len(lessons)} "
                        f"<i>{html.escape(lesson.title)}</i>: "
                        f"{len(items)} file(s)",
                        parse_mode=ParseMode.HTML,
                    )

                    for item in items:
                        try:
                            item = await site.resolve_direct_url(client, item)
                        except Exception:  # noqa: BLE001
                            pass
                        ok_dl, ok_up = await self._download_and_dm(
                            context,
                            user_id,
                            client,
                            item,
                            dest_subdir=sub,
                            progress_label=f"c{ci} l{li}",
                            quiet_progress=True,
                        )
                        if ok_dl:
                            total_files += 1
                        else:
                            total_failed += 1
                        if ok_up:
                            total_uploaded += 1

                await context.bot.send_message(
                    user_id,
                    f"✅ Finished course: <b>{html.escape(course.title)}</b>",
                    parse_mode=ParseMode.HTML,
                )

            merged = merge_cookie_records(session, client)
            merged["authenticated"] = True
            self.sessions.save(user_id, merged)

        await context.bot.send_message(
            user_id,
            "🏁 <b>Batch complete</b>\n"
            f"Files downloaded: {total_files}\n"
            f"Uploaded to DM: {total_uploaded}\n"
            f"Failed: {total_failed}\n"
            f"Folder: <code>{html.escape(str(self.settings.download_dir))}</code>",
            parse_mode=ParseMode.HTML,
        )

    async def _download_and_dm(
        self,
        context: ContextTypes.DEFAULT_TYPE,
        user_id: int,
        client,
        item: MediaItem,
        *,
        dest_subdir: str,
        progress_label: str = "",
        quiet_progress: bool = False,
    ) -> tuple[bool, bool]:
        """Download one item and upload to DM. Returns (downloaded_ok, uploaded_ok)."""
        dest = self.settings.download_dir / dest_subdir
        label = f"{progress_label} ".strip()
        progress_msg = None
        if not quiet_progress:
            progress_msg = await context.bot.send_message(
                user_id,
                f"⬇️ {label} starting\n<code>{html.escape(item.url[:200])}</code>",
                parse_mode=ParseMode.HTML,
            )

        last_edit = {"t": 0.0}

        async def on_progress(done: int, total: int | None, name: str) -> None:
            if quiet_progress or progress_msg is None:
                return
            now = time.time()
            if now - last_edit["t"] < 1.5 and total and done < total:
                return
            last_edit["t"] = now
            if total:
                pct = 100.0 * done / total
                bar = int(pct // 10)
                text = (
                    f"⬇️ {html.escape(label)} <code>{html.escape(name)}</code>\n"
                    f"[{'█' * bar}{'░' * (10 - bar)}] {pct:.0f}%\n"
                    f"{fmt_size(done)} / {fmt_size(total)}"
                )
            else:
                text = (
                    f"⬇️ {html.escape(label)} <code>{html.escape(name)}</code>\n"
                    f"{fmt_size(done)} downloaded"
                )
            try:
                await progress_msg.edit_text(text, parse_mode=ParseMode.HTML)
            except Exception:  # noqa: BLE001
                pass

        try:
            path = await self.downloader.download(
                client,
                item.url,
                dest_dir=dest,
                filename=item.filename,
                headers=item.headers,
                on_progress=on_progress,
                max_bytes=self.settings.max_download_bytes,
            )
        except Exception as e:  # noqa: BLE001
            logger.exception("download failed")
            msg = f"❌ {label} download failed: {e}"
            if progress_msg:
                await progress_msg.edit_text(msg)
            else:
                await context.bot.send_message(user_id, msg)
            return False, False

        size = path.stat().st_size
        if size > self.settings.max_upload_bytes:
            summary = (
                f"💾 <code>{html.escape(path.name)}</code> — "
                f"saved {fmt_size(size)} on disk (over upload limit "
                f"{fmt_size(self.settings.max_upload_bytes)}).\n"
                f"Path: <code>{html.escape(str(path))}</code>"
            )
            if progress_msg:
                try:
                    await progress_msg.edit_text(summary, parse_mode=ParseMode.HTML)
                except Exception:  # noqa: BLE001
                    await context.bot.send_message(
                        user_id, summary, parse_mode=ParseMode.HTML
                    )
            else:
                await context.bot.send_message(
                    user_id, summary, parse_mode=ParseMode.HTML
                )
            return True, False

        # Multi-GB upload can take a long time
        if size > 50 * 1024 * 1024:
            note = (
                f"📤 Uploading {fmt_size(size)} to DM "
                f"({'local API' if self.settings.uses_local_bot_api else 'cloud API'})…"
            )
            if progress_msg:
                try:
                    await progress_msg.edit_text(note)
                except Exception:  # noqa: BLE001
                    await context.bot.send_message(user_id, note)
            else:
                await context.bot.send_message(user_id, note)

        await context.bot.send_chat_action(user_id, ChatAction.UPLOAD_DOCUMENT)
        ok, info = await upload_to_dm(
            context.bot,
            user_id,
            path,
            kind=item.kind if size <= 2 * 1024**3 else "file",
            caption=f"{item.title[:100]}\n{path.name}" if item.title else path.name,
            max_bytes=self.settings.max_upload_bytes,
            read_timeout=self.settings.upload_timeout,
            write_timeout=self.settings.upload_timeout,
            uses_local_api=self.settings.uses_local_bot_api,
        )
        summary = (
            f"{'✅' if ok else '💾'} {html.escape(path.name)} — {html.escape(info)}"
        )
        if progress_msg:
            try:
                await progress_msg.edit_text(summary, parse_mode=ParseMode.HTML)
            except Exception:  # noqa: BLE001
                await context.bot.send_message(
                    user_id, summary, parse_mode=ParseMode.HTML
                )
        else:
            await context.bot.send_message(user_id, summary, parse_mode=ParseMode.HTML)
        return True, ok
