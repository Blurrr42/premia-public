"""Управление премией: участники, победитель, завершение, публикация, правки, удаление."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    KeyboardButtonRequestChat,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from .. import flows, render, repo, service
from ..ctx import ctx
from ..service import AwardError
from .common import edit_or_send

log = logging.getLogger("premia.manage")
router = Router(name="manage")


class Manage(StatesGroup):
    add = State()
    edit_title = State()
    edit_desc = State()
    publish = State()


async def load_owned(cb: CallbackQuery, aid: int):
    """Возвращает премию, если пользователь её организатор (или админ бота)."""
    a = await ctx.db.run(lambda c: repo.get_award(c, aid))
    if not a:
        await cb.answer("Премия не найдена", show_alert=True)
        return None
    if a["owner_id"] != cb.from_user.id and not ctx.is_admin(cb.from_user.id):
        await cb.answer("Это не ваша премия", show_alert=True)
        return None
    return a


def back_kb(aid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ К управлению", callback_data=f"m:{aid}")]])


async def show_manage(cb: CallbackQuery, aid: int) -> None:
    v = await flows.get_view(aid, cb.from_user.id)
    if not v:
        return
    await edit_or_send(cb, flows.manage_text(v), flows.manage_markup(v))


@router.callback_query(F.data.startswith("m:"))
async def cb_manage(cb: CallbackQuery, state: FSMContext):
    aid = int(cb.data.split(":")[1])
    if not await load_owned(cb, aid):
        return
    await state.clear()
    await cb.answer()
    await show_manage(cb, aid)


# ---------- экспорт результатов ----------
@router.callback_query(F.data.startswith("ex:"))
async def cb_export(cb: CallbackQuery):
    _, aid, kind = cb.data.split(":")
    if kind not in ("img", "csv") or not await load_owned(cb, int(aid)):
        return
    try:
        await flows.send_export(cb.from_user.id, int(aid), kind)
    except AwardError as e:
        await cb.answer(str(e), show_alert=True)
        return
    await cb.answer("Отправил ✅")


# ---------- добавление участников ----------
@router.callback_query(F.data.startswith("add:"))
async def cb_add(cb: CallbackQuery, state: FSMContext):
    aid = int(cb.data.split(":")[1])
    if not await load_owned(cb, aid):
        return
    await cb.answer()
    await state.set_state(Manage.add)
    await state.update_data(aid=aid)
    await edit_or_send(
        cb,
        "➕ <b>Добавление участников</b>\n\nОтправьте имя (можно несколькими строками). "
        "Описание добавьте через « | ». Чтобы добавить фото, отправьте картинку с подписью "
        "<code>Имя | описание</code>.\n\nКогда закончите, нажмите «К управлению».",
        back_kb(aid),
    )


@router.message(Manage.add, F.photo)
async def msg_add_photo(m: Message, state: FSMContext):
    aid = (await state.get_data())["aid"]
    name, desc = service.parse_nominee_line(m.caption or "")
    if not name:
        await m.answer("Добавьте подпись с именем участника и отправьте фото ещё раз.")
        return
    try:
        await ctx.db.run(lambda c: service.add_nominee(c, aid, name, desc, m.photo[-1].file_id, added_by=m.from_user.id))
    except AwardError as e:
        await m.answer(f"⚠️ {e}")
        return
    ctx.mark_dirty(aid)
    await m.answer(f"✅ Добавлен: {render.esc(name)}. Можно отправить ещё.", reply_markup=back_kb(aid))


@router.message(Manage.add, F.text, ~F.text.startswith("/"))
async def msg_add_text(m: Message, state: FSMContext):
    aid = (await state.get_data())["aid"]
    added, errors = 0, []
    for line in m.text.splitlines():
        name, desc = service.parse_nominee_line(line)
        if not name:
            continue
        try:
            await ctx.db.run(lambda c, n=name, d=desc: service.add_nominee(c, aid, n, d, added_by=m.from_user.id))
            added += 1
        except AwardError as e:
            errors.append(str(e))
            break
    ctx.mark_dirty(aid)
    text = f"✅ Добавлено: {added}."
    if errors:
        text += f"\n⚠️ {errors[0]}"
    await m.answer(text, reply_markup=back_kb(aid))


# ---------- удаление участников ----------
@router.callback_query(F.data.startswith("rm:"))
async def cb_rm(cb: CallbackQuery):
    aid = int(cb.data.split(":")[1])
    if not await load_owned(cb, aid):
        return
    noms = await ctx.db.run(lambda c: repo.nominees(c, aid))
    await cb.answer()
    b = InlineKeyboardBuilder()
    for n in noms:
        b.button(text=f"❌ {n['name'][:35]}", callback_data=f"rmc:{aid}:{n['id']}")
    b.button(text="⬅️ К управлению", callback_data=f"m:{aid}")
    b.adjust(1)
    await edit_or_send(cb, "Кого убрать из участников? Голоса за него тоже удалятся.", b.as_markup())


@router.callback_query(F.data.startswith("rmc:"))
async def cb_rm_confirm(cb: CallbackQuery):
    _, aid_s, nid_s = cb.data.split(":")
    aid, nid = int(aid_s), int(nid_s)
    if not await load_owned(cb, aid):
        return
    try:
        await ctx.db.run(lambda c: service.remove_nominee(c, aid, nid))
    except AwardError as e:
        await cb.answer(str(e), show_alert=True)
        return
    ctx.mark_dirty(aid)
    await cb.answer("Участник удалён")
    await show_manage(cb, aid)


# ---------- выбор победителя (судья) ----------
@router.callback_query(F.data.startswith("pw:"))
async def cb_pick_winner(cb: CallbackQuery):
    aid = int(cb.data.split(":")[1])
    if not await load_owned(cb, aid):
        return
    noms = await ctx.db.run(lambda c: repo.nominees(c, aid))
    if not noms:
        await cb.answer("Сначала добавьте участников", show_alert=True)
        return
    await cb.answer()
    b = InlineKeyboardBuilder()
    for n in noms:
        b.button(text=f"🏆 {n['name'][:35]}", callback_data=f"pwc:{aid}:{n['id']}")
    b.button(text="⬅️ К управлению", callback_data=f"m:{aid}")
    b.adjust(1)
    await edit_or_send(cb, "⚖️ Кто победил? Выберите участника:", b.as_markup())


@router.callback_query(F.data.startswith("pwc:"))
async def cb_pick_confirm(cb: CallbackQuery):
    _, aid_s, nid_s = cb.data.split(":")
    aid, nid = int(aid_s), int(nid_s)
    if not await load_owned(cb, aid):
        return
    n = await ctx.db.run(lambda c: repo.get_nominee(c, nid))
    if not n or n["award_id"] != aid:
        await cb.answer("Участник не найден", show_alert=True)
        return
    await cb.answer()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Да, объявить", callback_data=f"pwy:{aid}:{nid}")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data=f"pw:{aid}")],
    ])
    await edit_or_send(cb, f"Объявить победителем <b>{render.esc(n['name'])}</b>? Это нельзя отменить.", kb)


@router.callback_query(F.data.startswith("pwy:"))
async def cb_pick_do(cb: CallbackQuery):
    _, aid_s, nid_s = cb.data.split(":")
    aid, nid = int(aid_s), int(nid_s)
    if not await load_owned(cb, aid):
        return
    try:
        await flows.finish_and_announce(aid, [nid])
    except AwardError as e:
        await cb.answer(str(e), show_alert=True)
        return
    await cb.answer("Победитель объявлен 🏆")
    await show_manage(cb, aid)


# ---------- завершение ----------
@router.callback_query(F.data.startswith("fin:"))
async def cb_finish(cb: CallbackQuery):
    aid = int(cb.data.split(":")[1])
    if not await load_owned(cb, aid):
        return
    await cb.answer()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏁 Да, завершить", callback_data=f"fiy:{aid}")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data=f"m:{aid}")],
    ])
    await edit_or_send(cb, "Завершить премию сейчас? Победитель определится по текущим голосам.", kb)


@router.callback_query(F.data.startswith("fiy:"))
async def cb_finish_do(cb: CallbackQuery):
    aid = int(cb.data.split(":")[1])
    if not await load_owned(cb, aid):
        return
    try:
        await flows.finish_and_announce(aid)
    except AwardError as e:
        await cb.answer(str(e), show_alert=True)
        return
    await cb.answer("Премия завершена 🏁")
    await show_manage(cb, aid)


# ---------- удаление / отмена ----------
@router.callback_query(F.data.startswith("del:"))
async def cb_delete(cb: CallbackQuery):
    aid = int(cb.data.split(":")[1])
    if not await load_owned(cb, aid):
        return
    await cb.answer()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑 Да, отменить премию", callback_data=f"dly:{aid}")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data=f"m:{aid}")],
    ])
    await edit_or_send(cb, "Отменить премию? Посты в чатах покажут, что премия отменена. Оплата не возвращается.", kb)


@router.callback_query(F.data.startswith("dly:"))
async def cb_delete_do(cb: CallbackQuery):
    aid = int(cb.data.split(":")[1])
    a = await load_owned(cb, aid)
    if not a:
        return

    def tx(c):
        if a["status"] == "draft":
            repo.update_award(c, aid, status="cancelled")
        else:
            service.cancel(c, aid)

    try:
        await ctx.db.run(tx)
    except AwardError as e:
        await cb.answer(str(e), show_alert=True)
        return
    ctx.mark_dirty(aid)
    await cb.answer("Премия отменена")
    await edit_or_send(cb, "❌ Премия отменена.", InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📂 Мои премии", callback_data="my:0")]]))


# ---------- публикация в группе или канале ----------
def picker_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="👥 Выбрать группу", request_chat=KeyboardButtonRequestChat(
                    request_id=1, chat_is_channel=False, bot_is_member=True)),
                KeyboardButton(text="📣 Выбрать канал", request_chat=KeyboardButtonRequestChat(
                    request_id=2, chat_is_channel=True, bot_is_member=True)),
            ],
            [KeyboardButton(text="Отмена")],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


@router.callback_query(F.data.startswith("pub:"))
async def cb_publish(cb: CallbackQuery, state: FSMContext):
    aid = int(cb.data.split(":")[1])
    if not await load_owned(cb, aid):
        return
    await cb.answer()
    await state.set_state(Manage.publish)
    await state.update_data(aid=aid)
    await cb.message.answer(
        "📣 Выберите группу или канал кнопкой ниже. Бот должен быть добавлен в чат, "
        "а в канале - ещё и администратором с правом публиковать сообщения.\n\n"
        "В личные чаты и в группы без бота премию можно отправить кнопкой «Отправить в чат».",
        reply_markup=picker_kb(),
    )


@router.message(Manage.publish, F.chat_shared)
async def msg_chat_shared(m: Message, state: FSMContext):
    aid = (await state.get_data()).get("aid")
    await state.clear()
    chat_id = m.chat_shared.chat_id
    ok, err = await flows.publish_to(chat_id, aid)
    if ok:
        await m.answer("✅ Премия опубликована!", reply_markup=ReplyKeyboardRemove())
    else:
        await m.answer(f"⚠️ Не получилось опубликовать.\n{err}", reply_markup=ReplyKeyboardRemove())


@router.message(Manage.publish, F.text == "Отмена")
async def msg_publish_cancel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Отменено.", reply_markup=ReplyKeyboardRemove())


# ---------- антинакрутка: отсев подозрительных голосов ----------
@router.callback_query(F.data.startswith("ab:"))
async def cb_antibot(cb: CallbackQuery):
    _, aid_s, action = cb.data.split(":")
    aid = int(aid_s)
    if not await load_owned(cb, aid):
        return
    if action == "rm":
        n = await ctx.db.run(lambda c: repo.remove_suspects(c, aid))
        await cb.answer(f"Отсеяно голосов: {n}", show_alert=True)
    else:
        n = await ctx.db.run(lambda c: repo.restore_suspects(c, aid))
        await cb.answer(f"Возвращено голосов: {n}. Они больше не помечаются подозрительными.", show_alert=True)
    ctx.mark_dirty(aid)
    await show_manage(cb, aid)


@router.callback_query(F.data.startswith("aba:"))
async def cb_antibot_auto(cb: CallbackQuery):
    aid = int(cb.data.split(":")[1])
    a = await load_owned(cb, aid)
    if not a:
        return
    new = 0 if a["anti_bot_auto"] else 1
    await ctx.db.run(lambda c: repo.update_award(c, aid, anti_bot_auto=new))
    await cb.answer("Автоотсев включён: подозрительные голоса не будут засчитываться" if new
                    else "Автоотсев выключен: бот только предупредит вас", show_alert=True)
    await show_manage(cb, aid)


# ---------- публикация сразу в несколько чатов ----------
def multi_kb(aid: int, chats: list, sel: list) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for cid, title, kind in chats:
        mark = "✅" if cid in sel else "⬜"
        icon = "📣" if kind == "channel" else "👥"
        b.button(text=f"{mark} {icon} {title[:34]}", callback_data=f"mct:{aid}:{cid}")
    b.button(text="Выбрать все", callback_data=f"mca:{aid}")
    b.button(text=f"🚀 Опубликовать ({len(sel)})", callback_data=f"mcg:{aid}")
    b.button(text="⬅️ К управлению", callback_data=f"m:{aid}")
    b.adjust(1)
    return b.as_markup()


@router.callback_query(F.data.startswith("mc:"))
async def cb_multi(cb: CallbackQuery, state: FSMContext):
    aid = int(cb.data.split(":")[1])
    if not await load_owned(cb, aid):
        return
    await cb.answer()
    chats = await flows.user_chats(cb.from_user.id)
    if not chats:
        await edit_or_send(
            cb,
            "Пока нет чатов для публикации.\n\nДобавьте бота в группы и каналы (в канале сделайте его "
            "администратором с правом публиковать сообщения), и они появятся здесь. "
            f"Или вставляйте премию вручную: <code>@{ctx.cfg.bot_username} КОД</code> в любом чате.",
            back_kb(aid),
        )
        return
    items = [[c["chat_id"], c["title"] or str(c["chat_id"]), c["type"]] for c in chats]
    await state.update_data(mc_chats=items, mc_sel=[])
    await edit_or_send(cb, "📣 Отметьте чаты и каналы, куда опубликовать премию:", multi_kb(aid, items, []))


@router.callback_query(F.data.startswith("mct:"))
async def cb_multi_toggle(cb: CallbackQuery, state: FSMContext):
    _, aid_s, cid_s = cb.data.split(":")
    aid, cid = int(aid_s), int(cid_s)
    d = await state.get_data()
    items, sel = d.get("mc_chats"), list(d.get("mc_sel", []))
    if not items:
        await cb.answer("Список устарел, откройте заново", show_alert=True)
        return
    sel = [x for x in sel if x != cid] if cid in sel else sel + [cid]
    await state.update_data(mc_sel=sel)
    await cb.answer()
    await cb.message.edit_reply_markup(reply_markup=multi_kb(aid, items, sel))


@router.callback_query(F.data.startswith("mca:"))
async def cb_multi_all(cb: CallbackQuery, state: FSMContext):
    aid = int(cb.data.split(":")[1])
    d = await state.get_data()
    items = d.get("mc_chats") or []
    sel = [i[0] for i in items]
    await state.update_data(mc_sel=sel)
    await cb.answer()
    await cb.message.edit_reply_markup(reply_markup=multi_kb(aid, items, sel))


@router.callback_query(F.data.startswith("mcg:"))
async def cb_multi_go(cb: CallbackQuery, state: FSMContext):
    aid = int(cb.data.split(":")[1])
    if not await load_owned(cb, aid):
        return
    d = await state.get_data()
    sel = d.get("mc_sel", [])
    if not sel:
        await cb.answer("Отметьте хотя бы один чат", show_alert=True)
        return
    await cb.answer("Публикую...")
    res = await flows.publish_many(aid, sel)
    titles = {i[0]: i[1] for i in d.get("mc_chats", [])}
    lines = [("✅ " if ok else "⚠️ ") + render.esc(titles.get(cid, str(cid))) + ("" if ok else f": {render.esc(err)}")
             for cid, ok, err in res]
    await state.update_data(mc_sel=[])
    await edit_or_send(cb, "<b>Результат публикации</b>\n\n" + "\n".join(lines), back_kb(aid))


# ---------- правка ----------
@router.callback_query(F.data.startswith("ed:"))
async def cb_edit(cb: CallbackQuery):
    aid = int(cb.data.split(":")[1])
    if not await load_owned(cb, aid):
        return
    await cb.answer()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📝 Название", callback_data=f"edt:{aid}"),
         InlineKeyboardButton(text="🗒 Описание", callback_data=f"edd:{aid}")],
        [InlineKeyboardButton(text="⏳ Продлить на 1 день", callback_data=f"edl:{aid}:24"),
         InlineKeyboardButton(text="⏳ +7 дней", callback_data=f"edl:{aid}:168")],
        [InlineKeyboardButton(text="♾ Убрать срок", callback_data=f"edl:{aid}:0")],
        [InlineKeyboardButton(text="⬅️ К управлению", callback_data=f"m:{aid}")],
    ])
    await edit_or_send(cb, "✏️ Что изменить?", kb)


@router.callback_query(F.data.startswith("edt:"))
async def cb_edit_title(cb: CallbackQuery, state: FSMContext):
    aid = int(cb.data.split(":")[1])
    if not await load_owned(cb, aid):
        return
    await cb.answer()
    await state.set_state(Manage.edit_title)
    await state.update_data(aid=aid)
    await edit_or_send(cb, "Отправьте новое название:", back_kb(aid))


@router.callback_query(F.data.startswith("edd:"))
async def cb_edit_desc(cb: CallbackQuery, state: FSMContext):
    aid = int(cb.data.split(":")[1])
    if not await load_owned(cb, aid):
        return
    await cb.answer()
    await state.set_state(Manage.edit_desc)
    await state.update_data(aid=aid)
    await edit_or_send(cb, "Отправьте новое описание (или «-», чтобы очистить):", back_kb(aid))


@router.message(Manage.edit_title, F.text, ~F.text.startswith("/"))
async def msg_edit_title(m: Message, state: FSMContext):
    aid = (await state.get_data())["aid"]
    try:
        await ctx.db.run(lambda c: service.edit(c, aid, title=m.text))
    except AwardError as e:
        await m.answer(f"⚠️ {e}")
        return
    await state.clear()
    ctx.mark_dirty(aid)
    await m.answer("✅ Название обновлено.", reply_markup=back_kb(aid))


@router.message(Manage.edit_desc, F.text, ~F.text.startswith("/"))
async def msg_edit_desc(m: Message, state: FSMContext):
    aid = (await state.get_data())["aid"]
    text = "" if m.text.strip() == "-" else m.text
    try:
        await ctx.db.run(lambda c: service.edit(c, aid, description=text))
    except AwardError as e:
        await m.answer(f"⚠️ {e}")
        return
    await state.clear()
    ctx.mark_dirty(aid)
    await m.answer("✅ Описание обновлено.", reply_markup=back_kb(aid))


@router.callback_query(F.data.startswith("edl:"))
async def cb_edit_deadline(cb: CallbackQuery):
    _, aid_s, h_s = cb.data.split(":")
    aid, hours = int(aid_s), int(h_s)
    a = await load_owned(cb, aid)
    if not a:
        return

    def tx(c):
        if hours == 0:
            service.edit(c, aid, clear_deadline=True)
        else:
            base = max(a["ends_at"] or 0, repo.now())
            service.edit(c, aid, ends_at=base + hours * 3600)

    try:
        await ctx.db.run(tx)
    except AwardError as e:
        await cb.answer(str(e), show_alert=True)
        return
    ctx.mark_dirty(aid)
    await cb.answer("Срок обновлён")
    await show_manage(cb, aid)
