"""Логика API мини-приложения. Не зависит от веб-сервера: каждая функция принимает uid и данные запроса."""
from __future__ import annotations

import asyncio
import logging
import time

from aiogram.types import BufferedInputFile

from .. import flows, render, repo, service, shop, wallet
from ..ctx import ctx
from .. import tz as tz_mod
from ..service import AwardError

log = logging.getLogger("premia.api")

MAX_UPLOAD = 6 * 1024 * 1024
_photo_cache: dict[int, bytes] = {}
_presence: dict[int, dict[int, float]] = {}  # премия -> {пользователь: время последнего визита в эфир}
VIEW_TTL = 20


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _int(v, name="id") -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        raise ApiError(400, f"Неверный параметр: {name}") from None


def _str(v, limit: int) -> str:
    return str(v or "").strip()[:limit]


# ---------- сериализация ----------
def _summary(a: dict, winners: list[str] | None = None) -> dict:
    hide = a["status"] == "active" and a["mode"] == "vote" and bool(a["hide_results"])
    return {
        "id": a["id"], "title": a["title"], "mode": a["mode"], "status": a["status"],
        "official": bool(a["official"]), "public": bool(a["public"]),
        "nominees": a.get("nominee_count", 0),
        "votes": None if hide else a.get("total_votes", 0),
        "ends_at": a["ends_at"], "tz": tz_mod.clean(a.get("tz", 0)), "winners": winners or [],
    }


async def _is_owner(uid: int, a: dict) -> bool:
    return a["owner_id"] == uid or ctx.is_admin(uid)


async def _owned(uid: int, aid: int) -> dict:
    a = await ctx.db.run(lambda c: repo.get_award(c, aid))
    if not a:
        raise ApiError(404, "Премия не найдена")
    if not await _is_owner(uid, a):
        raise ApiError(403, "Это не ваша премия")
    return a


# ---------- профиль ----------
async def get_me(uid: int, p, q, body) -> dict:
    user = await ctx.db.run(lambda c: repo.get_user(c, uid)) or {}
    prefs = await ctx.db.run(lambda c: flows.load_prefs(c, uid))
    saved_reqs = await ctx.db.run(lambda c: flows.load_saved_reqs(c, uid))
    cfg = ctx.cfg
    is_admin = ctx.is_admin(uid)
    return {
        "prefs": prefs,
        "saved_reqs": saved_reqs,
        "id": uid,
        "name": user.get("first_name") or user.get("username") or "Гость",
        "is_admin": is_admin,
        "credits": user.get("credits", 0),
        "price": cfg.price_stars,
        "free": cfg.price_stars == 0 or (is_admin and cfg.free_for_admins),
        "official": {
            "enabled": bool(cfg.official_chat_id),
            "title": cfg.official_title,
            "username": cfg.official_username,
        },
        "max_nominees": cfg.max_nominees,
        "bot": cfg.bot_username,
    }


# ---------- профиль, счёт, магазин ----------
async def profile(uid: int, p, q, body) -> dict:
    def load(c):
        return wallet.profile(c, uid), wallet.history(c, uid, 10), wallet.gifts_history(c, uid, 6)

    prof, hist, gifts = await ctx.db.run(load)
    user = await ctx.db.run(lambda c: repo.get_user(c, uid)) or {}
    prof["badges"] = [{"icon": i, "title": t} for i, t in prof["badges"]]
    return {"profile": prof, "history": hist, "gifts": gifts,
            "name": user.get("first_name") or user.get("username") or "Гость", "topup": [50, 100, 250, 500, 1000, 2500]}


async def shop_list(uid: int, p, q, body) -> dict:
    if not shop.enabled():
        bal = await ctx.db.run(lambda c: wallet.balance(c, uid))
        return {"enabled": False, "balance": bal, "items": [], "stub": shop.STUB}
    try:
        items = await shop.catalog()
    except shop.ShopError as e:
        raise ApiError(503, str(e)) from None
    bal = await ctx.db.run(lambda c: wallet.balance(c, uid))
    return {"enabled": True, "balance": bal, "items": items}


async def shop_buy(uid: int, p, q, body) -> dict:
    gid = str(body.get("gift_id") or "")[:40]
    if not gid:
        raise ApiError(400, "Не выбран подарок")
    try:
        res = await shop.buy(uid, gid)
    except shop.ShopError as e:
        raise ApiError(400, str(e)) from None
    return {"ok": True, "balance": res["balance"], "gift": res["gift"]}


async def topup_invoice(uid: int, p, q, body) -> dict:
    from ..wallet import TOPUP_MAX, topup_invoice_args

    n = _int(body.get("stars"), "stars")
    if not 1 <= n <= TOPUP_MAX:
        raise ApiError(400, f"Сумма от 1 до {TOPUP_MAX} ⭐")
    return {"link": await ctx.bot.create_invoice_link(**topup_invoice_args(uid, n))}


# ---------- списки ----------
async def list_awards(uid: int, p, q, body) -> dict:
    tab = q.get("tab", "mine")

    def load(c):
        if tab == "mine":
            rows = repo.awards_by_owner(c, uid, 100, 0)
        elif tab == "joined":
            rows = repo.awards_joined(c, uid, 100)
        elif tab == "catalog":
            rows = repo.catalog(c, 60, 0)
        elif tab == "hall":
            rows = repo.hall(c, 60, 0)
        else:
            raise ApiError(400, "Неизвестная вкладка")
        out = []
        for a in rows:
            winners = repo.winner_names(c, a["id"]) if a["status"] == "finished" else []
            out.append(_summary(a, winners))
        return out

    return {"items": await ctx.db.run(load)}


async def get_award(uid: int, p, q, body) -> dict:
    aid = _int(p.get("id"))
    v = await flows.get_view(aid, uid)
    if not v:
        raise ApiError(404, "Премия не найдена")
    a = v["award"]
    owner = await _is_owner(uid, a)
    if a["status"] in ("draft", "cancelled") and not owner:
        raise ApiError(404, "Премия не найдена")
    subscribed = True
    if a["require_chat"] and a["status"] == "active":
        raw = a["require_chat"]
        subscribed = await flows.is_subscribed(int(raw) if raw.lstrip("-").isdigit() else raw, uid)
    missing = await flows.missing_reqs(aid, uid) if a["status"] == "active" else []
    if missing:
        subscribed = False
    noms = [
        {
            "id": n["id"], "name": n["name"], "description": n["description"],
            "photo": bool(n["photo"]), "votes": n["votes"], "winner": bool(n["is_winner"]),
            "mine": n["user_id"] == uid,
        }
        for n in v["nominees"]
    ]
    return {
        "id": a["id"], "title": a["title"], "description": a["description"], "mode": a["mode"],
        "status": a["status"], "official": bool(a["official"]), "public": bool(a["public"]),
        "join_open": bool(a["join_open"]), "hide_results": bool(a["hide_results"]),
        "ends_at": a["ends_at"], "expired": v["expired"], "total": None if v["hidden"] else v["total"],
        "hidden": v["hidden"], "owner_name": v["owner_name"], "is_owner": owner,
        "my_vote": v["my_vote"], "can_vote": v["can_vote"], "can_join": v["can_join"],
        "already_in": any(n["mine"] for n in noms),
        "sub_required": (bool(a["require_chat"]) or bool(v["reqs"])) and a["status"] == "active",
        "reqs": [{"chat_id": r["chat_id"], "title": r["title"], "username": r["username"]} for r in v["reqs"]],
        "missing": [{"title": r["title"], "username": r["username"]} for r in missing],
        "subscribed": subscribed, "channel": {"title": ctx.cfg.official_title, "username": ctx.cfg.official_username},
        "nominees": noms,
        "link": render.start_link(ctx.cfg, f"a_{a['id']}"),
        "code": a["code"], "vote_price": a["vote_price"], "anti_bot": bool(a["anti_bot"]),
        "flagged": v["flagged"] if owner else 0, "suspects": v["suspects"] if owner else 0,
        "anti_bot_auto": bool(a["anti_bot_auto"]), "show_owner": bool(a.get("show_owner", 0)), "multi_vote": bool(a.get("multi_vote", 1)), "pin_posts": bool(a.get("pin_posts", 0)), "result_image": bool(a.get("result_image", 1)), "tz": tz_mod.clean(a.get("tz", 0)), "tz_label": tz_mod.label(tz_mod.clean(a.get("tz", 0))), "packs": list(service.PACKS) if a.get("multi_vote", 1) else [1],
        "widget_top": ctx.cfg.widget_top,
        "inline": f"@{ctx.cfg.bot_username} {a['code']}",
    }


# ---------- создание ----------
def _parse_nominees(raw) -> list[list[str]]:
    items: list[list[str]] = []
    if isinstance(raw, str):
        raw = [{"name": ln.partition("|")[0], "description": ln.partition("|")[2]} for ln in raw.splitlines()]
    for r in raw or []:
        if isinstance(r, dict):
            name = service.clip(r.get("name"), service.NAME_MAX)
            if name:
                photo = _str(r.get("photo"), 200) or None
                items.append([name, service.clip(r.get("description"), service.NDESC_MAX), photo])
    return items


async def resolve_req(uid: int, p, q, body) -> dict:
    return await flows.resolve_req(_str(body.get("link"), 200))


async def create_award(uid: int, p, q, body) -> dict:
    d = {
        "title": _str(body.get("title"), service.TITLE_MAX),
        "description": _str(body.get("description"), service.DESC_MAX),
        "mode": body.get("mode") if body.get("mode") in service.MODES else "vote",
        "join_open": bool(body.get("join_open")),
        "hide_results": bool(body.get("hide_results")),
        "public": bool(body.get("public")),
        "official": False,  # официальные премии убраны из интерфейса
        "hours": _int(body.get("hours") or 0, "hours"),
        "ends_at": _int(body.get("ends_at") or 0, "ends_at") or None,
        "vote_price": max(0, min(_int(body.get("vote_price") or 0, "vote_price"), service.MAX_VOTE_PRICE)),
        "anti_bot": body.get("anti_bot", True) is not False,
        "anti_bot_auto": body.get("anti_bot_auto") is True,
        "show_owner": body.get("show_owner") is True,
        "multi_vote": body.get("multi_vote", True) is not False,
        "pin_posts": body.get("pin_posts") is True,
        "result_image": body.get("result_image") is not False,
        "tz": tz_mod.clean(body.get("tz", 0)),
        "nominees": _parse_nominees(body.get("nominees")),
        "reqs": flows.clean_reqs(body.get("reqs") if isinstance(body.get("reqs"), list) else []),
    }
    if d["ends_at"] and d["ends_at"] <= int(time.time()) + 30:
        raise ApiError(400, "Дата окончания должна быть в будущем")
    if not d["title"]:
        raise ApiError(400, "Введите название премии")
    if not d["nominees"] and not d["join_open"]:
        raise ApiError(400, "Добавьте участников или разрешите заявки")
    aid, how = await flows.create_and_launch(uid, d)
    if how != "pay":
        asyncio.create_task(flows.after_activation(aid))
    return {"id": aid, "how": how, "status": "active" if how != "pay" else "draft"}


async def make_invoice(uid: int, p, q, body) -> dict:
    aid = _int(p.get("id"))
    a = await _owned(uid, aid)
    if a["status"] != "draft":
        raise ApiError(400, "Премия уже оплачена или отменена")
    if a["owner_id"] != uid:
        raise ApiError(403, "Оплатить может только создатель")
    link = await flows.create_invoice_link(aid, a["title"])
    return {"link": link}


# ---------- платные голоса ----------
async def vote_invoice(uid: int, p, q, body) -> dict:
    aid = _int(p.get("id"))
    nid = _int(body.get("nominee_id"), "nominee_id")
    qty = _int(body.get("qty") or 1, "qty")
    return {"link": await flows.create_vote_invoice_link(uid, aid, nid, qty)}


# ---------- прямой эфир ----------
async def live(uid: int, p, q, body) -> dict:
    aid = _int(p.get("id"))
    v = await flows.get_view(aid, uid)
    if not v:
        raise ApiError(404, "Премия не найдена")
    a = v["award"]
    owner = await _is_owner(uid, a)
    if a["status"] in ("draft", "cancelled") and not owner:
        raise ApiError(404, "Премия не найдена")
    # время вышло: завершаем сразу, не дожидаясь фоновой проверки, чтобы эфир был точным
    if a["status"] == "active" and a["mode"] == "vote" and a["ends_at"] and a["ends_at"] <= time.time():
        try:
            await flows.finish_and_announce(aid)
        except AwardError:
            pass
        v = await flows.get_view(aid, uid)
        a = v["award"]
    now = time.time()
    room = _presence.setdefault(aid, {})
    room[uid] = now
    for k in [k for k, t in room.items() if now - t > VIEW_TTL]:
        del room[k]
    if len(_presence) > 500:
        _presence.pop(next(iter(_presence)))
    recent = [] if v["hidden"] else await ctx.db.run(lambda c: repo.recent_votes(c, aid, 6))
    noms = [
        {"id": n["id"], "name": n["name"], "votes": n["votes"], "photo": bool(n["photo"]), "winner": bool(n["is_winner"])}
        for n in v["nominees"]
    ]
    return {
        "id": aid, "title": a["title"], "status": a["status"], "mode": a["mode"], "ends_at": a["ends_at"],
        "now": int(now), "viewers": len(room), "hidden": v["hidden"], "total": None if v["hidden"] else v["total"],
        "is_owner": owner, "nominees": noms, "recent": recent, "vote_price": a["vote_price"],
        "finished_at": a["finished_at"], "official": bool(a["official"]),
    }


# ---------- публикация в несколько чатов ----------
async def my_chats(uid: int, p, q, body) -> dict:
    chats = await flows.user_chats(uid)
    return {"items": [{"id": c["chat_id"], "title": c["title"] or str(c["chat_id"]), "type": c["type"]} for c in chats]}


async def publish_many(uid: int, p, q, body) -> dict:
    aid = _int(p.get("id"))
    a = await _owned(uid, aid)
    if a["status"] not in ("active", "finished"):
        raise ApiError(400, "Сначала запустите премию")
    allowed = {c["chat_id"] for c in await flows.user_chats(uid)}
    ids = [_int(x, "chat") for x in (body.get("chat_ids") or [])]
    ids = [i for i in ids if i in allowed]
    if not ids:
        raise ApiError(400, "Выберите чаты из списка")
    res = await flows.publish_many(aid, ids)
    return {"results": [{"id": cid, "ok": ok, "error": err} for cid, ok, err in res]}


# ---------- действия участников ----------
async def vote(uid: int, p, q, body) -> dict:
    aid, nid = _int(p.get("id")), _int(body.get("nominee_id"), "nominee_id")
    outcome, name = await flows.cast_vote(aid, uid, nid)
    return {"outcome": outcome, "name": name}


async def join(uid: int, p, q, body) -> dict:
    aid = _int(p.get("id"))
    user = await ctx.db.run(lambda c: repo.get_user(c, uid)) or {}
    name = _str(body.get("name"), service.NAME_MAX) or user.get("first_name") or "Участник"
    desc = _str(body.get("description"), service.NDESC_MAX)
    photo = _str(body.get("photo"), 200) or None
    await ctx.db.run(lambda c: service.add_nominee(c, aid, name, desc, photo, user_id=uid, added_by=uid, self_join=True))
    ctx.mark_dirty(aid)
    a = await ctx.db.run(lambda c: repo.get_award(c, aid))
    if a and a["owner_id"] != uid:
        await flows.safe_send(a["owner_id"], f"➕ Новый участник в «{render.esc(a['title'])}»: <b>{render.esc(name)}</b>")
    return {"ok": True}


# ---------- управление ----------
async def add_nominee(uid: int, p, q, body) -> dict:
    aid = _int(p.get("id"))
    await _owned(uid, aid)
    name = _str(body.get("name"), service.NAME_MAX)
    desc = _str(body.get("description"), service.NDESC_MAX)
    photo = _str(body.get("photo"), 200) or None
    nid = await ctx.db.run(lambda c: service.add_nominee(c, aid, name, desc, photo, added_by=uid))
    ctx.mark_dirty(aid)
    return {"id": nid}


async def remove_nominee(uid: int, p, q, body) -> dict:
    aid, nid = _int(p.get("id")), _int(p.get("nid"), "nid")
    await _owned(uid, aid)
    await ctx.db.run(lambda c: service.remove_nominee(c, aid, nid))
    _photo_cache.pop(nid, None)
    ctx.mark_dirty(aid)
    return {"ok": True}


async def finish(uid: int, p, q, body) -> dict:
    aid = _int(p.get("id"))
    await _owned(uid, aid)
    ids = [_int(x, "winner") for x in (body.get("winner_ids") or [])]
    res = await flows.finish_and_announce(aid, ids or None)
    return {"winners": [w["name"] for w in res["winners"]]}


async def cancel(uid: int, p, q, body) -> dict:
    aid = _int(p.get("id"))
    a = await _owned(uid, aid)

    def tx(c):
        if a["status"] == "draft":
            repo.update_award(c, aid, status="cancelled")
        else:
            service.cancel(c, aid)

    await ctx.db.run(tx)
    ctx.mark_dirty(aid)
    return {"ok": True}


async def edit(uid: int, p, q, body) -> dict:
    aid = _int(p.get("id"))
    a = await _owned(uid, aid)
    title = body.get("title")
    desc = body.get("description")
    extend = _int(body.get("extend_hours") or 0, "extend_hours")
    clear = bool(body.get("clear_deadline"))

    auto = body.get("anti_bot_auto")
    show_owner = body.get("show_owner")
    multi_vote = body.get("multi_vote")
    pin_posts = body.get("pin_posts")
    result_image = body.get("result_image")

    def tx(c):
        if result_image is not None:
            repo.update_award(c, aid, result_image=1 if result_image else 0)
        if pin_posts is not None:
            repo.update_award(c, aid, pin_posts=1 if pin_posts else 0)
        if multi_vote is not None:
            repo.update_award(c, aid, multi_vote=1 if multi_vote else 0)
        if show_owner is not None:
            repo.update_award(c, aid, show_owner=1 if show_owner else 0)
        if auto is not None:
            repo.update_award(c, aid, anti_bot_auto=1 if auto else 0)
        ends = None
        if extend and not clear:
            ends = max(a["ends_at"] or 0, repo.now()) + extend * 3600
        service.edit(c, aid, title=title if title is not None else None,
                     description=desc if desc is not None else None, ends_at=ends, clear_deadline=clear)

    await ctx.db.run(tx)
    ctx.mark_dirty(aid)
    return {"ok": True}


async def suspects(uid: int, p, q, body) -> dict:
    """Отсеять или вернуть подозрительные голоса (решает владелец)."""
    aid = _int(p.get("id"))
    await _owned(uid, aid)
    action = body.get("action")
    if action == "remove":
        n = await ctx.db.run(lambda c: repo.remove_suspects(c, aid))
    elif action == "restore":
        n = await ctx.db.run(lambda c: repo.restore_suspects(c, aid))
    else:
        raise ApiError(400, "Неизвестное действие")
    ctx.mark_dirty(aid)
    return {"changed": n}


async def widget(uid: int, p, q, body) -> dict:
    """Присылает в личку с ботом живой виджет с топом участников (Bot API 10.4)."""
    aid = _int(p.get("id"))
    ok, err = await flows.send_widget(uid, aid)
    if not ok:
        raise ApiError(400, err)
    return {"ok": True}


async def share(uid: int, p, q, body) -> dict:
    aid = _int(p.get("id"))
    await _owned(uid, aid)
    msg_id = await flows.prepare_share(uid, aid)
    return {"message_id": msg_id}


async def export_results(uid: int, p, q, body) -> dict:
    """Присылает организатору картинку итогов и/или CSV в чат с ботом."""
    aid = _int(p.get("id"))
    await _owned(uid, aid)
    kind = body.get("kind") if body.get("kind") in ("img", "csv", "all") else "all"
    await flows.send_export(uid, aid, kind)
    return {"ok": True}


async def to_bot(uid: int, p, q, body) -> dict:
    """Отправляет организатору экран управления в чате с ботом (там есть публикация в группу или канал)."""
    aid = _int(p.get("id"))
    await _owned(uid, aid)
    await flows.send_manage(uid, aid, uid)
    return {"ok": True}


# ---------- фото ----------
async def upload(uid: int, data: bytes) -> dict:
    if not data:
        raise ApiError(400, "Пустой файл")
    if len(data) > MAX_UPLOAD:
        raise ApiError(413, "Файл слишком большой (максимум 6 МБ)")
    try:
        msg = await ctx.bot.send_photo(uid, BufferedInputFile(data, filename="photo.jpg"))
    except Exception as e:  # noqa: BLE001
        log.info("upload failed: %s", e)
        raise ApiError(400, "Не удалось загрузить фото. Сначала нажмите START в чате с ботом.") from None
    file_id = msg.photo[-1].file_id
    try:
        await ctx.bot.delete_message(uid, msg.message_id)
    except Exception:  # noqa: BLE001
        pass
    return {"file_id": file_id}


async def nominee_photo(uid: int, nid: int) -> bytes:
    if nid in _photo_cache:
        return _photo_cache[nid]
    n = await ctx.db.run(lambda c: repo.get_nominee(c, nid))
    if not n or not n["photo"]:
        raise ApiError(404, "Нет фото")
    a = await ctx.db.run(lambda c: repo.get_award(c, n["award_id"]))
    if not a or (a["status"] not in ("active", "finished") and not await _is_owner(uid, a or {"owner_id": 0})):
        raise ApiError(404, "Нет фото")
    try:
        f = await ctx.bot.get_file(n["photo"])
        buf = await ctx.bot.download_file(f.file_path)
        data = buf.read()
    except Exception:  # noqa: BLE001  (чужой или битый file_id)
        raise ApiError(404, "Нет фото") from None
    if len(_photo_cache) > 300:
        _photo_cache.pop(next(iter(_photo_cache)))
    _photo_cache[nid] = data
    return data


async def admin_stats(uid: int, p, q, body) -> dict:
    if not ctx.is_admin(uid):
        raise ApiError(403, "Только для администраторов")
    return await ctx.db.run(repo.stats)


async def by_code(uid: int, p, q, body) -> dict:
    code = str(p.get("code") or "")[:20]
    a = await ctx.db.run(lambda c: repo.get_award_by_code(c, code)) if code.isalnum() else None
    if not a or a["status"] in ("draft", "cancelled") and not await _is_owner(uid, a):
        raise ApiError(404, "Премия не найдена")
    return {"id": a["id"]}


ROUTES = [
    ("GET", "/api/code/{code}", by_code),
    ("GET", "/api/me", get_me),
    ("GET", "/api/profile", profile),
    ("GET", "/api/shop", shop_list),
    ("POST", "/api/shop/buy", shop_buy),
    ("POST", "/api/topup", topup_invoice),
    ("GET", "/api/awards", list_awards),
    ("POST", "/api/awards", create_award),
    ("POST", "/api/reqs/resolve", resolve_req),
    ("GET", "/api/awards/{id}", get_award),
    ("POST", "/api/awards/{id}/invoice", make_invoice),
    ("POST", "/api/awards/{id}/vote", vote),
    ("POST", "/api/awards/{id}/vote_invoice", vote_invoice),
    ("GET", "/api/awards/{id}/live", live),
    ("GET", "/api/chats", my_chats),
    ("POST", "/api/awards/{id}/publish", publish_many),
    ("POST", "/api/awards/{id}/join", join),
    ("POST", "/api/awards/{id}/nominees", add_nominee),
    ("DELETE", "/api/awards/{id}/nominees/{nid}", remove_nominee),
    ("POST", "/api/awards/{id}/finish", finish),
    ("POST", "/api/awards/{id}/cancel", cancel),
    ("POST", "/api/awards/{id}/edit", edit),
    ("POST", "/api/awards/{id}/suspects", suspects),
    ("POST", "/api/awards/{id}/widget", widget),
    ("POST", "/api/awards/{id}/share", share),
    ("POST", "/api/awards/{id}/to_bot", to_bot),
    ("POST", "/api/awards/{id}/export", export_results),
    ("GET", "/api/admin/stats", admin_stats),
]

