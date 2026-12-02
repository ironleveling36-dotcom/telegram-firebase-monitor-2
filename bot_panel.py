"""
bot_panel.py — Admin-only control panel.
Everything (API_ID, API_HASH, phone, OTP, 2FA) is entered inside the bot.
"""
from __future__ import annotations

import csv
import io
import logging
from typing import TYPE_CHECKING

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputFile,
)
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

if TYPE_CHECKING:
    from db import LinkStore
    from user_client import UserMonitor
    from config import Settings

logger = logging.getLogger("bot_panel")


def _admin_only(func):
    async def wrapper(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user = update.effective_user
        if not user or user.id != self.admin_id:
            if update.callback_query:
                await update.callback_query.answer("Unauthorized", show_alert=True)
            elif update.message:
                await update.message.reply_text("Unauthorized.")
            return
        return await func(self, update, context)
    return wrapper


class AdminPanel:
    def __init__(
        self,
        bot_token: str,
        admin_id: int,
        store: "LinkStore",
        monitor: "UserMonitor",
        settings: "Settings",
    ):
        self.bot_token = bot_token
        self.admin_id = admin_id
        self.store = store
        self.monitor = monitor
        self.settings = settings
        self.app: Application | None = None

    def build(self) -> Application:
        self.app = (
            Application.builder()
            .token(self.bot_token)
            .concurrent_updates(True)
            .build()
        )
        self.app.add_handler(CommandHandler("start", self.cmd_start))
        self.app.add_handler(CallbackQueryHandler(self.on_callback))
        self.app.add_handler(
            MessageHandler(filters.TEXT & ~filters.COMMAND, self.on_text)
        )
        return self.app

    def main_kb(self) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("📡 Status", callback_data="status"),
                    InlineKeyboardButton("🔗 Links", callback_data="links:0"),
                ],
                [
                    InlineKeyboardButton("🔍 Search", callback_data="search"),
                    InlineKeyboardButton("📤 Export CSV", callback_data="export"),
                ],
                [
                    InlineKeyboardButton("⚙️ Setup / Login", callback_data="setup_menu"),
                    InlineKeyboardButton("➕ Add link", callback_data="add_link"),
                ],
                [InlineKeyboardButton("🗑 Purge all", callback_data="purge_confirm")],
            ]
        )

    def _otp_kb(self) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🔄 Resend OTP", callback_data="resend_otp")],
                [InlineKeyboardButton("Cancel", callback_data="home")],
            ]
        )

    def setup_kb(self) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("1️⃣ Set API_ID + API_HASH", callback_data="set_api")],
                [InlineKeyboardButton("2️⃣ Login (phone → OTP → 2FA)", callback_data="login_start")],
                [InlineKeyboardButton("🔄 Resend OTP", callback_data="resend_otp")],
                [InlineKeyboardButton("🏠 Home", callback_data="home")],
            ]
        )

    def links_kb(self, page: int, total: int, page_size: int = 8) -> InlineKeyboardMarkup:
        rows = []
        max_page = max(0, (total - 1) // page_size)
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("◀ Prev", callback_data=f"links:{page-1}"))
        nav.append(InlineKeyboardButton(f"{page+1}/{max_page+1}", callback_data="noop"))
        if page < max_page:
            nav.append(InlineKeyboardButton("Next ▶", callback_data=f"links:{page+1}"))
        if nav:
            rows.append(nav)
        rows.append([InlineKeyboardButton("🏠 Home", callback_data="home")])
        return InlineKeyboardMarkup(rows)

    def link_detail_kb(self, link_id: int) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("📋 Copy URL", callback_data=f"copy:{link_id}"),
                    InlineKeyboardButton("✅ Mark seen", callback_data=f"status:{link_id}:seen"),
                ],
                [
                    InlineKeyboardButton("🗑 Delete", callback_data=f"del:{link_id}"),
                    InlineKeyboardButton("◀ Back", callback_data="links:0"),
                ],
            ]
        )

    @_admin_only
    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        await update.message.reply_text(
            "🥔 *Potato Firebase Monitor*\n\n"
            "Everything is configured *inside this bot*.\n"
            "Railway only needs `BOT_TOKEN` + `ADMIN_ID`.\n\n"
            "Flow:\n"
            "1. Setup → Set API\\_ID + API\\_HASH\n"
            "2. Setup → Login (phone → OTP → 2FA)\n"
            "3. Monitoring starts automatically",
            parse_mode="Markdown",
            reply_markup=self.main_kb(),
        )

    @_admin_only
    async def on_callback(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        await q.answer()
        data = q.data or ""

        if data == "noop":
            return
        if data == "home":
            context.user_data.pop("await", None)
            await q.edit_message_text("🏠 Admin home", reply_markup=self.main_kb())
            return
        if data == "status":
            await self._show_status(q)
            return
        if data.startswith("links:"):
            await self._show_links(q, int(data.split(":")[1]))
            return
        if data.startswith("view:"):
            await self._show_link(q, int(data.split(":")[1]))
            return
        if data.startswith("copy:"):
            row = await self.store.get(int(data.split(":")[1]))
            if row:
                await q.message.reply_text(f"`{row['url']}`", parse_mode="Markdown")
            return
        if data.startswith("del:"):
            ok = await self.store.delete(int(data.split(":")[1]))
            await q.edit_message_text(
                "Deleted." if ok else "Not found.",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("◀ Links", callback_data="links:0")]]
                ),
            )
            return
        if data.startswith("status:"):
            _, lid, st = data.split(":")
            await self.store.set_status(int(lid), st)
            await q.answer(f"Marked {st}")
            await self._show_link(q, int(lid))
            return
        if data == "export":
            await self._export(q)
            return
        if data == "search":
            context.user_data["await"] = "search"
            await q.edit_message_text(
                "Send search term (url / chat / sender):",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Cancel", callback_data="home")]]
                ),
            )
            return
        if data == "add_link":
            context.user_data["await"] = "add_link"
            await q.edit_message_text(
                "Paste a firebaseio.com URL:",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Cancel", callback_data="home")]]
                ),
            )
            return
        if data == "setup_menu":
            await self._setup_menu(q)
            return
        if data == "set_api":
            context.user_data["await"] = "api_id"
            await q.edit_message_text(
                "Send your *API_ID* (numbers only, from my.telegram.org):",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Cancel", callback_data="home")]]
                ),
            )
            return
        if data == "login_start":
            if not self.settings.has_api():
                await q.edit_message_text(
                    "Set API_ID + API_HASH first.",
                    reply_markup=self.setup_kb(),
                )
                return
            context.user_data["await"] = "phone"
            await q.edit_message_text(
                "Send phone in international format:\n`+9198xxxxxxxx`",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Cancel", callback_data="home")]]
                ),
            )
            return
        if data == "resend_otp":
            msg = await self.monitor.resend_code()
            if "OTP sent" in msg or "✅" in msg:
                context.user_data["await"] = "code"
            await q.edit_message_text(msg, parse_mode="Markdown", reply_markup=self._otp_kb())
            return
        if data == "purge_confirm":
            await q.edit_message_text(
                "⚠ Delete ALL stored links?",
                reply_markup=InlineKeyboardMarkup(
                    [
                        [
                            InlineKeyboardButton("Yes, purge", callback_data="purge_yes"),
                            InlineKeyboardButton("No", callback_data="home"),
                        ]
                    ]
                ),
            )
            return
        if data == "purge_yes":
            rows = await self.store.export_all()
            n = await self.store.bulk_delete([r["id"] for r in rows])
            await q.edit_message_text(f"Purged {n} links.", reply_markup=self.main_kb())
            return

    @_admin_only
    async def on_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        text = (update.message.text or "").strip()
        awaiting = context.user_data.get("await")

        if awaiting == "api_id":
            if not text.isdigit():
                await update.message.reply_text("API_ID must be digits. Try again.")
                return
            context.user_data["tmp_api_id"] = int(text)
            context.user_data["await"] = "api_hash"
            await update.message.reply_text(
                "Now send your *API_HASH* (long hex string):",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("Cancel", callback_data="home")]]
                ),
            )
            return

        if awaiting == "api_hash":
            context.user_data["await"] = None
            api_id = context.user_data.pop("tmp_api_id", None)
            if not api_id:
                await update.message.reply_text("Start over → Setup → Set API.")
                return
            self.monitor.set_api(api_id, text)
            await update.message.reply_text(
                f"✅ API saved.\n`api_id={api_id}`\n\nNext: Setup → Login.",
                parse_mode="Markdown",
                reply_markup=self.setup_kb(),
            )
            return

        if awaiting == "phone":
            context.user_data["await"] = None
            msg = await self.monitor.begin_login(text)
            if "OTP sent" in msg or "✅" in msg:
                context.user_data["await"] = "code"
                await update.message.reply_text(
                    msg, parse_mode="Markdown", reply_markup=self._otp_kb()
                )
            else:
                await update.message.reply_text(msg, reply_markup=self.setup_kb())
            return

        if awaiting == "code":
            msg = await self.monitor.submit_code(text)
            if "2FA" in msg or "cloud password" in msg.lower():
                context.user_data["await"] = "2fa"
                await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=self.main_kb())
            elif any(x in msg for x in ("expired", "Resend", "Wrong", "❌", "⏰")):
                context.user_data["await"] = "code"
                await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=self._otp_kb())
            else:
                context.user_data["await"] = None
                await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=self.main_kb())
            return

        if awaiting == "2fa":
            context.user_data["await"] = None
            msg = await self.monitor.submit_2fa(text)
            await update.message.reply_text(msg, parse_mode="Markdown", reply_markup=self.main_kb())
            return

        if awaiting == "search":
            context.user_data["await"] = None
            rows = await self.store.list_links(limit=20, search=text)
            if not rows:
                await update.message.reply_text("No matches.", reply_markup=self.main_kb())
                return
            lines = [f"🔍 `{text}`\n"]
            for r in rows:
                lines.append(
                    f"• `{r['url']}`\n  _{r.get('source_chat') or '—'} · {r['detected_at'][:19]}_\n"
                )
            await update.message.reply_text(
                "\n".join(lines)[:4000], parse_mode="Markdown", reply_markup=self.main_kb()
            )
            return

        if awaiting == "add_link":
            context.user_data["await"] = None
            if "firebaseio.com" not in text.lower():
                await update.message.reply_text("Not a firebaseio.com link.", reply_markup=self.main_kb())
                return
            row = await self.store.add_link(text, source_chat="manual", sender="admin")
            if row:
                await update.message.reply_text(
                    f"Added:\n`{row['url']}`", parse_mode="Markdown", reply_markup=self.main_kb()
                )
            else:
                await update.message.reply_text("Duplicate.", reply_markup=self.main_kb())
            return

        await update.message.reply_text("Use the panel:", reply_markup=self.main_kb())

    async def _setup_menu(self, q):
        api_ok = "✅" if self.settings.has_api() else "❌"
        sess_ok = "✅" if self.settings.has_session() else "❌"
        mon_ok = "✅" if (self.monitor.client and self.monitor._running) else "❌"
        text = (
            "⚙️ *Setup*\n\n"
            f"API_ID / HASH: {api_ok}\n"
            f"Saved session: {sess_ok}\n"
            f"Monitoring: {mon_ok}\n\n"
            "1. Set API credentials\n"
            "2. Login with phone + OTP"
        )
        await q.edit_message_text(text, parse_mode="Markdown", reply_markup=self.setup_kb())

    async def _show_status(self, q):
        total = await self.store.count()
        authorized = bool(self.monitor.client and self.monitor._running)
        text = (
            f"📡 *Status*\n\n"
            f"API set: {'yes' if self.settings.has_api() else 'no'}\n"
            f"Session: {'yes' if self.settings.has_session() else 'no'}\n"
            f"Monitoring: {'✅ active' if authorized else '❌ off'}\n"
            f"Links stored: *{total}*\n"
            f"Admin: `{self.admin_id}`"
        )
        await q.edit_message_text(text, parse_mode="Markdown", reply_markup=self.main_kb())

    async def _show_links(self, q, page: int, page_size: int = 8):
        total = await self.store.count()
        rows = await self.store.list_links(limit=page_size, offset=page * page_size)
        if not rows:
            await q.edit_message_text("No links yet.", reply_markup=self.main_kb())
            return
        lines = [f"🔗 *Links* ({total})\n"]
        buttons = []
        for r in rows:
            short = r["url"][:48] + ("…" if len(r["url"]) > 48 else "")
            lines.append(
                f"`#{r['id']}` {short}\n"
                f"  _{r.get('source_chat') or '—'} · {r['detected_at'][:16]}_\n"
            )
            buttons.append(
                [InlineKeyboardButton(f"#{r['id']} open", callback_data=f"view:{r['id']}")]
            )
        kb = InlineKeyboardMarkup(
            buttons + self.links_kb(page, total, page_size).inline_keyboard
        )
        await q.edit_message_text("\n".join(lines)[:4000], parse_mode="Markdown", reply_markup=kb)

    async def _show_link(self, q, link_id: int):
        r = await self.store.get(link_id)
        if not r:
            await q.edit_message_text("Not found.", reply_markup=self.main_kb())
            return
        text = (
            f"🔗 *Link #{r['id']}*\n\n"
            f"`{r['url']}`\n\n"
            f"Chat: `{r.get('source_chat') or '—'}`\n"
            f"Sender: `{r.get('sender') or '—'}`\n"
            f"Time: `{r['detected_at']}`\n"
            f"Status: `{r['status']}`"
        )
        await q.edit_message_text(
            text, parse_mode="Markdown", reply_markup=self.link_detail_kb(link_id)
        )

    async def _export(self, q):
        rows = await self.store.export_all()
        if not rows:
            await q.answer("Nothing to export", show_alert=True)
            return
        buf = io.StringIO()
        fields = [
            "id", "url", "source_chat", "source_chat_id",
            "sender", "sender_id", "message_id", "detected_at", "status",
        ]
        w = csv.DictWriter(buf, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in fields})
        buf.seek(0)
        await q.message.reply_document(
            document=InputFile(
                io.BytesIO(buf.getvalue().encode()), filename="firebase_links.csv"
            ),
            caption=f"Export · {len(rows)} links",
        )
        await q.answer("CSV sent")

    async def notify_new_link(self, row: dict) -> None:
        if not self.app:
            return
        text = (
            f"🚨 *New Firebase link*\n\n"
            f"`{row['url']}`\n\n"
            f"Chat: `{row.get('source_chat') or '—'}`\n"
            f"Sender: `{row.get('sender') or '—'}`\n"
            f"Time: `{row['detected_at']}`"
        )
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Open", callback_data=f"view:{row['id']}"),
                    InlineKeyboardButton("Copy", callback_data=f"copy:{row['id']}"),
                ]
            ]
        )
        try:
            await self.app.bot.send_message(
                self.admin_id, text, parse_mode="Markdown", reply_markup=kb
            )
        except Exception:
            logger.exception("notify failed")
