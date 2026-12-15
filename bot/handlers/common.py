"""Старт, меню, списки премий, голосование и заявки участников."""
from __future__ import annotations

import logging

from aiogram import BaseMiddleware, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from .. import flows, render, repo, service, texts
from ..ctx import ctx
from ..service import AwardError

log = logging.getLogger("premia.common")
router = Router(name="common")

PAGE = 6
STATUS_ICON = {"draft": "📝", "active": "🟢", "finished": "🏁", "cancelled": "❌"}


class Join(StatesGroup):
    wait = State()


# ---------- middleware: запоминаем пользователей, блокируем забаненных ----------
class UserMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        u = data.get("event_from_user")
        if u and not u.is_bot:
            def touch(c):
                row = repo.upsert_user(c, u.id, u.username, u.first_name, bool(getattr(u, "is_premium", False)))
                return bool(row and row["banned"])
            banned = await ctx.db.run(touch)
            if banned and u.id not in ctx.cfg.admin_ids:
                if isinstance(event, CallbackQuery):
                    await event.answer("Доступ ограничен", show_alert=True)
                return None
        return await handler(event, data)


# ---------- вспомогательное ----------
def welcome_text() -> str:
    price = ctx.cfg.price_stars
    line = texts.PRICE_LINE_PAID.format(price=price) if price else ""
    return texts.WELCOME.format(price_line=line).strip()


def help_text() -> str:
    price = ctx.cfg.price_stars
    step = f"Оплатите запуск ({price} ⭐)." if price else "Добавьте участников и запустите премию."
    docs = f"\n\n📖 Подробная документация: {ctx.cfg.docs_url}" if ctx.cfg.docs_url else ""
    return texts.HELP.format(pay_step=step, bot=ctx.cfg.bot_username) + docs


async def edit_or_send(cb: CallbackQuery, text: str, kb: InlineKeyboardMarkup | None = None) -> None:
    try:
        await cb.message.edit_text(text, reply_markup=kb, link_preview_options=flows.NO_PREVIEW)
    except TelegramBadRequest as e:
        if "not modified" in (e.message or "").lower():
            return
        await cb.message.answer(text, reply_markup=kb, link_preview_options=flows.NO_PREVIEW)


def main_menu() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="🏆 Создать премию", callback_data="new")
    b.button(text="📂 Мои премии", callback_data="my:0")
    b.button(text="🌐 Каталог", callback_data="cat:0")
    b.button(text="👤 Профиль", callback_data="pf:main")
    b.button(text="🎁 Магазин", callback_data="shop:all:0")
    if ctx.cfg.webapp_url:
        b.button(text="📱 Приложение", web_app=WebAppInfo(url=ctx.cfg.webapp_url))
    b.button(text="ℹ️ Помощь", callback_data="help")
    if ctx.cfg.docs_url:
        b.button(text="📖 Документация", url=ctx.cfg.docs_url)
    b.adjust(1, 2, 2, 1)
    return b.as_markup()


async def show_menu(m: Message) -> None:
    await m.answer(welcome_text(), reply_markup=main_menu())


async def show_award(m: Message, aid: int) -> None:
    uid = m.from_user.id
    v = await flows.get_view(aid, uid)
    if not v or (v["award"]["status"] == "draft" and v["award"]["owner_id"] != uid):
        await m.answer("Премия не найдена или ещё не запущена.")
        return
    # в личке с ботом: ОДНО сообщение, пост премии с кнопками голосования и прикреплённым живым виджетом
    if (m.chat.type == "private" and ctx.cfg.card_widget and v["award"]["mode"] == "vote"
            and v["award"]["status"] in ("active", "finished") and v["nominees"]):
        ok, err = await flows.send_widget(uid, aid)
        if ok:
            return
    text, kb = render.render_post(v, ctx.cfg, private=m.chat.type == "private")
    msg = await m.answer(text, reply_markup=kb, link_preview_options=flows.NO_PREVIEW)
    if v["award"]["status"] in ("active", "finished"):
        await ctx.db.run(lambda c: repo.add_post(c, aid, msg.chat.id, msg.message_id))
    if v["award"]["owner_id"] == uid or ctx.is_admin(uid):
        kb2 = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⚙️ Управление премией", callback_data=f"m:{aid}")]])
        await m.answer("Вы организатор этой премии.", reply_markup=kb2)


# ---------- команды ----------
@router.message(CommandStart())
async def cmd_start(m: Message, command: CommandObject, state: FSMContext):
    await state.clear()
    payload = (command.args or "").strip()
    if payload[:2] in ("p_", "e_") and payload[2:].isalnum() and len(payload) <= 20:
        a = await ctx.db.run(lambda c: repo.get_award_by_code(c, payload[2:]))
        if not a:
            await m.answer("Премия не найдена. Возможно, её отменили.")
            return
        if payload[0] == "p":
            return await show_award(m, a["id"])
        payload = f"l_{a['id']}"
    if payload.startswith("a_") and payload[2:].isdigit():
        return await show_award(m, int(payload[2:]))
    if payload.startswith("j_") and payload[2:].isdigit():
        return await begin_join(m, state, int(payload[2:]))
    if payload.startswith("wg_") and payload[3:].isdigit():
        ok, _err = await flows.send_widget(m.from_user.id, int(payload[3:]))
        if not ok:  # виджеты недоступны: показываем обычную карточку с кнопками
            await show_award(m, int(payload[3:]))
        return
    if payload.startswith("pv_"):
        return await show_buy(m, payload)
    if payload.startswith("l_") and payload[2:].isdigit() and ctx.cfg.webapp_url:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text="📺 Смотреть эфир", web_app=WebAppInfo(url=f"{ctx.cfg.webapp_url}/?l={payload[2:]}"))]])
        return await m.answer("📺 Прямой эфир премии:", reply_markup=kb)
    if payload == "new":
        from .create import begin_wizard
        return await begin_wizard(m, state, official=False)
    await show_menu(m)
    from .wallet import send_reply_menu

    await send_reply_menu(m)


@router.message(Command("help"))
async def cmd_help(m: Message):
    await m.answer(help_text())


@router.message(Command("paysupport"))
async def cmd_paysupport(m: Message):
    await m.answer(texts.PAYSUPPORT)


@router.message(Command("app"))
async def cmd_app(m: Message):
    if not ctx.cfg.webapp_url:
        await m.answer("Мини-приложение пока не настроено.")
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📱 Приложение", web_app=WebAppInfo(url=ctx.cfg.webapp_url))]])
    await m.answer("Управляйте премиями в приложении:", reply_markup=kb)


@router.message(Command("cancel"))
async def cmd_cancel(m: Message, state: FSMContext):
    await state.clear()
    from aiogram.types import ReplyKeyboardRemove
    await m.answer("Действие отменено.", reply_markup=ReplyKeyboardRemove())
    await show_menu(m)


@router.callback_query(F.data == "cancel")
async def cb_cancel(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.answer("Отменено")
    await edit_or_send(cb, welcome_text(), main_menu())


@router.callback_query(F.data == "menu")
async def cb_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.answer()
    await edit_or_send(cb, welcome_text(), main_menu())


@router.callback_query(F.data == "help")
async def cb_help(cb: CallbackQuery):
    await cb.answer()
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Меню", callback_data="menu")]])
    await edit_or_send(cb, help_text(), kb)


@router.callback_query(F.data == "noop")
async def cb_noop(cb: CallbackQuery):
    await cb.answer()


# ---------- списки ----------
def _pager(prefix: str, page: int, total: int) -> list[InlineKeyboardButton]:
    row = []
    if page > 0:
        row.append(InlineKeyboardButton(text="◀️", callback_data=f"{prefix}:{page - 1}"))
    if (page + 1) * PAGE < total:
        row.append(InlineKeyboardButton(text="▶️", callback_data=f"{prefix}:{page + 1}"))
    return row


async def render_my(uid: int, page: int, finished: bool = False) -> tuple[str, InlineKeyboardMarkup]:
    def load(c):
        return (repo.awards_by_owner(c, uid, PAGE, page * PAGE, finished), repo.count_awards_by_owner(c, uid, finished),
                0 if finished else repo.count_awards_by_owner(c, uid, True))
    items, total, done = await ctx.db.run(load)
    rows = []
    for a in items:
        votes = f" · {a['total_votes']}🗳" if a["mode"] == "vote" and a["status"] != "draft" else ""
        label = f"{STATUS_ICON.get(a['status'], '')} {a['title'][:32]}{votes}"
        rows.append([InlineKeyboardButton(text=label, callback_data=f"m:{a['id']}")])
    nav = _pager("myf" if finished else "my", page, total)
    if nav:
        rows.append(nav)
    if finished:
        rows.append([InlineKeyboardButton(text="⬅️ Мои премии", callback_data="my:0")])
        return "📁 <b>Завершённые премии</b>" if total else "📁 Завершённых премий пока нет.", InlineKeyboardMarkup(inline_keyboard=rows)
    if done:
        rows.append([InlineKeyboardButton(text=f"📁 Завершённые ({done})", callback_data="myf:0")])
    rows.append([InlineKeyboardButton(text="🏆 Создать премию", callback_data="new")])
    rows.append([InlineKeyboardButton(text="⬅️ Меню", callback_data="menu")])
    if total:
        text = "📂 <b>Мои премии</b>"
    else:
        text = "📂 Идущих премий нет. Создайте новую!" if done else "📂 У вас пока нет премий. Создайте первую!"
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("my"))
async def cmd_my(m: Message):
    text, kb = await render_my(m.from_user.id, 0)
    await m.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("my:"))
async def cb_my(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.answer()
    text, kb = await render_my(cb.from_user.id, int(cb.data.split(":")[1]))
    await edit_or_send(cb, text, kb)


@router.callback_query(F.data.startswith("myf:"))
async def cb_my_finished(cb: CallbackQuery):
    await cb.answer()
    text, kb = await render_my(cb.from_user.id, int(cb.data.split(":")[1]), True)
    await edit_or_send(cb, text, kb)


async def render_catalog(page: int) -> tuple[str, InlineKeyboardMarkup]:
    def load(c):
        return repo.catalog(c, PAGE, page * PAGE), repo.count_catalog(c)
    items, total = await ctx.db.run(load)
    rows = []
    for a in items:
        icon = "👑" if a["official"] else "🏆"
        rows.append([InlineKeyboardButton(text=f"{icon} {a['title'][:34]}", callback_data=f"show:{a['id']}")])
    nav = _pager("cat", page, total)
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="⬅️ Меню", callback_data="menu")])
    text = "🌐 <b>Каталог открытых премий</b>" if total else "🌐 В каталоге пока пусто. Создайте премию и отметьте «Показать в каталоге»."
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("catalog"))
async def cmd_catalog(m: Message):
    text, kb = await render_catalog(0)
    await m.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("cat:"))
async def cb_catalog(cb: CallbackQuery):
    await cb.answer()
    text, kb = await render_catalog(int(cb.data.split(":")[1]))
    await edit_or_send(cb, text, kb)


@router.callback_query(F.data.startswith("show:"))
async def cb_show(cb: CallbackQuery):
    await cb.answer()
    await _show_for(cb, int(cb.data.split(":")[1]))


async def _show_for(cb: CallbackQuery, aid: int) -> None:
    v = await flows.get_view(aid, cb.from_user.id)
    if not v or v["award"]["status"] not in ("active", "finished"):
        await cb.message.answer("Премия не найдена или недоступна.")
        return
    text, kb = render.render_post(v, ctx.cfg)
    msg = await cb.message.answer(text, reply_markup=kb, link_preview_options=flows.NO_PREVIEW)
    await ctx.db.run(lambda c: repo.add_post(c, aid, msg.chat.id, msg.message_id))


# ---------- голосование ----------
@router.callback_query(F.data.startswith("v:"))
async def cb_vote(cb: CallbackQuery):
    try:
        _, aid_s, nid_s = cb.data.split(":")
        aid, nid = int(aid_s), int(nid_s)
    except ValueError:
        await cb.answer()
        return
    uid = cb.from_user.id

    # запоминаем, где лежит пост, чтобы потом его обновлять
    if cb.inline_message_id:
        await ctx.db.run(lambda c: repo.add_post(c, aid, inline_id=cb.inline_message_id))
    elif cb.message and not await ctx.db.run(lambda c: repo.is_widget(c, cb.message.chat.id, cb.message.message_id)):
        await ctx.db.run(lambda c: repo.add_post(c, aid, cb.message.chat.id, cb.message.message_id))

    a0 = await ctx.db.run(lambda c: repo.get_award(c, aid))
    if a0 and a0["vote_price"] and a0["status"] == "active":
        await cb.answer(url=render.start_link(ctx.cfg, f"pv_{aid}_{nid}"))
        return
    try:
        outcome, name = await flows.cast_vote(aid, uid, nid)
    except AwardError as e:
        await cb.answer(str(e), show_alert=True)
        return
    text = {
        "new": f"✅ Голос за «{name}» принят",
        "changed": f"🔄 Голос изменён на «{name}»",
        "same": f"Вы уже голосовали за «{name}»",
    }[outcome]
    await cb.answer(text[:190])


# ---------- виджет с живым топом (Bot API 10.4, личный чат) ----------
@router.callback_query(F.data.startswith("wg:"))
async def cb_widget(cb: CallbackQuery):
    aid = int(cb.data.split(":")[1])
    if not cb.message or cb.message.chat.type != "private":
        await cb.answer(url=render.start_link(ctx.cfg, f"wg_{aid}"))
        return
    ok, err = await flows.send_widget(cb.from_user.id, aid)
    if ok:
        await cb.answer()
    else:
        await cb.answer("Виджет сейчас недоступен, топ участников виден в сообщении", show_alert=True)


# ---------- платные голоса ----------
async def show_buy(m: Message, payload: str) -> None:
    try:
        _, aid_s, nid_s = payload.split("_")
        aid, nid = int(aid_s), int(nid_s)
        a = await flows.check_can_buy(aid, m.from_user.id, nid, 1)
    except (ValueError, AwardError) as e:
        await m.answer(f"⚠️ {e}" if isinstance(e, AwardError) else "Ссылка устарела.")
        return
    n = await ctx.db.run(lambda c: repo.get_nominee(c, nid))
    price = a["vote_price"]
    rows = [[InlineKeyboardButton(text=f"⭐ {q} {'голос' if q == 1 else 'голосов'} - {price * q} ⭐",
                                  callback_data=f"buy:{aid}:{nid}:{q}")]
            for q in (service.PACKS if a.get("multi_vote", 1) else (1,))]
    await m.answer(
        f"💎 <b>Голоса за «{render.esc(n['name'])}»</b>\nПремия: {render.esc(a['title'])}\n"
        f"Один голос стоит {price} ⭐. Сколько купить?",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data.startswith("buy:"))
async def cb_buy(cb: CallbackQuery):
    try:
        _, aid_s, nid_s, q_s = cb.data.split(":")
        aid, nid, qty = int(aid_s), int(nid_s), int(q_s)
        if qty not in service.PACKS:
            raise ValueError
        await flows.send_vote_invoice(cb.from_user.id, aid, nid, qty)
    except AwardError as e:
        await cb.answer(str(e), show_alert=True)
        return
    except ValueError:
        await cb.answer()
        return
    await cb.answer()


# ---------- заявка на участие ----------
async def begin_join(m: Message, state: FSMContext, aid: int) -> None:
    v = await flows.get_view(aid, m.from_user.id)
    if not v or v["award"]["status"] != "active":
        await m.answer("Премия не найдена или уже завершена.")
        return
    if not v["can_join"]:
        await m.answer("К сожалению, приём заявок в эту премию закрыт.")
        return
    if any(n["user_id"] == m.from_user.id for n in v["nominees"]):
        await m.answer("Вы уже участвуете в этой премии 👍")
        return
    await state.set_state(Join.wait)
    await state.update_data(aid=aid)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"👤 Участвовать как «{m.from_user.first_name[:30]}»", callback_data=f"jme:{aid}")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")],
    ])
    await m.answer(
        f"➕ <b>Заявка в премию «{render.esc(v['award']['title'])}»</b>\n\n"
        "Отправьте название участника или своё имя. Можно добавить описание через « | »:\n"
        "<code>Имя | коротко о себе</code>\n"
        "Можно приложить фото: отправьте картинку с подписью в том же формате.\n\n"
        "Или нажмите кнопку ниже, чтобы участвовать под своим именем.",
        reply_markup=kb,
    )


async def _submit_join(uid: int, name: str, desc: str, photo: str | None, aid: int, reply) -> None:
    try:
        await ctx.db.run(lambda c: service.add_nominee(c, aid, name, desc, photo, user_id=uid, added_by=uid, self_join=True))
    except AwardError as e:
        await reply(f"⚠️ {e}")
        return
    ctx.mark_dirty(aid)
    await reply("✅ Вы в списке участников! Удачи 🍀")
    a = await ctx.db.run(lambda c: repo.get_award(c, aid))
    if a and a["owner_id"] != uid:
        await flows.safe_send(a["owner_id"], f"➕ Новый участник в «{render.esc(a['title'])}»: <b>{render.esc(name)}</b>")


@router.callback_query(Join.wait, F.data.startswith("jme:"))
async def cb_join_me(cb: CallbackQuery, state: FSMContext):
    aid = int(cb.data.split(":")[1])
    await cb.answer()
    await state.clear()
    await _submit_join(cb.from_user.id, cb.from_user.first_name or "Участник", "", None, aid, cb.message.answer)


@router.message(Join.wait, F.text, ~F.text.startswith("/"))
async def msg_join_text(m: Message, state: FSMContext):
    aid = (await state.get_data()).get("aid")
    name, desc = service.parse_nominee_line(m.text)
    await state.clear()
    await _submit_join(m.from_user.id, name, desc, None, aid, m.answer)


@router.message(Join.wait, F.photo)
async def msg_join_photo(m: Message, state: FSMContext):
    aid = (await state.get_data()).get("aid")
    name, desc = service.parse_nominee_line(m.caption or m.from_user.first_name or "")
    await state.clear()
    await _submit_join(m.from_user.id, name or (m.from_user.first_name or "Участник"), desc, m.photo[-1].file_id, aid, m.answer)
