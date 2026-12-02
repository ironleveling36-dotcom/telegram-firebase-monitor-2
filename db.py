"""
db.py — encrypted-capable SQLite store for Firebase links
"""
from __future__ import annotations

import aiosqlite
import hashlib
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger("db")


class LinkStore:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self._conn = await aiosqlite.connect(self.db_path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS links (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                url           TEXT NOT NULL,
                url_hash      TEXT NOT NULL UNIQUE,
                source_chat   TEXT,
                source_chat_id INTEGER,
                sender        TEXT,
                sender_id     INTEGER,
                message_id    INTEGER,
                detected_at   TEXT NOT NULL,
                status        TEXT DEFAULT 'new',
                note          TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_links_hash ON links(url_hash);
            CREATE INDEX IF NOT EXISTS idx_links_detected ON links(detected_at DESC);
            CREATE INDEX IF NOT EXISTS idx_links_status ON links(status);
            """
        )
        await self._conn.commit()
        logger.info("DB ready at %s", self.db_path)

    async def close(self) -> None:
        if self._conn:
            await self._conn.close()
            self._conn = None

    @staticmethod
    def _hash(url: str) -> str:
        return hashlib.sha256(url.strip().lower().encode()).hexdigest()

    async def add_link(
        self,
        url: str,
        *,
        source_chat: str | None = None,
        source_chat_id: int | None = None,
        sender: str | None = None,
        sender_id: int | None = None,
        message_id: int | None = None,
        status: str = "new",
    ) -> dict[str, Any] | None:
        """Insert if unique. Returns the row dict or None if duplicate."""
        url = url.strip()
        h = self._hash(url)
        now = datetime.now(timezone.utc).isoformat()
        try:
            cur = await self._conn.execute(
                """
                INSERT INTO links
                    (url, url_hash, source_chat, source_chat_id, sender, sender_id, message_id, detected_at, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (url, h, source_chat, source_chat_id, sender, sender_id, message_id, now, status),
            )
            await self._conn.commit()
            row_id = cur.lastrowid
            return {
                "id": row_id,
                "url": url,
                "source_chat": source_chat,
                "source_chat_id": source_chat_id,
                "sender": sender,
                "sender_id": sender_id,
                "message_id": message_id,
                "detected_at": now,
                "status": status,
            }
        except aiosqlite.IntegrityError:
            # duplicate
            return None

    async def list_links(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        status: str | None = None,
        search: str | None = None,
    ) -> list[dict]:
        clauses = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if search:
            clauses.append("(url LIKE ? OR source_chat LIKE ? OR sender LIKE ?)")
            q = f"%{search}%"
            params.extend([q, q, q])
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.extend([limit, offset])
        cur = await self._conn.execute(
            f"""
            SELECT * FROM links
            {where}
            ORDER BY detected_at DESC
            LIMIT ? OFFSET ?
            """,
            params,
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def count(self, status: str | None = None, search: str | None = None) -> int:
        clauses = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if search:
            clauses.append("(url LIKE ? OR source_chat LIKE ? OR sender LIKE ?)")
            q = f"%{search}%"
            params.extend([q, q, q])
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        cur = await self._conn.execute(f"SELECT COUNT(*) FROM links {where}", params)
        row = await cur.fetchone()
        return int(row[0]) if row else 0

    async def get(self, link_id: int) -> dict | None:
        cur = await self._conn.execute("SELECT * FROM links WHERE id = ?", (link_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def delete(self, link_id: int) -> bool:
        cur = await self._conn.execute("DELETE FROM links WHERE id = ?", (link_id,))
        await self._conn.commit()
        return cur.rowcount > 0

    async def set_status(self, link_id: int, status: str) -> bool:
        cur = await self._conn.execute(
            "UPDATE links SET status = ? WHERE id = ?", (status, link_id)
        )
        await self._conn.commit()
        return cur.rowcount > 0

    async def export_all(self) -> list[dict]:
        cur = await self._conn.execute(
            "SELECT * FROM links ORDER BY detected_at DESC"
        )
        rows = await cur.fetchall()
        return [dict(r) for r in rows]

    async def bulk_delete(self, ids: list[int]) -> int:
        if not ids:
            return 0
        placeholders = ",".join("?" * len(ids))
        cur = await self._conn.execute(
            f"DELETE FROM links WHERE id IN ({placeholders})", ids
        )
        await self._conn.commit()
        return cur.rowcount
