"""
config.py — only BOT_TOKEN + ADMIN_ID required from env.
API_ID / API_HASH / session are entered and stored via the bot.
"""
from __future__ import annotations

import json
import os
import logging
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

DB_PATH = DATA_DIR / "firebase_links.db"
CREDS_PATH = DATA_DIR / "creds.json"       # api_id, api_hash, session string
SESSION_FILE = DATA_DIR / "user.session"


@dataclass
class Settings:
    bot_token: str
    admin_id: int
    log_level: str = "INFO"
    db_path: Path = DB_PATH
    # filled from creds file or bot login
    api_id: int | None = None
    api_hash: str | None = None
    telethon_session: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        bot_token = os.getenv("BOT_TOKEN", "").strip()
        admin_id = os.getenv("ADMIN_ID", "").strip()
        missing = []
        if not bot_token:
            missing.append("BOT_TOKEN")
        if not admin_id:
            missing.append("ADMIN_ID")
        if missing:
            raise RuntimeError(
                f"Missing required env vars: {', '.join(missing)}. "
                "Only BOT_TOKEN and ADMIN_ID are needed — API_ID/HASH go in the bot."
            )
        s = cls(
            bot_token=bot_token,
            admin_id=int(admin_id),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        )
        s.load_creds()
        return s

    def load_creds(self) -> None:
        if not CREDS_PATH.exists():
            return
        try:
            data = json.loads(CREDS_PATH.read_text(encoding="utf-8"))
            if data.get("api_id"):
                self.api_id = int(data["api_id"])
            if data.get("api_hash"):
                self.api_hash = str(data["api_hash"])
            if data.get("session"):
                self.telethon_session = str(data["session"])
        except Exception as e:
            logging.getLogger("config").warning("Could not load creds: %s", e)

    def save_creds(
        self,
        *,
        api_id: int | None = None,
        api_hash: str | None = None,
        session: str | None = None,
    ) -> None:
        data = {}
        if CREDS_PATH.exists():
            try:
                data = json.loads(CREDS_PATH.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        if api_id is not None:
            data["api_id"] = int(api_id)
            self.api_id = int(api_id)
        if api_hash is not None:
            data["api_hash"] = api_hash
            self.api_hash = api_hash
        if session is not None:
            data["session"] = session
            self.telethon_session = session
        CREDS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
        try:
            os.chmod(CREDS_PATH, 0o600)
        except Exception:
            pass

    def has_api(self) -> bool:
        return bool(self.api_id and self.api_hash)

    def has_session(self) -> bool:
        return bool(self.telethon_session)


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    logging.getLogger("telethon").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
