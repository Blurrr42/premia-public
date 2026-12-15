"""Бизнес-логика премий (без Telegram). Функции принимают sqlite-соединение первым аргументом."""
from __future__ import annotations

import re

from . import repo
from . import tz as tz_mod
from . import wallet

TITLE_MAX = 100
DESC_MAX = 500
NAME_MAX = 60
NDESC_MAX = 200
MAX_NOMINEES = 30  # перезаписывается из конфига при старте

MODES = ("vote", "judge")
MAX_VOTE_PRICE = 100
PACKS = (1, 5, 10)  # пакеты платных голосов


class AwardError(Exception):
    """Ошибка, текст которой можно показать пользователю."""


def clip(s: str | None, n: int) -> str:
    return (s or "").strip()[:n]


NOMINEE_SEP = " - "


def parse_nominee_line(line: str) -> tuple[str, str]:
    """'Имя - описание' -> (имя, описание). Разделитель: дефис с пробелами. Старый вариант через | тоже понимаем."""
    sep = NOMINEE_SEP if NOMINEE_SEP in line else ("|" if "|" in line else None)
    if sep is None:
        return clip(line, NAME_MAX), ""
    name, _, desc = line.partition(sep)
    return clip(name, NAME_MAX), clip(desc, NDESC_MAX)


# ---------- создание ----------
def create_award(c, owner_id: int, *, title: str, description: str = "", mode: str = "vote",
                 join_open: bool = False, hide_results: bool = False, public: bool = False,
                 official: bool = False, require_chat: str | None = None,
                 ends_at: int | None = None, is_admin: bool = False, open_limit: int = 20,
                 vote_price: int = 0, anti_bot: bool = True, anti_bot_auto: bool = False,
                 show_owner: bool = False, tz: int = 0, multi_vote: bool = True, pin_posts: bool = False, result_image: bool = True) -> int:
    title = clip(title, TITLE_MAX)
    if not title:
        raise AwardError("Название не может быть пустым")
    if mode not in MODES:
        raise AwardError("Неизвестный режим премии")
    if ends_at is not None and ends_at <= repo.now() + 30:
        raise AwardError("Срок окончания должен быть в будущем")
    vote_price = max(0, min(int(vote_price or 0), MAX_VOTE_PRICE))
    if mode != "vote":
        vote_price = 0
    if not is_admin and repo.count_open_by_owner(c, owner_id) >= open_limit:
        raise AwardError(f"Нельзя вести больше {open_limit} премий одновременно. Завершите старые.")
    return repo.create_award(
        c, owner_id,
        title=title, description=clip(description, DESC_MAX), mode=mode,
        join_open=int(join_open), hide_results=int(hide_results and mode == "vote"),
        public=int(public), official=int(official), require_chat=require_chat, ends_at=ends_at,
        vote_price=vote_price, anti_bot=int(bool(anti_bot)), anti_bot_auto=int(bool(anti_bot and anti_bot_auto)),
        show_owner=int(bool(show_owner)),
        tz=tz_mod.clean(tz),
        multi_vote=int(bool(multi_vote)), pin_posts=int(bool(pin_posts)), result_image=int(bool(result_image)),
    )


def activate(c, aid: int, stars: int = 0) -> bool:
    a = repo.get_award(c, aid)
    if not a or a["status"] != "draft":
        return False
    repo.update_award(c, aid, status="active", activated_at=repo.now(), paid_stars=stars)
    return True


# ---------- представление ----------
def build_view(c, aid: int, viewer_id: int | None = None) -> dict | None:
    a = repo.get_award(c, aid)
    if not a:
        return None
    noms = repo.nominees(c, aid)
    total = sum(n["votes"] for n in noms)
    reqs = repo.reqs(c, aid)
    owner = repo.get_user(c, a["owner_id"]) or {}
    owner_name = owner.get("first_name") or (f"@{owner['username']}" if owner.get("username") else "") or "Организатор"
    active = a["status"] == "active"
    hidden = active and a["mode"] == "vote" and bool(a["hide_results"])
    if hidden:
        for n in noms:
            n["votes"] = None
    expired = bool(a["ends_at"]) and a["ends_at"] <= repo.now()
    return {
        "award": a,
        "nominees": noms,
        "total": total,
        "reqs": reqs,
        "hidden": hidden,
        "owner_name": owner_name,
        "my_vote": repo.get_vote(c, aid, viewer_id) if viewer_id else None,
        "expired": expired,
        "can_vote": active and a["mode"] == "vote" and not expired and len(noms) > 0,
        "flagged": repo.flagged_count(c, aid),
        "suspects": repo.suspect_count(c, aid),
        "can_join": active and bool(a["join_open"]) and not expired and len(noms) < MAX_NOMINEES,
    }


# ---------- участники ----------
def add_nominee(c, aid: int, name: str, description: str = "", photo: str | None = None,
                user_id: int | None = None, added_by: int | None = None,
                self_join: bool = False) -> int:
    a = repo.get_award(c, aid)
    if not a:
        raise AwardError("Премия не найдена")
    allowed = ("active",) if self_join else ("draft", "active")
    if a["status"] not in allowed:
        raise AwardError("Сейчас нельзя добавить участника")
    if self_join:
        if not a["join_open"]:
            raise AwardError("В этой премии заявки закрыты")
        if a["ends_at"] and a["ends_at"] <= repo.now():
            raise AwardError("Приём заявок завершён")
        if user_id and any(n["user_id"] == user_id for n in repo.nominees(c, aid)):
            raise AwardError("Вы уже участвуете в этой премии")
    name = clip(name, NAME_MAX)
    if not name:
        raise AwardError("Имя участника не может быть пустым")
    if len(repo.nominees(c, aid)) >= MAX_NOMINEES:
        raise AwardError(f"Максимум участников: {MAX_NOMINEES}")
    return repo.add_nominee(c, aid, name, clip(description, NDESC_MAX), photo, user_id, added_by)


def remove_nominee(c, aid: int, nid: int) -> None:
    a = repo.get_award(c, aid)
    if not a or a["status"] not in ("draft", "active"):
        raise AwardError("Нельзя изменить участников")
    repo.remove_nominee(c, aid, nid)


# ---------- голосование ----------
def risk_score(user: dict | None, photos: int) -> int:
    """Подозрительность аккаунта. Сама по себе ничего не блокирует, важны только серии (см. repo.detect_farm).
    Нет фото профиля +2, нет username +1, имя без букв или из одного символа +1, Premium -2."""
    u = user or {}
    score = 0
    if photos == 0:
        score += 2
    if not u.get("username"):
        score += 1
    name = (u.get("first_name") or "").strip()
    if len(name) < 2 or not re.search(r"[A-Za-zА-Яа-яЁё]", name):
        score += 1
    if u.get("premium"):
        score -= 2
    return max(0, score)


def check_votable(c, aid: int, nid: int) -> dict:
    a = repo.get_award(c, aid)
    if not a or a["status"] == "draft":
        raise AwardError("Премия не найдена")
    if a["status"] == "finished":
        raise AwardError("Голосование уже завершено")
    if a["status"] != "active":
        raise AwardError("Премия недоступна")
    if a["mode"] != "vote":
        raise AwardError("В этой премии победителя выбирает судья")
    if a["ends_at"] and a["ends_at"] <= repo.now():
        raise AwardError("Время голосования вышло")
    n = repo.get_nominee(c, nid)
    if not n or n["award_id"] != aid:
        raise AwardError("Участник не найден (возможно, его удалили)")
    return a


def check_paid_limit(c, a: dict, uid: int, qty: int) -> None:
    """Если «несколько голосов» выключено: один платный голос на человека."""
    if a.get("multi_vote", 1):
        return
    if qty != 1:
        raise AwardError("В этой премии можно купить только один голос")
    if repo.has_paid_vote(c, a["id"], uid):
        raise AwardError("В этой премии можно проголосовать только один раз")


def paid_vote(c, aid: int, uid: int, nid: int, qty: int, stars: int, charge_id: str) -> bool:
    a = check_votable(c, aid, nid)
    if not a["vote_price"]:
        raise AwardError("Голоса в этой премии бесплатные")
    check_paid_limit(c, a, uid, qty)
    return repo.add_paid_vote(c, aid, uid, nid, qty, stars, charge_id)


def vote(c, aid: int, uid: int, nid: int, risk: int = 0) -> tuple[str, str]:
    a = repo.get_award(c, aid)
    if not a or a["status"] == "draft":
        raise AwardError("Премия не найдена")
    if a["status"] == "finished":
        raise AwardError("Голосование уже завершено")
    if a["status"] != "active":
        raise AwardError("Премия недоступна")
    if a["mode"] != "vote":
        raise AwardError("В этой премии победителя выбирает судья")
    if a["ends_at"] and a["ends_at"] <= repo.now():
        raise AwardError("Время голосования вышло")
    n = repo.get_nominee(c, nid)
    if not n or n["award_id"] != aid:
        raise AwardError("Участник не найден (возможно, его удалили)")
    if a["vote_price"]:
        raise AwardError(f"Голоса в этой премии платные: {a['vote_price']} ⭐ за голос")
    res = repo.cast_vote(c, aid, uid, nid, risk)
    if a["anti_bot"] and risk >= 2:
        repo.detect_farm(c, aid, bool(a["anti_bot_auto"]))
    return res, n["name"]


# ---------- завершение ----------
def finish(c, aid: int, winner_ids: list[int] | None = None) -> dict:
    a = repo.get_award(c, aid)
    if not a:
        raise AwardError("Премия не найдена")
    if a["status"] != "active":
        raise AwardError("Премия уже завершена или не запущена")
    if a["anti_bot"]:
        repo.detect_farm(c, aid, bool(a["anti_bot_auto"]))
    noms = repo.nominees(c, aid)
    if a["mode"] == "judge":
        winners = [n for n in noms if n["id"] in (winner_ids or [])]
        if not winners:
            raise AwardError("Сначала выберите победителя")
    else:
        top = max((n["votes"] for n in noms), default=0)
        winners = [n for n in noms if top > 0 and n["votes"] == top]
    repo.set_winners(c, aid, [n["id"] for n in winners])
    repo.update_award(c, aid, status="finished", finished_at=repo.now())
    payout = wallet.credit_award(c, aid)  # звёзды за платные голоса на внутренний счёт организатора
    return {"award": repo.get_award(c, aid), "winners": winners, "total": sum(n["votes"] for n in noms), "payout": payout}


def cancel(c, aid: int) -> None:
    a = repo.get_award(c, aid)
    if not a:
        raise AwardError("Премия не найдена")
    if a["status"] in ("finished", "cancelled"):
        raise AwardError("Премия уже завершена")
    repo.update_award(c, aid, status="cancelled")


def edit(c, aid: int, *, title: str | None = None, description: str | None = None,
         ends_at: int | None = None, clear_deadline: bool = False) -> None:
    a = repo.get_award(c, aid)
    if not a or a["status"] not in ("draft", "active"):
        raise AwardError("Эту премию нельзя изменить")
    fields: dict = {}
    if title is not None:
        t = clip(title, TITLE_MAX)
        if not t:
            raise AwardError("Название не может быть пустым")
        fields["title"] = t
    if description is not None:
        fields["description"] = clip(description, DESC_MAX)
    if clear_deadline:
        fields["ends_at"] = None
        fields["end_notified"] = 0
    elif ends_at is not None:
        if ends_at <= repo.now() + 30:
            raise AwardError("Срок окончания должен быть в будущем")
        fields["ends_at"] = ends_at
        fields["end_notified"] = 0
    repo.update_award(c, aid, **fields)
