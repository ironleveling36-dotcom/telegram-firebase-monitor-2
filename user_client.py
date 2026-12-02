"""
user_client.py — Telethon userbot that watches chats for firebaseio.com links
API_ID / API_HASH / phone / OTP / 2FA all come from the bot panel.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Callable, Awaitable, Any

from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.errors import (
    SessionPasswordNeededError,
    PhoneCodeInvalidError,
    PhoneNumberInvalidError,
    FloodWaitError,
)
from telethon.errors.rpcerrorlist import PhoneCodeExpiredError, PhoneCodeEmptyError

from config import Settings, SESSION_FILE

logger = logging.getLogger("user_client")

FIREBASE_RE = re.compile(
    r"https?://[a-zA-Z0-9][a-zA-Z0-9\-]*\.firebaseio\.com(?:/[^\s]*)?",
    re.IGNORECASE,
)


class UserMonitor:
    def __init__(
        self,
        settings: Settings,
        on_new_link: Callable[[dict], Awaitable[Any]],
    ):
        self.settings = settings
        self.on_new_link = on_new_link
        self.client: TelegramClient | None = None
        self._running = False
        self._login_state: dict[str, Any] = {}

    def _build_client(self, session: str | StringSession | None = None) -> TelegramClient:
        if not self.settings.api_id or not self.settings.api_hash:
            raise RuntimeError("API_ID / API_HASH not set. Enter them in the bot first.")
        if session is None:
            if self.settings.telethon_session:
                session = StringSession(self.settings.telethon_session)
            else:
                session = StringSession()
        return TelegramClient(
            session,
            self.settings.api_id,
            self.settings.api_hash,
            device_model="PotatoFirebaseMonitor",
            system_version="Railway",
            app_version="2.0",
        )

    async def start_with_existing_session(self) -> bool:
        """Try start with saved session. Returns True if authorized."""
        if not self.settings.has_api() or not self.settings.has_session():
            return False
        try:
            self.client = self._build_client()
            await self.client.connect()
            if await self.client.is_user_authorized():
                me = await self.client.get_me()
                logger.info("Authorized as %s (id=%s)", me.username or me.first_name, me.id)
                self._register_handlers()
                self._running = True
                return True
            await self.client.disconnect()
        except Exception:
            logger.exception("session restore failed")
            if self.client:
                try:
                    await self.client.disconnect()
                except Exception:
                    pass
        self.client = None
        return False

    # ---------- Setup API credentials from bot ----------

    def set_api(self, api_id: int, api_hash: str) -> None:
        self.settings.save_creds(api_id=api_id, api_hash=api_hash.strip())
        logger.info("API credentials saved")

    # ---------- Interactive login ----------

    async def begin_login(self, phone: str, *, force_sms: bool = False) -> str:
        if not self.settings.has_api():
            return "❌ Set API_ID and API_HASH in the bot first (Setup → API)."

        phone = phone.strip().replace(" ", "")
        if not phone.startswith("+"):
            phone = "+" + phone

        if self.client:
            try:
                await self.client.disconnect()
            except Exception:
                pass
            self.client = None

        self.client = self._build_client(StringSession())
        await self.client.connect()
        try:
            result = await self.client.send_code_request(phone, force_sms=force_sms)
            self._login_state = {
                "phone": phone,
                "phone_code_hash": result.phone_code_hash,
                "stage": "code",
                "sent_at": asyncio.get_event_loop().time(),
            }
            via = "SMS" if force_sms else "Telegram / SMS"
            return (
                f"✅ OTP sent via {via}.\n\n"
                "⚡ Send the **newest** code RIGHT NOW (expires fast).\n"
                "If it fails → tap Resend OTP."
            )
        except PhoneNumberInvalidError:
            await self._cleanup_client()
            return "❌ Invalid phone. Use +countrycode… e.g. +9198xxxxxxxx"
        except FloodWaitError as e:
            await self._cleanup_client()
            return f"⏳ Flood wait — try again in {e.seconds}s."
        except Exception as e:
            await self._cleanup_client()
            logger.exception("send_code failed")
            return f"❌ Error sending code: {e}"

    async def resend_code(self) -> str:
        phone = self._login_state.get("phone")
        if not phone:
            return "No phone in progress. Start login again."
        return await self.begin_login(phone, force_sms=True)

    async def submit_code(self, code: str) -> str:
        if not self.client or self._login_state.get("stage") != "code":
            return "No active login. Start over → Login → phone."
        phone_code_hash = self._login_state.get("phone_code_hash")
        if not phone_code_hash:
            return "Code hash missing. Tap Resend OTP."

        code = code.strip().replace(" ", "").replace("-", "")
        if not code.isdigit():
            return "OTP must be digits only."

        try:
            await self.client.sign_in(
                phone=self._login_state["phone"],
                code=code,
                phone_code_hash=phone_code_hash,
            )
        except SessionPasswordNeededError:
            self._login_state["stage"] = "2fa"
            return "🔐 2FA on. Send your Telegram cloud password."
        except (PhoneCodeExpiredError, PhoneCodeEmptyError) as e:
            logger.warning("OTP expired: %s", e)
            self._login_state["phone_code_hash"] = None
            resent = await self.resend_code()
            return (
                "⏰ Code expired.\n"
                "New SMS code requested — enter the **new** one only.\n\n" + resent
            )
        except PhoneCodeInvalidError:
            return "❌ Wrong OTP. Use latest code or Resend."
        except FloodWaitError as e:
            return f"⏳ Wait {e.seconds}s then Resend OTP."
        except Exception as e:
            logger.exception("sign_in failed")
            err = str(e).lower()
            if "expired" in err or "phone_code_expired" in err:
                self._login_state["phone_code_hash"] = None
                resent = await self.resend_code()
                return "⏰ Expired. New code sent:\n\n" + resent
            return f"❌ Sign-in error: {e}"

        return await self._finalize_login()

    async def submit_2fa(self, password: str) -> str:
        if not self.client or self._login_state.get("stage") != "2fa":
            return "No active 2FA stage. Start over."
        try:
            await self.client.sign_in(password=password.strip())
        except Exception as e:
            logger.exception("2FA failed")
            return f"❌ 2FA failed: {e}"
        return await self._finalize_login()

    async def _cleanup_client(self) -> None:
        if self.client:
            try:
                await self.client.disconnect()
            except Exception:
                pass
            self.client = None
        self._login_state = {}

    async def _finalize_login(self) -> str:
        me = await self.client.get_me()
        string = self.client.session.save()
        self.settings.save_creds(session=string)
        logger.info("Login OK as %s — session saved to disk", me.id)
        self._login_state = {"stage": "done", "session_string": string}
        self._register_handlers()
        self._running = True
        return (
            f"✅ Logged in as {me.first_name} (@{me.username or '—'}) id=`{me.id}`\n\n"
            "Session saved on server. Monitoring is active.\n"
            "No need to set TELETHON_SESSION env — it lives in the bot data."
        )

    def get_session_string(self) -> str | None:
        return self._login_state.get("session_string") or self.settings.telethon_session

    # ---------- Handlers ----------

    def _register_handlers(self) -> None:
        assert self.client is not None

        @self.client.on(events.NewMessage(incoming=True))
        async def on_message(event: events.NewMessage.Event):
            if not self._running:
                return
            try:
                text = event.message.message or ""
                if not text:
                    return
                matches = FIREBASE_RE.findall(text)
                if not matches:
                    return

                chat = await event.get_chat()
                sender = await event.get_sender()
                chat_title = (
                    getattr(chat, "title", None)
                    or getattr(chat, "username", None)
                    or str(event.chat_id)
                )
                sender_name = None
                if sender:
                    sender_name = (
                        getattr(sender, "username", None)
                        or getattr(sender, "first_name", None)
                        or str(event.sender_id)
                    )

                for url in matches:
                    url = url.rstrip(".,);]>\"'")
                    payload = {
                        "url": url,
                        "source_chat": chat_title,
                        "source_chat_id": event.chat_id,
                        "sender": sender_name,
                        "sender_id": event.sender_id,
                        "message_id": event.message.id,
                    }
                    await self.on_new_link(payload)
            except Exception:
                logger.exception("handler error")

        logger.info("Handlers registered — watching all dialogs")

    async def run_until_disconnected(self) -> None:
        if not self.client:
            raise RuntimeError("Client not started")
        logger.info("User client running")
        await self.client.run_until_disconnected()

    async def disconnect(self) -> None:
        self._running = False
        if self.client:
            await self.client.disconnect()
            self.client = None
