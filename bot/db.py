"""SQLite: схема, потокобезопасная обёртка, бэкап и восстановление."""
from __future__ import annotations

import asyncio
import os
import sqlite3
import tempfile
import threading
from typing import Any, Callable

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY,
    username TEXT,
    first_name TEXT,
    credits INTEGER NOT NULL DEFAULT 0,
    banned INTEGER NOT NULL DEFAULT 0,
    premium INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS awards(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT 'vote',
    status TEXT NOT NULL DEFAULT 'draft',
    join_open INTEGER NOT NULL DEFAULT 0,
    hide_results INTEGER NOT NULL DEFAULT 0,
    official INTEGER NOT NULL DEFAULT 0,
    public INTEGER NOT NULL DEFAULT 0,
    require_chat TEXT,
    ends_at INTEGER,
    created_at INTEGER NOT NULL,
    activated_at INTEGER,
    finished_at INTEGER,
    paid_stars INTEGER NOT NULL DEFAULT 0,
    end_notified INTEGER NOT NULL DEFAULT 0,
    vote_price INTEGER NOT NULL DEFAULT 0,
    anti_bot INTEGER NOT NULL DEFAULT 1,
    code TEXT,
    anti_bot_auto INTEGER NOT NULL DEFAULT 0,
    suspect_notified INTEGER NOT NULL DEFAULT 0,
    show_owner INTEGER NOT NULL DEFAULT 0,
    tz INTEGER NOT NULL DEFAULT 0,
    multi_vote INTEGER NOT NULL DEFAULT 1,
    pin_posts INTEGER NOT NULL DEFAULT 0,
    result_image INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_awards_owner ON awards(owner_id);
CREATE INDEX IF NOT EXISTS idx_awards_status ON awards(status);
CREATE TABLE IF NOT EXISTS nominees(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    award_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    photo TEXT,
    user_id INTEGER,
    added_by INTEGER,
    is_winner INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_nominees_award ON nominees(award_id);
CREATE TABLE IF NOT EXISTS votes(
    award_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    nominee_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    risk INTEGER NOT NULL DEFAULT 0,
    flagged INTEGER NOT NULL DEFAULT 0,
    suspect INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(award_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_votes_nominee ON votes(nominee_id);
CREATE TABLE IF NOT EXISTS posts(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    award_id INTEGER NOT NULL,
    chat_id INTEGER,
    message_id INTEGER,
    inline_id TEXT,
    pinned INTEGER NOT NULL DEFAULT 0,
    UNIQUE(award_id, chat_id, message_id),
    UNIQUE(award_id, inline_id)
);
CREATE INDEX IF NOT EXISTS idx_posts_award ON posts(award_id);
CREATE TABLE IF NOT EXISTS award_reqs(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    award_id INTEGER NOT NULL,
    chat_id INTEGER NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    username TEXT,
    UNIQUE(award_id, chat_id)
);
CREATE INDEX IF NOT EXISTS idx_reqs_award ON award_reqs(award_id);
CREATE TABLE IF NOT EXISTS payments(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    award_id INTEGER NOT NULL,
    stars INTEGER NOT NULL,
    charge_id TEXT NOT NULL UNIQUE,
    created_at INTEGER NOT NULL,
    refunded INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS paid_votes(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    award_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    nominee_id INTEGER NOT NULL,
    qty INTEGER NOT NULL,
    stars INTEGER NOT NULL,
    charge_id TEXT NOT NULL UNIQUE,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_paid_nominee ON paid_votes(nominee_id);
CREATE TABLE IF NOT EXISTS widgets(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    award_id INTEGER NOT NULL,
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    UNIQUE(chat_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_widgets_award ON widgets(award_id);
CREATE TABLE IF NOT EXISTS chats(
    chat_id INTEGER PRIMARY KEY,
    title TEXT,
    type TEXT,
    username TEXT,
    added_by INTEGER,
    active INTEGER NOT NULL DEFAULT 1,
    updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ledger(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    delta INTEGER NOT NULL,
    kind TEXT NOT NULL,
    ref TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    UNIQUE(kind, ref)
);
CREATE INDEX IF NOT EXISTS idx_ledger_user ON ledger(user_id);
CREATE TABLE IF NOT EXISTS gifts_log(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    gift_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    stars INTEGER NOT NULL,
    status TEXT NOT NULL,
    error TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_gifts_user ON gifts_log(user_id);
CREATE TABLE IF NOT EXISTS meta(
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

REQUIRED_TABLES = {"users", "awards", "nominees", "votes", "posts", "payments", "meta"}


class Database:
    def __init__(self, path: str):
        self.path = path
        folder = os.path.dirname(os.path.abspath(path))
        os.makedirs(folder, exist_ok=True)
        self.lock = threading.RLock()
        self.conn = self._connect(path)
        self.init_schema()

    @staticmethod
    def _connect(path: str) -> sqlite3.Connection:
        conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    MIGRATIONS = [
        ("users", "premium", "INTEGER NOT NULL DEFAULT 0"),
        ("awards", "vote_price", "INTEGER NOT NULL DEFAULT 0"),
        ("awards", "anti_bot", "INTEGER NOT NULL DEFAULT 1"),
        ("awards", "code", "TEXT"),
        ("votes", "risk", "INTEGER NOT NULL DEFAULT 0"),
        ("votes", "flagged", "INTEGER NOT NULL DEFAULT 0"),
        ("votes", "suspect", "INTEGER NOT NULL DEFAULT 0"),
        ("awards", "anti_bot_auto", "INTEGER NOT NULL DEFAULT 0"),
        ("awards", "suspect_notified", "INTEGER NOT NULL DEFAULT 0"),
        ("awards", "show_owner", "INTEGER NOT NULL DEFAULT 1"),
        ("awards", "tz", "INTEGER NOT NULL DEFAULT 0"),
        ("awards", "multi_vote", "INTEGER NOT NULL DEFAULT 1"),
        ("awards", "pin_posts", "INTEGER NOT NULL DEFAULT 0"),
        ("awards", "result_image", "INTEGER NOT NULL DEFAULT 1"),
        ("posts", "pinned", "INTEGER NOT NULL DEFAULT 0"),
    ]

    def init_schema(self) -> None:
        """Создаёт таблицы и дописывает недостающие колонки в базах старых версий."""
        with self.lock:
            self.conn.executescript(SCHEMA)
            for table, col, decl in self.MIGRATIONS:
                cols = {r[1] for r in self.conn.execute(f"PRAGMA table_info({table})")}
                if col not in cols:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
            # коды для старых премий
            from .repo import new_code

            rows = self.conn.execute("SELECT id FROM awards WHERE code IS NULL").fetchall()
            for r in rows:
                self.conn.execute("UPDATE awards SET code=? WHERE id=?", (new_code(self.conn), r[0]))
            self.conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_awards_code ON awards(code)")
            self.conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', '3')"
            )

    # ---- выполнение запросов ----
    def run_sync(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        with self.lock:
            c = self.conn
            c.execute("BEGIN IMMEDIATE")
            try:
                result = fn(c)
                c.execute("COMMIT")
                return result
            except BaseException:
                try:
                    c.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise

    async def run(self, fn: Callable[[sqlite3.Connection], Any]) -> Any:
        return await asyncio.to_thread(self.run_sync, fn)

    # ---- бэкап ----
    def backup_bytes(self) -> bytes:
        """Согласованная копия всей базы одним файлом."""
        fd, tmp = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            with self.lock:
                dst = sqlite3.connect(tmp)
                try:
                    self.conn.backup(dst)
                    dst.execute("PRAGMA journal_mode=DELETE")
                finally:
                    dst.close()
            with open(tmp, "rb") as f:
                return f.read()
        finally:
            for p in (tmp, tmp + "-wal", tmp + "-shm"):
                if os.path.exists(p):
                    os.remove(p)

    @staticmethod
    def validate_backup(path: str) -> tuple[bool, str]:
        try:
            src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        except sqlite3.Error as e:
            return False, f"Не удалось открыть файл: {e}"
        try:
            try:
                check = src.execute("PRAGMA integrity_check").fetchone()[0]
            except sqlite3.DatabaseError as e:
                return False, f"Это не база SQLite: {e}"
            if check != "ok":
                return False, f"База повреждена: {check}"
            names = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            missing = REQUIRED_TABLES - names
            if missing:
                return False, "В файле нет таблиц: " + ", ".join(sorted(missing))
            users = src.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            awards = src.execute("SELECT COUNT(*) FROM awards").fetchone()[0]
            return True, f"Пользователей: {users}, премий: {awards}"
        finally:
            src.close()

    def restore_from(self, path: str) -> str:
        """Полностью заменяет содержимое живой базы файлом из бэкапа."""
        ok, info = self.validate_backup(path)
        if not ok:
            raise ValueError(info)
        with self.lock:
            safety = self.path + ".before_restore"
            safe = sqlite3.connect(safety)
            try:
                self.conn.backup(safe)
            finally:
                safe.close()
            src = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                src.backup(self.conn)
            finally:
                src.close()
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.init_schema()
        return info
