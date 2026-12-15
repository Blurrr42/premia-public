"""Внутренний звёздный счёт: начисления за платные голоса, пополнение, покупка подарков, профиль."""
from __future__ import annotations

from . import repo
from .repo import q, q1


TOPUP_AMOUNTS = (50, 100, 250, 500, 1000, 2500)
TOPUP_MAX = 10000


def topup_invoice_args(uid: int, n: int) -> dict:
    """Параметры счёта на пополнение (общие для бота и мини-приложения)."""
    return dict(
        title="Пополнение звёздного счёта",
        description=f"{n} ⭐ на внутренний счёт бота Триумф. Их можно потратить на подарки в магазине.",
        payload=f"topup:{uid}:{n}",
        currency="XTR",
        prices=[{"label": "Пополнение счёта", "amount": n}],
    )


def balance(c, uid: int) -> int:
    return int(c.execute("SELECT COALESCE(SUM(delta),0) FROM ledger WHERE user_id=?", (uid,)).fetchone()[0])


def _add(c, uid: int, delta: int, kind: str, ref: str, note: str = "") -> bool:
    """Запись в журнал. Пара (kind, ref) уникальна: повторное начисление игнорируется."""
    cur = c.execute(
        "INSERT OR IGNORE INTO ledger(user_id, delta, kind, ref, note, created_at) VALUES(?,?,?,?,?,?)",
        (uid, int(delta), kind, str(ref), note[:200], repo.now()),
    )
    return cur.rowcount == 1


def credit_award(c, aid: int) -> dict | None:
    """После завершения премии: звёзды за платные голоса переходят на счёт организатора (один раз)."""
    a = repo.get_award(c, aid)
    if not a:
        return None
    stars = int(c.execute("SELECT COALESCE(SUM(stars),0) FROM paid_votes WHERE award_id=?", (aid,)).fetchone()[0])
    if stars <= 0:
        return None
    if not _add(c, a["owner_id"], stars, "award", aid, f"Платные голоса: {a['title']}"):
        return None
    return {"owner_id": a["owner_id"], "stars": stars, "balance": balance(c, a["owner_id"])}


def reverse_paid_vote(c, aid: int, stars: int, charge_id: str) -> None:
    """Возврат платного голоса после выплаты: списываем звёзды со счёта организатора."""
    a = repo.get_award(c, aid)
    if a and q1(c, "SELECT 1 AS x FROM ledger WHERE kind='award' AND ref=?", (str(aid),)):
        _add(c, a["owner_id"], -int(stars), "award_refund", charge_id, f"Возврат голоса: {a['title']}")


def topup(c, uid: int, stars: int, charge_id: str) -> bool:
    return _add(c, uid, stars, "topup", charge_id, "Пополнение")


def reverse_topup(c, uid: int, stars: int, charge_id: str) -> None:
    _add(c, uid, -int(stars), "topup_refund", charge_id, "Возврат пополнения")


def spend_gift(c, uid: int, stars: int, ref: str, title: str) -> bool:
    """Атомарно: проверяем баланс и списываем (вызывается внутри одной транзакции db.run)."""
    if stars <= 0 or balance(c, uid) < stars:
        return False
    return _add(c, uid, -stars, "gift", ref, f"Подарок: {title}")


def refund_gift(c, uid: int, stars: int, ref: str, title: str) -> None:
    _add(c, uid, stars, "gift_back", ref, f"Подарок не отправился: {title}")


def log_gift(c, uid: int, gift_id: str, title: str, stars: int, status: str, error: str = "") -> None:
    c.execute(
        "INSERT INTO gifts_log(user_id, gift_id, title, stars, status, error, created_at) VALUES(?,?,?,?,?,?,?)",
        (uid, str(gift_id), title[:80], int(stars), status, error[:300], repo.now()),
    )


def history(c, uid: int, limit: int = 10) -> list[dict]:
    return q(c, "SELECT delta, kind, note, created_at FROM ledger WHERE user_id=? ORDER BY id DESC LIMIT ?", (uid, limit))


def gifts_history(c, uid: int, limit: int = 10) -> list[dict]:
    return q(c, "SELECT title, stars, created_at FROM gifts_log WHERE user_id=? AND status='sent' ORDER BY id DESC LIMIT ?", (uid, limit))


LEVELS = [(0, "Новичок"), (1, "Организатор"), (5, "Опытный организатор"), (15, "Мастер премий"), (40, "Легенда премий")]


def profile(c, uid: int) -> dict:
    """Всё для профиля: бот и мини-приложение показывают одни и те же цифры."""
    one = lambda sql, args=(uid,): int(c.execute(sql, args).fetchone()[0] or 0)  # noqa: E731
    created = one("SELECT COUNT(*) FROM awards WHERE owner_id=? AND status!='draft'")
    finished = one("SELECT COUNT(*) FROM awards WHERE owner_id=? AND status='finished'")
    active = one("SELECT COUNT(*) FROM awards WHERE owner_id=? AND status='active'")
    free_votes = one("SELECT COUNT(*) FROM votes v JOIN awards a ON a.id=v.award_id WHERE a.owner_id=? AND v.flagged=0 AND a.status!='draft'")
    paid_votes = one("SELECT COALESCE(SUM(p.qty),0) FROM paid_votes p JOIN awards a ON a.id=p.award_id WHERE a.owner_id=?")
    participants = one("SELECT COUNT(*) FROM nominees n JOIN awards a ON a.id=n.award_id WHERE a.owner_id=? AND a.status!='draft'")
    wins = one("SELECT COUNT(*) FROM nominees n JOIN awards a ON a.id=n.award_id WHERE n.user_id=? AND n.is_winner=1 AND a.status='finished'")
    cast = one("SELECT COUNT(*) FROM votes WHERE user_id=?") + one("SELECT COALESCE(SUM(qty),0) FROM paid_votes WHERE user_id=?")
    spent_votes = one("SELECT COALESCE(SUM(stars),0) FROM paid_votes WHERE user_id=?")
    earned = one("SELECT COALESCE(SUM(delta),0) FROM ledger WHERE user_id=? AND kind IN ('award','award_refund')")
    topped = one("SELECT COALESCE(SUM(delta),0) FROM ledger WHERE user_id=? AND kind IN ('topup','topup_refund')")
    gifts_stars = one("SELECT COALESCE(SUM(stars),0) FROM gifts_log WHERE user_id=? AND status='sent'")
    gifts_n = one("SELECT COUNT(*) FROM gifts_log WHERE user_id=? AND status='sent'")
    pending = one("""SELECT COALESCE(SUM(p.stars),0) FROM paid_votes p JOIN awards a ON a.id=p.award_id
                     WHERE a.owner_id=? AND a.status='active'""")
    u = repo.get_user(c, uid) or {}
    level = [name for need, name in LEVELS if created >= need][-1]
    badges = []
    if created >= 1:
        badges.append(("🎬", "Первая премия"))
    if finished >= 5:
        badges.append(("🏁", "5 завершённых премий"))
    if wins >= 1:
        badges.append(("🏆", "Победитель"))
    if free_votes + paid_votes >= 100:
        badges.append(("🔥", "100 голосов за ваши премии"))
    if earned >= 100:
        badges.append(("💰", "Заработано 100 ⭐"))
    if gifts_n >= 1:
        badges.append(("🎁", "Первый подарок"))
    if cast >= 20:
        badges.append(("🗳", "Активный избиратель"))
    return {
        "created": created, "finished": finished, "active": active,
        "votes_received": free_votes + paid_votes, "paid_votes_received": paid_votes, "participants": participants,
        "wins": wins, "votes_cast": cast, "spent_on_votes": spent_votes,
        "earned": earned, "topped_up": topped, "gifts_stars": gifts_stars, "gifts_count": gifts_n,
        "pending": pending, "balance": balance(c, uid), "level": level, "badges": badges,
        "since": u.get("created_at"),
    }


def totals(c) -> dict:
    """Для админа: сколько звёзд бот должен пользователям (сумма всех балансов)."""
    return {"owed": int(c.execute("SELECT COALESCE(SUM(delta),0) FROM ledger").fetchone()[0]),
            "gifts": int(c.execute("SELECT COALESCE(SUM(stars),0) FROM gifts_log WHERE status='sent'").fetchone()[0])}
