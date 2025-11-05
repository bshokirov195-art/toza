# -*- coding: utf-8 -*-
import aiosqlite
from datetime import datetime

DB_PATH = "qorovul_admin.db"

CREATE_SQL = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS chats(
  chat_id     INTEGER PRIMARY KEY,
  title       TEXT,
  username    TEXT,      -- public @username bo‘lsa
  is_admin    INTEGER,   -- 1 = bot admin
  joined_at   TEXT
);
"""

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(CREATE_SQL)
        await db.commit()

async def upsert_chat(chat_id: int, title: str, username: str|None, is_admin: bool):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
        INSERT INTO chats(chat_id, title, username, is_admin, joined_at)
        VALUES(?,?,?,?,?)
        ON CONFLICT(chat_id) DO UPDATE SET
          title=excluded.title,
          username=excluded.username,
          is_admin=excluded.is_admin
        """, (chat_id, title or "", username, 1 if is_admin else 0, datetime.utcnow().isoformat()))
        await db.commit()

async def get_admin_chats():
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT chat_id, title, COALESCE(username,'') FROM chats WHERE is_admin=1")
        return await cur.fetchall()

async def count_admin_chats():
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT COUNT(*) FROM chats WHERE is_admin=1")
        (n,) = await cur.fetchone()
        return n
