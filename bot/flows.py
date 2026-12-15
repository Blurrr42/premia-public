"""Общие действия, которые используют и бот, и мини-приложение."""
from __future__ import annotations

import asyncio
import json
import logging
import re

from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQueryResultArticle,
    InputTextMessageContent,
    LabeledPrice,
    LinkPreviewOptions,
    SwitchInlineQueryChosenChat,
    WebAppInfo,
)

from . import export, render, repo, service, widgets
from . import wstate
from .ctx import ctx
from .service import AwardError

log = logging.getLogger("premia.flows")

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
EFFECT_PARTY = "5046509860389126442"  # эффект конфетти для личных сообщений


# ---------- безопасная отправка ----------
async def safe_send(chat_id: int, text: str, effect: bool = False, **kw):
    """Отправка без падений: если нельзя, возвращает None."""
    kw.setdefault("link_preview_options", NO_PREVIEW)
    for attempt in range(2):
        try:
            if effect and chat_id > 0:
                try:
                    return await ctx.bot.send_message(chat_id, text, message_effect_id=EFFECT_PARTY, **kw)
                except TypeError:
                    pass  # старая версия aiogram без эффектов
                except TelegramBadRequest:
                    pass
            return await ctx.bot.send_message(chat_id, text, **kw)
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except (TelegramForbiddenError, TelegramBadRequest) as e:
            log.info("safe_send(%s) failed: %s", chat_id, e)
            return None
        except Exception:  # noqa: BLE001
            log.exception("safe_send(%s) crashed", chat_id)
            return None
    return None


async def get_view(aid: int, viewer_id: int | None = None):
    return await ctx.db.run(lambda c: service.build_view(c, aid, viewer_id))


async def is_subscribed(chat, user_id: int) -> bool:
    try:
        m = await ctx.bot.get_chat_member(chat, user_id)
    except Exception:  # noqa: BLE001
        return False
    return m.status in ("member", "administrator", "creator", "restricted")


# ---------- голосование (общее для бота и мини-приложения) ----------
MAX_REQS = 5


def parse_chat_ref(text: str) -> str | None:
    """Достаёт username публичного чата или канала из ссылки t.me/name, @name или name."""
    t = (text or "").strip()
    if "/+" in t or "joinchat" in t or t.startswith("+"):
        return None
    t = re.sub(r"^https?://", "", t, flags=re.I)
    t = re.sub(r"^(?:t|telegram)\.me/", "", t, flags=re.I)
    t = t.split("?")[0].split("/")[0].lstrip("@")
    return t if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", t) else None


async def resolve_req(text: str) -> dict:
    """Проверяет ссылку на чат или канал и возвращает {chat_id, title, username}."""
    ref = parse_chat_ref(text)
    if not ref:
        raise AwardError("Нужна публичная ссылка вида t.me/название или @название. "
                         "По закрытым приглашениям бот не может проверить подписку.")
    try:
        chat = await ctx.bot.get_chat("@" + ref)
    except Exception:  # noqa: BLE001
        raise AwardError("Не нашёл такой чат или канал. Проверьте ссылку.") from None
    if chat.type == "private":
        raise AwardError("Это личный аккаунт, а нужен чат или канал.")
    try:
        me = await ctx.bot.me()
        m = await ctx.bot.get_chat_member(chat.id, me.id)
        ok = m.status in ("administrator", "creator", "member")
    except Exception:  # noqa: BLE001
        ok = False
    if not ok:
        raise AwardError("Добавьте бота в этот чат или канал (в канале администратором), иначе он не сможет проверить подписку.")
    return {"chat_id": chat.id, "title": (chat.title or ref)[:64], "username": chat.username or ref}


def clean_reqs(items) -> list[dict]:
    out, seen = [], set()
    for r in items or []:
        try:
            cid = int(r["chat_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if cid in seen:
            continue
        seen.add(cid)
        un = str(r.get("username") or "")[:40]
        out.append({"chat_id": cid, "title": str(r.get("title") or un or cid)[:64],
                    "username": un if re.fullmatch(r"[A-Za-z0-9_]{4,40}", un) else None})
    return out[:MAX_REQS]


def load_saved_reqs(c, uid: int) -> list[dict]:
    import json

    try:
        return clean_reqs(json.loads(repo.get_meta(c, f"reqs:{uid}", "[]") or "[]"))
    except ValueError:
        return []


async def missing_reqs(aid: int, uid: int) -> list[dict]:
    """Условия-подписки, которые пользователь не выполняет. Если бот не смог проверить, не блокируем."""
    reqs = await ctx.db.run(lambda c: repo.reqs(c, aid))
    out = []
    for r in reqs:
        try:
            m = await ctx.bot.get_chat_member(r["chat_id"], uid)
        except Exception:  # noqa: BLE001
            continue
        if m.status not in ("member", "administrator", "creator", "restricted"):
            out.append(r)
        elif m.status == "restricted" and not getattr(m, "is_member", True):
            out.append(r)
    return out


async def _require_sub(a: dict, uid: int) -> None:
    if a["status"] == "active":
        miss = await missing_reqs(a["id"], uid)
        if miss:
            names = ", ".join(f"{r['title'][:28]}" for r in miss[:3])
            raise AwardError(f"Чтобы голосовать, подпишитесь: {names}. Затем повторите.")
    if a["require_chat"] and a["status"] == "active":
        raw = a["require_chat"]
        chat = int(raw) if raw.lstrip("-").isdigit() else raw
        if not await is_subscribed(chat, uid):
            name = ctx.cfg.official_title or "канал организатора"
            raise AwardError(f"Чтобы голосовать, подпишитесь на «{name}» и повторите")


async def _photos_count(uid: int) -> int:
    try:
        r = await ctx.bot.get_user_profile_photos(uid, limit=1)
        return int(r.total_count)
    except Exception:  # noqa: BLE001
        return 1  # не смогли проверить: не считаем подозрительным


async def cast_vote(aid: int, uid: int, nid: int) -> tuple[str, str]:
    """Проверяет подписку и антинакрутку, записывает бесплатный голос и ставит пост на обновление."""
    a = await ctx.db.run(lambda c: repo.get_award(c, aid))
    if not a:
        raise AwardError("Премия не найдена")
    await _require_sub(a, uid)
    risk = 0
    if a["anti_bot"] and a["status"] == "active" and not a["vote_price"]:
        user = await ctx.db.run(lambda c: repo.get_user(c, uid))
        risk = service.risk_score(user, await _photos_count(uid))
    try:
        res = await ctx.db.run(lambda c: service.vote(c, aid, uid, nid, risk))
    finally:
        ctx.mark_dirty(aid)
    if risk >= 2 and a["anti_bot"]:
        try:
            await notify_suspects(aid)
        except Exception:  # noqa: BLE001
            log.exception("notify_suspects failed")
    return res


async def check_can_buy(aid: int, uid: int, nid: int, qty: int = 1) -> dict:
    """Можно ли сейчас купить голос (для счёта и pre_checkout)."""
    def check(c):
        a = service.check_votable(c, aid, nid)
        if not a["vote_price"]:
            raise AwardError("Голоса в этой премии бесплатные")
        service.check_paid_limit(c, a, uid, qty)
        return a

    a = await ctx.db.run(check)
    await _require_sub(a, uid)
    return a


def _vote_invoice_args(a: dict, nid: int, name: str, qty: int) -> dict:
    return dict(
        title=f"Голос: {name}"[:32],
        description=f"{qty} {'голос' if qty == 1 else 'голосов'} за «{name}» в премии «{a['title']}»"[:255],
        payload=f"vote:{a['id']}:{nid}:{qty}",
        currency="XTR",
        prices=[LabeledPrice(label=f"Голоса x{qty}", amount=a["vote_price"] * qty)],
    )


async def send_vote_invoice(chat_id: int, aid: int, nid: int, qty: int) -> None:
    a = await check_can_buy(aid, chat_id, nid, qty)
    n = await ctx.db.run(lambda c: repo.get_nominee(c, nid))
    await ctx.bot.send_invoice(chat_id=chat_id, **_vote_invoice_args(a, nid, n["name"], qty))


async def create_vote_invoice_link(uid: int, aid: int, nid: int, qty: int) -> str:
    if qty not in service.PACKS:
        raise AwardError("Неверный пакет голосов")
    a = await check_can_buy(aid, uid, nid, qty)
    n = await ctx.db.run(lambda c: repo.get_nominee(c, nid))
    return await ctx.bot.create_invoice_link(**_vote_invoice_args(a, nid, n["name"], qty))


# ---------- создание и запуск (общее для бота и мини-приложения) ----------
PREF_KEYS = ("join_open", "hide_results", "public", "anti_bot", "anti_bot_auto", "show_owner", "multi_vote", "pin_posts", "result_image", "tz")


def load_prefs(c, uid: int) -> dict:
    """Настройки последней созданной премии: подставляются как значения по умолчанию в новую."""
    import json

    try:
        raw = json.loads(repo.get_meta(c, f"prefs:{uid}", "{}") or "{}")
    except ValueError:
        return {}
    return {k: raw[k] for k in PREF_KEYS if k in raw}


def save_prefs(c, uid: int, d: dict) -> None:
    import json

    prefs = {k: (int(d.get(k) or 0) if k == "tz" else bool(d.get(k))) for k in PREF_KEYS if k in d}
    if prefs:
        repo.set_meta(c, f"prefs:{uid}", json.dumps(prefs))


async def create_and_launch(uid: int, d: dict) -> tuple[int, str]:
    """Создаёт премию с участниками. Возвращает (id, how): free / credit / pay."""
    is_admin = ctx.is_admin(uid)
    official = bool(d.get("official"))
    if official and (not is_admin or not ctx.cfg.official_chat_id):
        raise AwardError("Официальные премии доступны только администратору при настроенном канале")
    hours = max(0, min(int(d.get("hours") or 0), 24 * 365))
    ends_at = repo.now() + hours * 3600 if hours else None
    if d.get("ends_at"):  # точная дата окончания (unix-время)
        ends_at = int(d["ends_at"])
    require = str(ctx.cfg.official_chat_id) if official else None
    free_admin = official or (ctx.cfg.free_for_admins and is_admin) or ctx.cfg.price_stars == 0

    def tx(c):
        aid = service.create_award(
            c, uid, title=d["title"], description=d.get("description", ""), mode=d.get("mode", "vote"),
            join_open=bool(d.get("join_open")), hide_results=bool(d.get("hide_results")),
            public=bool(d.get("public")), official=official, require_chat=require, ends_at=ends_at,
            is_admin=is_admin, open_limit=ctx.cfg.max_active_per_user,
            vote_price=int(d.get("vote_price") or 0), anti_bot=bool(d.get("anti_bot", True)), anti_bot_auto=bool(d.get("anti_bot_auto", False)),
            show_owner=bool(d.get("show_owner", False)), multi_vote=bool(d.get("multi_vote", True)), pin_posts=bool(d.get("pin_posts", False)), result_image=bool(d.get("result_image", True)), tz=int(d.get("tz", 0) or 0),
        )
        for item in d.get("nominees", []):
            name, desc = item[0], item[1] if len(item) > 1 else ""
            photo = item[2] if len(item) > 2 else None
            service.add_nominee(c, aid, name, desc, photo, added_by=uid)
        reqs = [] if official else clean_reqs(d.get("reqs"))
        repo.set_reqs(c, aid, reqs)
        if not official:
            save_prefs(c, uid, d)
            repo.set_meta(c, f"reqs:{uid}", json.dumps(reqs))
        if free_admin:
            service.activate(c, aid, 0)
            return aid, "free"
        if repo.use_credit(c, uid):
            service.activate(c, aid, 0)
            return aid, "credit"
        return aid, "pay"

    return await ctx.db.run(tx)


# ---------- отправка премии в любой чат из мини-приложения ----------
async def prepare_share(uid: int, aid: int) -> str:
    v = await get_view(aid, uid)
    if not v or v["award"]["status"] not in ("active", "finished"):
        raise AwardError("Премия ещё не запущена")
    a = v["award"]
    text, kb = render.render_post(v, ctx.cfg)
    result = InlineQueryResultArticle(
        id=f"a{aid}",
        title=a["title"][:60],
        input_message_content=InputTextMessageContent(
            message_text=text, parse_mode="HTML", link_preview_options=NO_PREVIEW
        ),
        reply_markup=kb,
    )
    prepared = await ctx.bot.save_prepared_inline_message(
        user_id=uid, result=result, allow_user_chats=True, allow_bot_chats=False,
        allow_group_chats=True, allow_channel_chats=True,
    )
    return prepared.id


# ---------- публикация карточек ----------
async def send_card(chat_id: int, aid: int, viewer_id: int | None = None):
    v = await get_view(aid, viewer_id)
    if not v:
        return None
    text, kb = render.render_post(v, ctx.cfg, private=chat_id > 0)
    msg = await safe_send(chat_id, text, reply_markup=kb)
    if msg:
        await ctx.db.run(lambda c: repo.add_post(c, aid, msg.chat.id, msg.message_id))
    return msg


async def publish_to(chat_id: int, aid: int, pin: bool = False) -> tuple[bool, str]:
    """Публикует пост в группе или канале. Возвращает (успех, сообщение об ошибке)."""
    v = await get_view(aid)
    if not v:
        return False, "Премия не найдена"
    text, kb = render.render_post(v, ctx.cfg)
    try:
        msg = await ctx.bot.send_message(chat_id, text, reply_markup=kb, link_preview_options=NO_PREVIEW)
    except TelegramForbiddenError:
        return False, "У бота нет прав писать в этот чат. Добавьте бота и дайте право публиковать сообщения."
    except TelegramBadRequest as e:
        return False, f"Telegram отказал: {e.message}"
    await ctx.db.run(lambda c: repo.add_post(c, aid, msg.chat.id, msg.message_id))
    if pin or v["award"].get("pin_posts", 0):
        try:
            await ctx.bot.pin_chat_message(chat_id, msg.message_id, disable_notification=True)
            await ctx.db.run(lambda c: repo.set_pinned(c, aid, msg.chat.id, msg.message_id, True))
        except Exception:  # noqa: BLE001
            pass
    return True, ""


# ---------- HTML-виджеты (Bot API 10.4, только личный чат) ----------
def _plain_len(text: str) -> int:
    import html as _h
    import re as _re
    return len(_h.unescape(_re.sub(r"<[^>]+>", "", text)))


def card_parts(v: dict, chat_id: int) -> tuple[str, str | None, InlineKeyboardMarkup]:
    """Подпись и кнопки карточки-виджета: тот же пост с голосованием, что и в чате, плюс виджет с живым топом."""
    text, kb = render.render_post(v, ctx.cfg, private=True)
    rows = []
    for row in kb.inline_keyboard:
        row = [b for b in row if not (b.callback_data or "").startswith("wg:")]  # виджет и так прикреплён
        if row:
            rows.append(row)
    if v["award"]["owner_id"] == chat_id or ctx.is_admin(chat_id):
        rows.append([InlineKeyboardButton(text="⚙️ Управление премией", callback_data=f"m:{v['award']['id']}")])
    if _plain_len(text) <= 1000:
        return text, "HTML", InlineKeyboardMarkup(inline_keyboard=rows)
    return widgets.caption(v, ctx.cfg.widget_top), None, InlineKeyboardMarkup(inline_keyboard=rows)


async def send_widget(chat_id: int, aid: int) -> tuple[bool, str]:
    """Отправляет в личку одно сообщение: пост премии (текст и кнопки голосования) с прикреплённым живым виджетом."""
    from .tg_methods import SendWidget

    if not wstate.available():
        return False, "Виджеты сейчас недоступны"
    v = await get_view(aid, chat_id)
    if not v or v["award"]["status"] not in ("active", "finished"):
        return False, "Премия ещё не запущена"
    # старые карточки этой премии в этом чате убираем, чтобы не копились
    for w in await ctx.db.run(lambda c: repo.widgets_for(c, aid)):
        if w["chat_id"] == chat_id:
            try:
                await ctx.bot.delete_message(chat_id, w["message_id"])
            except Exception:  # noqa: BLE001
                pass
            await ctx.db.run(lambda c, wid=w["id"]: repo.delete_widget(c, wid))
    cap, pm, kb = card_parts(v, chat_id)
    data = widgets.build_data(v, ctx.cfg.widget_top)

    def no_webapp(markup: InlineKeyboardMarkup) -> InlineKeyboardMarkup:
        """Запасной вариант: web_app-кнопки заменяем обычными ссылками (на случай, если Telegram их не принимает в виджетах)."""
        _t, plain = render.render_post(v, ctx.cfg, private=False)
        links = [b for row in plain.inline_keyboard for b in row if getattr(b, "url", None)]
        rows = [[b for b in row if not getattr(b, "web_app", None)] for row in markup.inline_keyboard]
        rows = [r for r in rows if r] + ([links] if links else [])
        return InlineKeyboardMarkup(inline_keyboard=rows)

    attempts = [
        ("полный", dict(caption=cap, parse_mode=pm, reply_markup=kb)),
        ("без web_app кнопок", dict(caption=cap, parse_mode=pm, reply_markup=no_webapp(kb))),
        ("короткая подпись", dict(caption=widgets.caption(v, ctx.cfg.widget_top), parse_mode=None, reply_markup=no_webapp(kb))),
    ]
    msg = None
    last_err = ""
    for name, kw in attempts:
        try:
            msg = await ctx.bot(SendWidget(chat_id=chat_id, html=widgets.HTML, chat_data=data, **kw))
            if name != "полный":
                log.warning("sendWidget прошёл только в варианте «%s»; ошибка полного: %s", name, attempts and last_err)
            break
        except (TelegramBadRequest, TelegramForbiddenError) as e:
            last_err = str(e)
            log.warning("sendWidget (%s) отклонён: %s", name, e)
            if wstate.is_not_allowed(last_err):  # Telegram не разрешает виджеты этому боту: отключаем на время
                wstate.mark_unavailable()
                return False, "Виджеты сейчас недоступны"
            if isinstance(e, TelegramForbiddenError):
                break
        except Exception as e:  # noqa: BLE001
            log.exception("sendWidget crashed")
            return False, f"Не удалось отправить виджет: {e}"
    if msg is None:
        return False, last_err or "Виджеты пока недоступны: обновите Telegram и проверьте, что вы написали боту /start"
    wstate.mark_ok()
    await ctx.db.run(lambda c: repo.add_widget(c, aid, chat_id, msg.message_id))
    return True, ""


async def refresh_widgets(aid: int, v: dict) -> None:
    """Обновляет состояние виджетов (HTML не пересылается), подпись и кнопки карточек."""
    rows = await ctx.db.run(lambda c: repo.widgets_for(c, aid))
    if not rows:
        return
    from .tg_methods import EditMessageWidgetData

    data = widgets.build_data(v, ctx.cfg.widget_top)
    for w in rows:
        try:
            await ctx.bot(EditMessageWidgetData(chat_id=w["chat_id"], message_id=w["message_id"], chat_data=data))
            cap, pm, kb = card_parts(v, w["chat_id"])
            try:
                await ctx.bot.edit_message_caption(
                    chat_id=w["chat_id"], message_id=w["message_id"], caption=cap, parse_mode=pm, reply_markup=kb,
                )
            except TelegramBadRequest as e:
                if "not modified" not in (e.message or "").lower():
                    log.warning("edit caption of widget failed: %s", e)
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except TelegramForbiddenError:
            await ctx.db.run(lambda c, wid=w["id"]: repo.delete_widget(c, wid))
        except TelegramBadRequest as e:
            msg = (e.message or "").lower()
            if "not modified" in msg:
                continue
            if "not found" in msg or "can't be edited" in msg or "chat not found" in msg:
                await ctx.db.run(lambda c, wid=w["id"]: repo.delete_widget(c, wid))
            else:
                log.warning("editMessageWidgetData failed for award %s: %s", aid, e)
        except Exception:  # noqa: BLE001
            log.exception("refresh_widgets(%s) crashed", aid)
        await asyncio.sleep(0.05)


# ---------- подозрительные голоса: уведомление владельца ----------
def suspects_markup(aid: int, auto: bool) -> InlineKeyboardMarkup:
    rows = []
    if not auto:
        rows.append([InlineKeyboardButton(text="🛡 Отсеять подозрительные", callback_data=f"ab:{aid}:rm")])
    rows.append([
        InlineKeyboardButton(text="✅ Оставить, это люди", callback_data=f"ab:{aid}:ok"),
        InlineKeyboardButton(text="⚙️ Управление", callback_data=f"m:{aid}"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def notify_suspects(aid: int) -> None:
    a = await ctx.db.run(lambda c: repo.get_award(c, aid))
    if not a or not a["anti_bot"]:
        return
    n_susp = await ctx.db.run(lambda c: repo.suspect_count(c, aid))
    n_flag = await ctx.db.run(lambda c: repo.flagged_count(c, aid))
    total = n_susp + (n_flag if a["anti_bot_auto"] else 0)
    if total <= 0 or (a["suspect_notified"] and total < a["suspect_notified"] + 5):
        return
    await ctx.db.run(lambda c: repo.update_award(c, aid, suspect_notified=total))
    title = render.esc(a["title"])
    if a["anti_bot_auto"]:
        text = (f"🛡 В премии «{title}» обнаружена накрутка. Автоматически отсеяно голосов: <b>{n_flag}</b>. "
                "Если среди них были живые люди, их можно вернуть в управлении премией.")
    else:
        text = (f"🛡 В премии «{title}» похоже на накрутку: <b>{n_susp}</b> подозрительных голосов "
                "(серия голосов от пустых аккаунтов за короткое время). Они пока засчитаны. Отсеять их?")
    await safe_send(a["owner_id"], text, reply_markup=suspects_markup(aid, bool(a["anti_bot_auto"])))


# ---------- чаты, куда можно опубликовать ----------
async def user_chats(uid: int) -> list[dict]:
    """Группы и каналы, где состоит бот и где пользователь администратор (или добавил бота)."""
    rows = await ctx.db.run(lambda c: repo.active_chats(c, 60))
    out = []
    for ch in rows:
        ok = ch["added_by"] == uid
        if not ok:
            try:
                m = await ctx.bot.get_chat_member(ch["chat_id"], uid)
                ok = m.status in ("creator", "administrator")
            except Exception:  # noqa: BLE001
                ok = False
        if ok:
            out.append(ch)
    return out


async def publish_many(aid: int, chat_ids: list[int]) -> list[tuple[int, bool, str]]:
    res = []
    for cid in chat_ids:
        ok, err = await publish_to(cid, aid)
        if not ok and "нет прав" in err:
            await ctx.db.run(lambda c, x=cid: repo.deactivate_chat(c, x))
        res.append((cid, ok, err))
        await asyncio.sleep(0.1)
    return res


# ---------- экран управления ----------
def manage_markup(v: dict) -> InlineKeyboardMarkup:
    a = v["award"]
    aid = a["id"]
    rows: list[list[InlineKeyboardButton]] = []
    if a["status"] == "draft":
        rows.append([InlineKeyboardButton(text=f"⭐ Оплатить {ctx.cfg.price_stars} ⭐ и запустить", callback_data=f"pay:{aid}")])
        rows.append([InlineKeyboardButton(text="🗑 Удалить черновик", callback_data=f"del:{aid}")])
        rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="my:0")])
        return InlineKeyboardMarkup(inline_keyboard=rows)
    if a["status"] == "active":
        rows.append([
            InlineKeyboardButton(text="➕ Участник", callback_data=f"add:{aid}"),
            InlineKeyboardButton(text="➖ Участник", callback_data=f"rm:{aid}"),
        ])
        if a["mode"] == "judge":
            rows.append([InlineKeyboardButton(text="🏆 Выбрать победителя", callback_data=f"pw:{aid}")])
        else:
            rows.append([InlineKeyboardButton(text="🏁 Завершить сейчас", callback_data=f"fin:{aid}")])
        rows.append([
            InlineKeyboardButton(
                text="📤 Отправить в чат",
                switch_inline_query_chosen_chat=SwitchInlineQueryChosenChat(
                    query=a["code"], allow_user_chats=True, allow_bot_chats=False,
                    allow_group_chats=True, allow_channel_chats=False,
                ),
            ),
            InlineKeyboardButton(text="📣 Выбрать чат", callback_data=f"pub:{aid}"),
        ])
        rows.append([InlineKeyboardButton(text="📣 В несколько чатов сразу", callback_data=f"mc:{aid}")])
        if a["mode"] == "vote" and wstate.available():
            rows.append([InlineKeyboardButton(text=f"📊 Живой топ-{ctx.cfg.widget_top} (виджет)", callback_data=f"wg:{aid}")])
        if a["mode"] == "vote" and a["anti_bot"] and not a["vote_price"]:
            if v.get("suspects"):
                rows.append([InlineKeyboardButton(text=f"🛡 Отсеять подозрительные ({v['suspects']})", callback_data=f"ab:{aid}:rm")])
            if v.get("flagged"):
                rows.append([InlineKeyboardButton(text=f"↩️ Вернуть отсеянные ({v['flagged']})", callback_data=f"ab:{aid}:ok")])
            auto = "вкл" if a["anti_bot_auto"] else "выкл"
            rows.append([InlineKeyboardButton(text=f"🤖 Автоотсев ботов: {auto}", callback_data=f"aba:{aid}")])
        rows.append([
            InlineKeyboardButton(text="✏️ Изменить", callback_data=f"ed:{aid}"),
            InlineKeyboardButton(text="🗑 Отменить", callback_data=f"del:{aid}"),
        ])
    else:
        rows.append([InlineKeyboardButton(text="📣 Опубликовать итоги", callback_data=f"pub:{aid}")])
    if a["status"] in ("active", "finished") and not v.get("hidden"):
        rows.append([
            InlineKeyboardButton(text="🖼 Картинка итогов", callback_data=f"ex:{aid}:img"),
            InlineKeyboardButton(text="📄 Таблица CSV", callback_data=f"ex:{aid}:csv"),
        ])
    if ctx.cfg.webapp_url:
        rows.append([
            InlineKeyboardButton(text="📱 В приложении", web_app=WebAppInfo(url=f"{ctx.cfg.webapp_url}/?a={aid}")),
            InlineKeyboardButton(text="📺 Эфир", web_app=WebAppInfo(url=f"{ctx.cfg.webapp_url}/?l={aid}")),
        ])
    rows.append([
        InlineKeyboardButton(text="🔄 Обновить", callback_data=f"m:{aid}"),
        InlineKeyboardButton(text="⬅️ Мои премии", callback_data="my:0"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def manage_text(v: dict) -> str:
    text, _ = render.render_post(v, ctx.cfg)
    a = v["award"]
    link = render.start_link(ctx.cfg, f"a_{a['id']}")
    extra = f"\n\n⚙️ <b>Управление премией №{a['id']}</b>"
    if a["status"] == "active":
        extra += f"\nСсылка для участников: {link}"
        extra += f"\n🔑 Код для inline: <code>@{ctx.cfg.bot_username} {a['code']}</code>"
        extra += "\nНапишите это в любом чате, чтобы быстро вставить премию."
    if v.get("suspects"):
        extra += f"\n🛡 Подозрительных голосов (засчитаны): {v['suspects']}. Нажмите «Отсеять», чтобы убрать их."
    if v.get("flagged"):
        extra += f"\n🛡 Отсеяно голосов: {v['flagged']}"
    return text + extra


async def _export_photos(v: dict) -> dict:
    """Скачивает фото первых участников для аватарок на картинке итогов (без фото ничего не ломается)."""
    out = {}
    for n in export.ranked(v)[:6]:
        if not n.get("photo"):
            continue
        try:
            f = await asyncio.wait_for(ctx.bot.get_file(n["photo"]), 10)
            buf = await asyncio.wait_for(ctx.bot.download_file(f.file_path), 15)
            out[n["id"]] = buf.read() if hasattr(buf, "read") else bytes(buf)
        except Exception as e:  # noqa: BLE001
            log.info("export photo %s: %s", n["id"], e)
    return out


async def send_export(chat_id: int, aid: int, kind: str) -> None:
    """Отправляет организатору картинку с итогами и/или таблицу CSV (kind: img, csv, all)."""
    from aiogram.types import BufferedInputFile

    v = await get_view(aid, chat_id)
    if not v:
        raise AwardError("Премия не найдена")
    export.check_exportable(v)
    a = v["award"]
    name = export.safe_name(a["title"], aid)
    try:
        if kind in ("img", "all"):
            try:
                photos = await _export_photos(v)
                png = await asyncio.to_thread(export.build_png, v, photos, ctx.cfg.bot_username)
            except ImportError:
                if kind == "img":
                    raise AwardError("Картинки пока недоступны на сервере, воспользуйтесь таблицей CSV.") from None
            else:
                await ctx.bot.send_photo(chat_id, BufferedInputFile(png, filename=f"{name}.png"),
                                         caption=f"🏆 {a['title']}\nГотово для репоста в сторис или канал.")
        if kind in ("csv", "all"):
            data = await asyncio.to_thread(export.build_csv, v)
            await ctx.bot.send_document(chat_id, BufferedInputFile(data, filename=f"{name}.csv"),
                                        caption="📄 Результаты премии. Открывается в Excel и Google Таблицах.")
    except (TelegramForbiddenError, TelegramBadRequest):
        raise AwardError("Не получилось отправить файл. Откройте чат с ботом и нажмите START.") from None


async def send_manage(chat_id: int, aid: int, viewer_id: int | None = None):
    v = await get_view(aid, viewer_id or chat_id)
    if not v:
        return None
    return await safe_send(chat_id, manage_text(v), reply_markup=manage_markup(v))


# ---------- оплата и запуск ----------
async def send_invoice(chat_id: int, aid: int, title: str) -> None:
    await ctx.bot.send_invoice(
        chat_id=chat_id,
        title="Создание премии",
        description=f"Запуск премии «{title}»"[:255],
        payload=f"award:{aid}",
        currency="XTR",
        prices=[LabeledPrice(label="Запуск премии", amount=ctx.cfg.price_stars)],
    )


async def create_invoice_link(aid: int, title: str) -> str:
    return await ctx.bot.create_invoice_link(
        title="Создание премии",
        description=f"Запуск премии «{title}»"[:255],
        payload=f"award:{aid}",
        currency="XTR",
        prices=[LabeledPrice(label="Запуск премии", amount=ctx.cfg.price_stars)],
    )


async def after_activation(aid: int) -> None:
    """Сообщить организатору и, если премия официальная, опубликовать в канале."""
    v = await get_view(aid)
    if not v:
        return
    a = v["award"]
    await safe_send(a["owner_id"], "🎉 <b>Премия запущена!</b> Теперь отправьте её в чаты и каналы.")
    await send_manage(a["owner_id"], aid)
    if a["official"] and ctx.cfg.official_chat_id:
        ok, err = await publish_to(ctx.cfg.official_chat_id, aid, pin=True)
        if not ok:
            await safe_send(a["owner_id"], f"⚠️ Не удалось опубликовать в официальном канале: {err}")


# ---------- завершение и объявление ----------
async def finish_and_announce(aid: int, winner_ids: list[int] | None = None) -> dict:
    res = await ctx.db.run(lambda c: service.finish(c, aid, winner_ids))
    ctx.mark_dirty(aid)
    await announce(res)
    return res


async def _tag(w: dict) -> str:
    """Имя победителя с @username (или ссылкой на профиль, если username нет)."""
    name = f"<b>{render.esc(w['name'])}</b>"
    uid = w.get("user_id")
    if not uid:
        return name
    u = await ctx.db.run(lambda c: repo.get_user(c, uid)) or {}
    if u.get("username"):
        return f"{name} (@{render.esc(u['username'])})"
    return f'<a href="tg://user?id={uid}">{name}</a>'


async def announce(res: dict) -> None:
    a, winners = res["award"], res["winners"]
    title = render.esc(a["title"])
    if winners:
        tags = [await _tag(w) for w in winners]
        names = ", ".join(f"<b>{render.esc(w['name'])}</b>" for w in winners)
        head = "🥇 Победитель" if len(winners) == 1 else "🥇 Победители (ничья)"
        body = f"{head}: {names}"
        owner_body = f"{head}: " + ", ".join(tags)
    else:
        body = owner_body = "Победитель не определён: никто не проголосовал."
    text = f"🏁 <b>Премия «{title}» завершена!</b>\n\n{body}"
    pay = res.get("payout")
    pay_line = (f"\n\n💰 На ваш счёт зачислено <b>{pay['stars']} ⭐</b> за платные голоса. Баланс: <b>{pay['balance']} ⭐</b>.\n"
                "Потратить на подарки: /shop") if pay else ""
    await safe_send(a["owner_id"], f"🏁 <b>Ваша премия «{title}» завершена!</b>\n\n{owner_body}{pay_line}", effect=bool(winners))
    for w in winners:
        uid = w.get("user_id")
        if uid and uid != a["owner_id"]:
            await safe_send(
                uid,
                f"🎉 <b>Поздравляем!</b> Вы победили в премии «{title}» 🏆",
                effect=True,
            )
    posts = await ctx.db.run(lambda c: repo.posts(c, a["id"]))
    image = await _result_image(a["id"]) if a.get("result_image", 1) else None
    caption = f"{text}\n\n{('@' + ctx.cfg.bot_username) if ctx.cfg.bot_username else ''}".strip()
    for p in posts:
        # отвечаем итогом в группах и каналах (не в личных чатах): картинкой с подписью, а если нельзя, текстом
        if p["chat_id"] and p["chat_id"] < 0:
            if not (image and await _send_result_photo(p["chat_id"], image, a, caption, reply_parameters=_reply(p["message_id"]))):
                await safe_send(p["chat_id"], text, reply_parameters=_reply(p["message_id"]))
            await asyncio.sleep(0.05)
    if image:
        await _send_result_photo(a["owner_id"], image, a, "🖼 Картинка итогов: можно репостнуть в сторис или канал.")
        await _replace_widgets_with_image(a, image, caption)


async def _result_image(aid: int) -> bytes | None:
    """Картинка итогов для завершённой премии, None если не получилось (тогда бот пишет обычным текстом)."""
    try:
        v = await get_view(aid)
        photos = await _export_photos(v)
        return await asyncio.to_thread(export.build_png, v, photos, ctx.cfg.bot_username)
    except Exception as e:  # noqa: BLE001
        log.info("result image for %s skipped: %s", aid, e)
        return None


async def _send_result_photo(chat_id: int, png: bytes, a: dict, caption: str, **kw) -> bool:
    from aiogram.types import BufferedInputFile

    for _ in range(2):
        try:
            await ctx.bot.send_photo(chat_id, BufferedInputFile(png, filename=f"{export.safe_name(a['title'], a['id'])}.png"),
                                     caption=caption[:1024], **kw)
            return True
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except (TelegramForbiddenError, TelegramBadRequest) as e:
            log.info("result photo to %s failed: %s", chat_id, e)
            return False
        except Exception:  # noqa: BLE001
            log.exception("result photo to %s crashed", chat_id)
            return False
    return False


async def _replace_widgets_with_image(a: dict, png: bytes, caption: str) -> None:
    """Когда Telegram разрешит виджеты в постах: по окончании премии виджет заменяется картинкой итогов.
    Сейчас затрагивает только карточки с виджетом, которые удалось создать; ошибки игнорируются."""
    from aiogram.types import BufferedInputFile, InputMediaPhoto

    for w in await ctx.db.run(lambda c: repo.widgets_for(c, a["id"])):
        try:
            await ctx.bot.edit_message_media(
                chat_id=w["chat_id"], message_id=w["message_id"],
                media=InputMediaPhoto(media=BufferedInputFile(png, filename="result.png"), caption=caption[:1024], parse_mode="HTML"),
            )
        except Exception as e:  # noqa: BLE001
            log.info("widget %s not replaced by image: %s", w["id"], e)


def _reply(message_id: int):
    from aiogram.types import ReplyParameters

    return ReplyParameters(message_id=message_id, allow_sending_without_reply=True)


# ---------- обновление всех постов ----------
async def unpin_posts(aid: int, posts: list[dict]) -> None:
    """Когда премия закончилась или отменена, бот сам откреплять свои закреплённые посты."""
    for p in posts:
        if not p.get("pinned") or not p.get("chat_id"):
            continue
        try:
            await ctx.bot.unpin_chat_message(chat_id=p["chat_id"], message_id=p["message_id"])
        except Exception as e:  # noqa: BLE001
            log.info("unpin %s/%s: %s", p["chat_id"], p["message_id"], e)
        await ctx.db.run(lambda c, p=p: repo.set_pinned(c, aid, p["chat_id"], p["message_id"], False))


async def refresh_award(aid: int) -> None:
    v = await get_view(aid)
    if not v:
        return
    text, kb = render.render_post(v, ctx.cfg)
    _, kb_private = render.render_post(v, ctx.cfg, private=True)
    posts = await ctx.db.run(lambda c: repo.posts(c, aid))
    await refresh_widgets(aid, v)
    if v["award"]["status"] in ("finished", "cancelled"):
        await unpin_posts(aid, posts)
    for p in posts:
        try:
            await ctx.bot.edit_message_text(
                text=text,
                chat_id=p["chat_id"],
                message_id=p["message_id"],
                inline_message_id=p["inline_id"],
                reply_markup=kb_private if (p["chat_id"] or 0) > 0 else kb,
                link_preview_options=NO_PREVIEW,
            )
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
        except TelegramForbiddenError:
            await ctx.db.run(lambda c, pid=p["id"]: repo.delete_post(c, pid))
        except TelegramBadRequest as e:
            msg = (e.message or "").lower()
            if "not modified" in msg:
                pass
            elif "not found" in msg or "can't be edited" in msg or "chat not found" in msg:
                await ctx.db.run(lambda c, pid=p["id"]: repo.delete_post(c, pid))
            else:
                log.warning("edit failed for award %s: %s", aid, e)
        except Exception:  # noqa: BLE001
            log.exception("refresh_award(%s) crashed", aid)
        await asyncio.sleep(0.05)
