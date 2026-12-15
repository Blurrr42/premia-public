"""Низкоуровневые запросы. Все функции принимают sqlite-соединение первым аргументом."""
from __future__ import annotations

import random
import sqlite3
import time
from typing import Any

CODE_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
FARM_WINDOW = 900  # секунд (15 минут)
FARM_BURST = 12  # серия рискованных голосов за окно, которая считается подозрительной (меняется ANTIBOT_BURST)


def now() -> int:
    return int(time.time())


def q(c: sqlite3.Connection, sql: str, args: tuple = ()) -> list[dict]:
    return [dict(r) for r in c.execute(sql, args).fetchall()]


def q1(c: sqlite3.Connection, sql: str, args: tuple = ()) -> dict | None:
    r = c.execute(sql, args).fetchone()
    return dict(r) if r else None


def new_code(c) -> str:
    """Короткий код премии из 6 случайных букв и цифр, например k3x9qa."""
    while True:
        code = "".join(random.choice(CODE_ALPHABET) for _ in range(6))
        if not c.execute("SELECT 1 FROM awards WHERE code=?", (code,)).fetchone():
            return code


# ---------- пользователи ----------
def upsert_user(c, uid: int, username: str | None, first_name: str | None, premium: bool | None = None) -> dict:
    c.execute(
        """INSERT INTO users(id, username, first_name, premium, created_at) VALUES(?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET username=excluded.username, first_name=excluded.first_name,
           premium=CASE WHEN ? IS NULL THEN premium ELSE ? END""",
        (uid, username, first_name, 1 if premium else 0, now(),
         None if premium is None else 1, 1 if premium else 0),
    )
    return get_user(c, uid)


def get_user(c, uid: int) -> dict | None:
    return q1(c, "SELECT * FROM users WHERE id=?", (uid,))


def add_credits(c, uid: int, n: int) -> None:
    c.execute(
        """INSERT INTO users(id, first_name, credits, created_at) VALUES(?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET credits=credits+excluded.credits""",
        (uid, "", n, now()),
    )


def use_credit(c, uid: int) -> bool:
    cur = c.execute("UPDATE users SET credits=credits-1 WHERE id=? AND credits>0", (uid,))
    return cur.rowcount == 1


def set_banned(c, uid: int, banned: bool) -> None:
    c.execute("UPDATE users SET banned=? WHERE id=?", (1 if banned else 0, uid))


def all_user_ids(c) -> list[int]:
    return [r["id"] for r in q(c, "SELECT id FROM users WHERE banned=0")]


# ---------- премии ----------
AWARD_FIELDS = {
    "title", "description", "mode", "status", "join_open", "hide_results", "official",
    "public", "require_chat", "ends_at", "activated_at", "finished_at", "paid_stars",
    "end_notified", "vote_price", "anti_bot", "code", "anti_bot_auto", "suspect_notified", "show_owner", "tz", "multi_vote", "pin_posts", "result_image",
}


def create_award(c, owner_id: int, **f: Any) -> int:
    f.setdefault("title", "")
    f.setdefault("code", new_code(c))
    cols = ["owner_id", "created_at"] + list(f)
    vals = [owner_id, now()] + list(f.values())
    assert set(f) <= AWARD_FIELDS, set(f) - AWARD_FIELDS
    c.execute(
        f"INSERT INTO awards({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})", vals
    )
    return c.execute("SELECT last_insert_rowid()").fetchone()[0]


def get_award(c, aid: int) -> dict | None:
    return q1(c, "SELECT * FROM awards WHERE id=?", (aid,))


def update_award(c, aid: int, **f: Any) -> None:
    if not f:
        return
    bad = set(f) - AWARD_FIELDS
    if bad:
        raise ValueError(f"unknown award fields: {bad}")
    sets = ", ".join(f"{k}=?" for k in f)
    c.execute(f"UPDATE awards SET {sets} WHERE id=?", (*f.values(), aid))


_LIST_SELECT = """SELECT a.*,
    (SELECT COUNT(*) FROM votes v WHERE v.award_id=a.id AND v.flagged=0)
      + (SELECT COALESCE(SUM(p.qty),0) FROM paid_votes p WHERE p.award_id=a.id) AS total_votes,
    (SELECT COUNT(*) FROM nominees n WHERE n.award_id=a.id) AS nominee_count
    FROM awards a"""


def _status_cond(prefix: str, finished: bool | None) -> str:
    if finished is None:
        return f"{prefix}status != 'cancelled'"
    return f"{prefix}status = 'finished'" if finished else f"{prefix}status NOT IN ('cancelled', 'finished')"


def awards_by_owner(c, owner_id: int, limit: int, offset: int, finished: bool | None = None) -> list[dict]:
    cond = _status_cond("a.", finished)
    return q(
        c,
        _LIST_SELECT + f" WHERE a.owner_id=? AND {cond} ORDER BY a.id DESC LIMIT ? OFFSET ?",
        (owner_id, limit, offset),
    )


def count_awards_by_owner(c, owner_id: int, finished: bool | None = None) -> int:
    cond = _status_cond("", finished)
    return c.execute(f"SELECT COUNT(*) FROM awards WHERE owner_id=? AND {cond}", (owner_id,)).fetchone()[0]


def count_open_by_owner(c, owner_id: int) -> int:
    return c.execute(
        "SELECT COUNT(*) FROM awards WHERE owner_id=? AND status IN ('draft','active')", (owner_id,)
    ).fetchone()[0]


def catalog(c, limit: int, offset: int) -> list[dict]:
    return q(
        c,
        _LIST_SELECT + " WHERE a.public=1 AND a.status='active' ORDER BY a.official DESC, a.id DESC LIMIT ? OFFSET ?",
        (limit, offset),
    )


def count_catalog(c) -> int:
    return c.execute("SELECT COUNT(*) FROM awards WHERE public=1 AND status='active'").fetchone()[0]


def search_active(c, text: str, limit: int = 20) -> list[dict]:
    like = "%" + text.replace("%", "").replace("_", "") + "%"
    return q(
        c,
        _LIST_SELECT + " WHERE a.public=1 AND a.status='active' AND a.title LIKE ? ORDER BY a.id DESC LIMIT ?",
        (like, limit),
    )


def active_by_owner(c, owner_id: int, limit: int = 20) -> list[dict]:
    return q(
        c,
        _LIST_SELECT + " WHERE a.owner_id=? AND a.status IN ('active','finished') ORDER BY a.id DESC LIMIT ?",
        (owner_id, limit),
    )


def awards_joined(c, uid: int, limit: int = 100) -> list[dict]:
    """Премии, где пользователь голосовал или участвует (кроме его собственных)."""
    return q(
        c,
        _LIST_SELECT + """ WHERE a.status IN ('active','finished') AND a.owner_id!=?
           AND (a.id IN (SELECT award_id FROM votes WHERE user_id=?)
                OR a.id IN (SELECT award_id FROM nominees WHERE user_id=?))
           ORDER BY a.id DESC LIMIT ?""",
        (uid, uid, uid, limit),
    )


def hall(c, limit: int = 50, offset: int = 0) -> list[dict]:
    return q(
        c,
        _LIST_SELECT + " WHERE a.public=1 AND a.status='finished' ORDER BY a.finished_at DESC LIMIT ? OFFSET ?",
        (limit, offset),
    )


def winner_names(c, aid: int) -> list[str]:
    return [r["name"] for r in q(c, "SELECT name FROM nominees WHERE award_id=? AND is_winner=1 ORDER BY id", (aid,))]


def get_meta(c, key: str, default: str | None = None) -> str | None:
    r = q1(c, "SELECT value FROM meta WHERE key=?", (key,))
    return r["value"] if r else default


def set_meta(c, key: str, value: str) -> None:
    c.execute("INSERT INTO meta(key, value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def due_awards(c, ts: int) -> list[dict]:
    return q(c, "SELECT * FROM awards WHERE status='active' AND ends_at IS NOT NULL AND ends_at<=?", (ts,))


def cleanup_drafts(c, older_than: int) -> int:
    ids = [r["id"] for r in q(c, "SELECT id FROM awards WHERE status='draft' AND created_at<?", (older_than,))]
    for aid in ids:
        c.execute("DELETE FROM nominees WHERE award_id=?", (aid,))
        c.execute("DELETE FROM awards WHERE id=?", (aid,))
    return len(ids)


# ---------- участники ----------
def add_nominee(c, aid: int, name: str, description: str = "", photo: str | None = None,
                user_id: int | None = None, added_by: int | None = None) -> int:
    c.execute(
        """INSERT INTO nominees(award_id, name, description, photo, user_id, added_by, created_at)
           VALUES(?,?,?,?,?,?,?)""",
        (aid, name, description, photo, user_id, added_by, now()),
    )
    return c.execute("SELECT last_insert_rowid()").fetchone()[0]


def nominees(c, aid: int) -> list[dict]:
    return q(
        c,
        """SELECT n.*, (SELECT COUNT(*) FROM votes v WHERE v.nominee_id=n.id AND v.flagged=0)
             + (SELECT COALESCE(SUM(p.qty),0) FROM paid_votes p WHERE p.nominee_id=n.id) AS votes
           FROM nominees n WHERE n.award_id=? ORDER BY n.id""",
        (aid,),
    )


def get_nominee(c, nid: int) -> dict | None:
    return q1(c, "SELECT * FROM nominees WHERE id=?", (nid,))


def remove_nominee(c, aid: int, nid: int) -> None:
    c.execute("DELETE FROM votes WHERE award_id=? AND nominee_id=?", (aid, nid))
    c.execute("DELETE FROM paid_votes WHERE award_id=? AND nominee_id=?", (aid, nid))
    c.execute("DELETE FROM nominees WHERE award_id=? AND id=?", (aid, nid))


def set_winners(c, aid: int, nominee_ids: list[int]) -> None:
    c.execute("UPDATE nominees SET is_winner=0 WHERE award_id=?", (aid,))
    for nid in nominee_ids:
        c.execute("UPDATE nominees SET is_winner=1 WHERE award_id=? AND id=?", (aid, nid))


# ---------- голоса ----------
def get_vote(c, aid: int, uid: int) -> int | None:
    r = q1(c, "SELECT nominee_id FROM votes WHERE award_id=? AND user_id=?", (aid, uid))
    return r["nominee_id"] if r else None


def cast_vote(c, aid: int, uid: int, nid: int, risk: int = 0) -> str:
    prev = get_vote(c, aid, uid)
    if prev == nid:
        return "same"
    c.execute(
        """INSERT INTO votes(award_id, user_id, nominee_id, created_at, risk, flagged, suspect) VALUES(?,?,?,?,?,0,0)
           ON CONFLICT(award_id, user_id) DO UPDATE SET nominee_id=excluded.nominee_id,
           created_at=excluded.created_at, risk=excluded.risk, flagged=0, suspect=0""",
        (aid, uid, nid, now(), risk),
    )
    return "changed" if prev is not None else "new"


def _bursts(rows: list[dict], burst: int) -> set[int]:
    """Пользователи из любого окна FARM_WINDOW, где набралось не меньше burst голосов."""
    bad: set[int] = set()
    j = 0
    for i, r in enumerate(rows):
        while rows[j]["created_at"] < r["created_at"] - FARM_WINDOW:
            j += 1
        if i - j + 1 >= burst:
            bad.update(x["user_id"] for x in rows[j:i + 1])
    return bad


def detect_farm(c, aid: int, auto: bool = False) -> int:
    """Антинакрутка. Ищет серии голосов от «рискованных» аккаунтов (нет фото, username, Premium, странное имя):
    1) 12+ голосов с риском 2+ за 15 минут;
    2) 8+ голосов с риском 4+ (почти пустые профили) за 15 минут;
    3) 8+ голосов с риском 2+ за 15 минут за одного и того же участника.
    Найденные помечаются подозрительными (suspect=1). Если auto, они сразу не засчитываются (flagged=1).
    Голоса, которые владелец вернул вручную (suspect=2), больше не трогаем."""
    rows = q(c, "SELECT user_id, nominee_id, risk, created_at, suspect FROM votes WHERE award_id=? AND risk>=2 ORDER BY created_at", (aid,))
    burst = FARM_BURST
    bad = _bursts(rows, burst)
    bad |= _bursts([r for r in rows if r["risk"] >= 4], max(6, burst - 4))
    per: dict[int, list[dict]] = {}
    for r in rows:
        per.setdefault(r["nominee_id"], []).append(r)
    for lst in per.values():
        bad |= _bursts(lst, max(6, burst - 4))
    marked = 0
    for uid in bad:
        cur = c.execute("UPDATE votes SET suspect=1 WHERE award_id=? AND user_id=? AND suspect=0", (aid, uid))
        marked += cur.rowcount
        if auto:
            c.execute("UPDATE votes SET flagged=1 WHERE award_id=? AND user_id=? AND suspect=1", (aid, uid))
    return marked


def flagged_count(c, aid: int) -> int:
    """Сколько голосов отсеяно (не засчитывается)."""
    return c.execute("SELECT COUNT(*) FROM votes WHERE award_id=? AND flagged=1", (aid,)).fetchone()[0]


def suspect_count(c, aid: int) -> int:
    """Сколько подозрительных голосов пока засчитывается (ждёт решения владельца)."""
    return c.execute("SELECT COUNT(*) FROM votes WHERE award_id=? AND suspect=1 AND flagged=0", (aid,)).fetchone()[0]


def remove_suspects(c, aid: int) -> int:
    return c.execute("UPDATE votes SET flagged=1 WHERE award_id=? AND suspect=1 AND flagged=0", (aid,)).rowcount


def restore_suspects(c, aid: int) -> int:
    """Вернуть голоса: они снова считаются и больше не помечаются подозрительными."""
    return c.execute("UPDATE votes SET flagged=0, suspect=2 WHERE award_id=? AND suspect=1", (aid,)).rowcount


# ---------- виджеты (личка) ----------
def add_widget(c, aid: int, chat_id: int, message_id: int) -> None:
    c.execute("INSERT OR IGNORE INTO widgets(award_id, chat_id, message_id, created_at) VALUES(?,?,?,?)", (aid, chat_id, message_id, now()))


def widgets_for(c, aid: int) -> list[dict]:
    return q(c, "SELECT * FROM widgets WHERE award_id=?", (aid,))


def is_widget(c, chat_id: int, message_id: int) -> bool:
    return c.execute("SELECT 1 FROM widgets WHERE chat_id=? AND message_id=?", (chat_id, message_id)).fetchone() is not None


def delete_widget(c, wid: int) -> None:
    c.execute("DELETE FROM widgets WHERE id=?", (wid,))


def add_paid_vote(c, aid: int, uid: int, nid: int, qty: int, stars: int, charge_id: str) -> bool:
    cur = c.execute(
        "INSERT OR IGNORE INTO paid_votes(award_id, user_id, nominee_id, qty, stars, charge_id, created_at) VALUES(?,?,?,?,?,?,?)",
        (aid, uid, nid, qty, stars, charge_id, now()),
    )
    return cur.rowcount == 1


def has_paid_vote(c, aid: int, uid: int) -> bool:
    return q1(c, "SELECT 1 AS x FROM paid_votes WHERE award_id=? AND user_id=? LIMIT 1", (aid, uid)) is not None


def delete_paid_vote(c, charge_id: str) -> int:
    return c.execute("DELETE FROM paid_votes WHERE charge_id=?", (charge_id,)).rowcount


def recent_votes(c, aid: int, limit: int = 8) -> list[dict]:
    """Последние голоса для прямого эфира (без имён голосующих)."""
    return q(
        c,
        """SELECT n.name AS name, t.ts AS ts, t.qty AS qty FROM (
             SELECT nominee_id, created_at AS ts, 1 AS qty FROM votes WHERE award_id=? AND flagged=0
             UNION ALL SELECT nominee_id, created_at AS ts, qty FROM paid_votes WHERE award_id=?
           ) t JOIN nominees n ON n.id=t.nominee_id ORDER BY t.ts DESC LIMIT ?""",
        (aid, aid, limit),
    )


def get_award_by_code(c, code: str) -> dict | None:
    return q1(c, "SELECT * FROM awards WHERE code=?", (code.strip().lower(),))


# ---------- чаты, где состоит бот ----------
def upsert_chat(c, chat_id: int, title: str | None, ctype: str, username: str | None, added_by: int | None) -> None:
    c.execute(
        """INSERT INTO chats(chat_id, title, type, username, added_by, active, updated_at) VALUES(?,?,?,?,?,1,?)
           ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title, type=excluded.type, username=excluded.username,
           added_by=COALESCE(excluded.added_by, added_by), active=1, updated_at=excluded.updated_at""",
        (chat_id, title, ctype, username, added_by, now()),
    )


def deactivate_chat(c, chat_id: int) -> None:
    c.execute("UPDATE chats SET active=0, updated_at=? WHERE chat_id=?", (now(), chat_id))


def active_chats(c, limit: int = 60) -> list[dict]:
    return q(c, "SELECT * FROM chats WHERE active=1 ORDER BY updated_at DESC LIMIT ?", (limit,))


# ---------- посты ----------
def add_post(c, aid: int, chat_id: int | None = None, message_id: int | None = None,
             inline_id: str | None = None) -> None:
    c.execute(
        "INSERT OR IGNORE INTO posts(award_id, chat_id, message_id, inline_id) VALUES(?,?,?,?)",
        (aid, chat_id, message_id, inline_id),
    )


def posts(c, aid: int) -> list[dict]:
    return q(c, "SELECT * FROM posts WHERE award_id=?", (aid,))


def reqs(c, aid: int) -> list[dict]:
    return q(c, "SELECT chat_id, title, username FROM award_reqs WHERE award_id=? ORDER BY id", (aid,))


def set_reqs(c, aid: int, items: list[dict]) -> None:
    c.execute("DELETE FROM award_reqs WHERE award_id=?", (aid,))
    for r in items:
        c.execute("INSERT OR IGNORE INTO award_reqs(award_id, chat_id, title, username) VALUES(?,?,?,?)",
                  (aid, r["chat_id"], r["title"], r.get("username")))


def set_pinned(c, aid: int, chat_id: int, message_id: int, flag: bool) -> None:
    c.execute("UPDATE posts SET pinned=? WHERE award_id=? AND chat_id=? AND message_id=?", (int(flag), aid, chat_id, message_id))


def delete_post(c, pid: int) -> None:
    c.execute("DELETE FROM posts WHERE id=?", (pid,))


# ---------- платежи ----------
def add_payment(c, uid: int, aid: int, stars: int, charge_id: str) -> bool:
    cur = c.execute(
        "INSERT OR IGNORE INTO payments(user_id, award_id, stars, charge_id, created_at) VALUES(?,?,?,?,?)",
        (uid, aid, stars, charge_id, now()),
    )
    return cur.rowcount == 1


def get_payment(c, charge_id: str) -> dict | None:
    return q1(c, "SELECT * FROM payments WHERE charge_id=?", (charge_id,))


def mark_refunded(c, charge_id: str) -> None:
    c.execute("UPDATE payments SET refunded=1 WHERE charge_id=?", (charge_id,))


def recent_payments(c, limit: int = 10) -> list[dict]:
    return q(c, "SELECT * FROM payments ORDER BY id DESC LIMIT ?", (limit,))


# ---------- статистика ----------
def stats(c) -> dict:
    one = lambda sql: c.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "users": one("SELECT COUNT(*) FROM users"),
        "awards": one("SELECT COUNT(*) FROM awards WHERE status!='draft'"),
        "active": one("SELECT COUNT(*) FROM awards WHERE status='active'"),
        "finished": one("SELECT COUNT(*) FROM awards WHERE status='finished'"),
        "official": one("SELECT COUNT(*) FROM awards WHERE official=1 AND status!='draft'"),
        "votes": one("SELECT COUNT(*) FROM votes"),
        "stars": one("SELECT COALESCE(SUM(stars),0) FROM payments WHERE refunded=0"),
        "payments": one("SELECT COUNT(*) FROM payments WHERE refunded=0"),
    }
