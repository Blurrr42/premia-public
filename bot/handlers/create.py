"""Мастер создания премии и запуск (оплата Stars, бесплатно для админов и по кредитам)."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from .. import flows, render, repo, service
from .. import tz as tzm
from ..ctx import ctx
from ..service import AwardError
from .common import edit_or_send

log = logging.getLogger("premia.create")
router = Router(name="create")


class Create(StatesGroup):
    title = State()
    description = State()
    mode = State()
    options = State()
    reqs = State()
    deadline = State()
    nominees = State()
    confirm = State()


CANCEL_ROW = [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel")]


def kb(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows])


# ---------- шаги ----------
async def begin_wizard(m: Message, state: FSMContext, official: bool) -> None:
    uid = m.chat.id
    if official:
        if not ctx.is_admin(m.from_user.id if m.from_user and not m.from_user.is_bot else uid):
            await m.answer("Эта команда только для администраторов.")
            return
        if not ctx.cfg.official_chat_id:
            await m.answer("Официальный канал не настроен. Укажите OFFICIAL_CHANNEL в переменных Railway.")
            return
    await state.clear()
    await state.set_state(Create.title)
    base = dict(
        official=official, title="", description="", mode="vote", join_open=False,
        hide_results=False, public=official, hours=0, nominees=[], anti_bot=True, anti_bot_auto=False, vote_price=0,
    )
    if not official:  # запоминаем настройки прошлой премии
        base.update(await ctx.db.run(lambda c: flows.load_prefs(c, uid)))
        base["reqs"] = await ctx.db.run(lambda c: flows.load_saved_reqs(c, uid))
    await state.update_data(**base)
    head = "👑 <b>Новая официальная премия</b>\n\n" if official else "🏆 <b>Новая премия</b>\n\n"
    await m.answer(head + "Шаг 1 из 6. Как называется премия? (до 100 символов)", reply_markup=kb(CANCEL_ROW))


@router.message(Command("new"))
async def cmd_new(m: Message, state: FSMContext):
    await begin_wizard(m, state, official=False)


@router.callback_query(F.data == "new")
async def cb_new(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    await begin_wizard(cb.message, state, official=False)
    # begin_wizard использует chat.id как пользователя только для официальных, тут их нет


@router.message(Create.title, F.text, ~F.text.startswith("/"))
async def step_title(m: Message, state: FSMContext):
    title = service.clip(m.text, service.TITLE_MAX)
    if not title:
        await m.answer("Название не может быть пустым. Попробуйте ещё раз.")
        return
    await state.update_data(title=title)
    await state.set_state(Create.description)
    await m.answer(
        "Шаг 2 из 6. Добавьте описание (за что премия, правила). Или пропустите.",
        reply_markup=kb([InlineKeyboardButton(text="⏭ Пропустить", callback_data="cdesc:skip")], CANCEL_ROW),
    )


async def ask_mode(target: Message) -> None:
    await target.answer(
        "Шаг 3 из 6. Как определяем победителя?\n\n"
        "🗳 <b>Голосование</b> - побеждает тот, кто набрал больше голосов.\n"
        "⚖️ <b>Судья</b> - победителя выбираете вы сами.",
        reply_markup=kb(
            [InlineKeyboardButton(text="🗳 Голосование", callback_data="cmode:vote")],
            [InlineKeyboardButton(text="⚖️ Судья (я выберу сам)", callback_data="cmode:judge")],
            CANCEL_ROW,
        ),
    )


@router.message(Create.description, F.text, ~F.text.startswith("/"))
async def step_desc(m: Message, state: FSMContext):
    await state.update_data(description=service.clip(m.text, service.DESC_MAX))
    await state.set_state(Create.mode)
    await ask_mode(m)


@router.callback_query(Create.description, F.data == "cdesc:skip")
async def step_desc_skip(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    await state.set_state(Create.mode)
    await ask_mode(cb.message)


def options_kb(d: dict) -> InlineKeyboardMarkup:
    mark = lambda v: "✅" if v else "⬜"  # noqa: E731
    b = InlineKeyboardBuilder()
    b.button(text=f"{mark(d['join_open'])} Участники сами подают заявки", callback_data="copt:join")
    if d["mode"] == "vote":
        b.button(text=f"{mark(d['hide_results'])} Скрыть результаты до конца", callback_data="copt:hide")
    b.button(text=f"{mark(d['public'])} Показать в каталоге", callback_data="copt:public")
    b.button(text=f"{mark(d.get('show_owner', False))} 👤 Показывать организатора", callback_data="copt:owner")
    b.button(text=f"{mark(d.get('result_image', True))} 🖼 Картинка с итогами в посте", callback_data="copt:img")
    b.button(text=f"{mark(d.get('pin_posts', False))} 📌 Закреплять пост (сам открепится в конце)", callback_data="copt:pin")
    if not d.get("official"):
        n = len(d.get("reqs") or [])
        b.button(text=f"🔗 Подписка на чаты и каналы: {n if n else 'нет'}", callback_data="copt:reqs")
    b.button(text=f"🕒 Часовой пояс: {tzm.city(d.get('tz', 0))} ({tzm.label(d.get('tz', 0))})", callback_data="copt:tz")
    if d["mode"] == "vote":
        b.button(text=f"{mark(d['anti_bot'])} 🛡 Поиск накрутки ботами", callback_data="copt:anti")
        if d["anti_bot"]:
            b.button(text=f"{mark(d['anti_bot_auto'])} 🤖 Сразу отсеивать ботов", callback_data="copt:auto")
        price = f"{d['vote_price']} ⭐" if d["vote_price"] else "выкл"
        b.button(text=f"💎 Платные голоса: {price}", callback_data="copt:price")
        if d["vote_price"]:
            b.button(text=f"{mark(d.get('multi_vote', True))} 🔁 Можно голосовать несколько раз", callback_data="copt:multi")
    b.button(text="Далее ▶️", callback_data="copt:next")
    b.button(text="❌ Отмена", callback_data="cancel")
    b.adjust(1)
    return b.as_markup()


OPTIONS_TEXT = (
    "Шаг 4 из 6. Настройки. Нажимайте, чтобы включить или выключить:\n\n"
    "• <b>Заявки</b> - любой желающий сможет добавить себя в участники по ссылке.\n"
    "• <b>Скрыть результаты</b> - счёт голосов виден только после завершения.\n"
    "• <b>Каталог</b> - премию увидят все в разделе «Каталог».\n"
    "• <b>Поиск накрутки</b> - бот замечает серии голосов от пустых аккаунтов и предлагает вам их отсеять.\n"
    "• <b>Сразу отсеивать</b> - подозрительные голоса не засчитываются автоматически (по умолчанию выкл, решаете вы).\n"
    "• <b>Платные голоса</b> - каждый голос стоит звёзды, голосовать можно много раз.\n"
    "• <b>Картинка с итогами</b> - после завершения бот ответит на пост картинкой с пьедесталом.\n"
    "• <b>Подписка</b> - голосовать смогут только подписчики указанных чатов и каналов."
)


@router.callback_query(Create.mode, F.data.startswith("cmode:"))
async def step_mode(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    mode = cb.data.split(":")[1]
    await state.update_data(mode=mode, hide_results=False)
    await state.set_state(Create.options)
    d = await state.get_data()
    await edit_or_send(cb, OPTIONS_TEXT, options_kb(d))


@router.callback_query(Create.options, F.data.startswith("copt:"))
async def step_options(cb: CallbackQuery, state: FSMContext):
    action = cb.data.split(":")[1]
    d = await state.get_data()
    if action == "next":
        await cb.answer()
        await state.set_state(Create.deadline)
        b = InlineKeyboardBuilder()
        for label, h in [("1 час", 1), ("6 часов", 6), ("24 часа", 24), ("3 дня", 72), ("7 дней", 168),
                         ("30 дней", 720), ("Без срока", 0)]:
            b.button(text=label, callback_data=f"cdl:{h}")
        b.button(text="❌ Отмена", callback_data="cancel")
        b.adjust(3, 3, 1, 1)
        await edit_or_send(
            cb,
            "Шаг 5 из 6. Когда завершить премию?\n\n"
            "Голосование закроется само, победитель объявится автоматически. "
            "В режиме судьи по истечении срока закрывается приём заявок, а вам придёт напоминание выбрать победителя. "
            "Без срока вы завершите премию вручную.",
            b.as_markup(),
        )
        return
    if action == "tz":
        await show_tz_list(cb, d)
        return
    if action == "reqs":
        await cb.answer()
        await state.set_state(Create.reqs)
        await show_reqs(cb.message, d, edit=True)
        return
    if action == "price":
        steps = [0, 1, 5, 10, 25, 50]
        cur = d["vote_price"]
        await state.update_data(vote_price=steps[(steps.index(cur) + 1) % len(steps)] if cur in steps else 0)
        d = await state.get_data()
        await cb.answer("Цена голоса: " + (f"{d['vote_price']} ⭐" if d["vote_price"] else "голоса бесплатные"))
        try:
            await cb.message.edit_reply_markup(reply_markup=options_kb(d))
        except Exception:  # noqa: BLE001
            pass
        return
    key = {"join": "join_open", "hide": "hide_results", "public": "public", "anti": "anti_bot", "auto": "anti_bot_auto", "owner": "show_owner", "multi": "multi_vote", "pin": "pin_posts", "img": "result_image"}.get(action)
    if key:
        await state.update_data(**{key: not d.get(key, key in ("multi_vote", "result_image"))})
        d = await state.get_data()
        await cb.answer()
        try:
            await cb.message.edit_reply_markup(reply_markup=options_kb(d))
        except Exception:  # noqa: BLE001
            pass


def reqs_text(d: dict) -> str:
    reqs = d.get("reqs") or []
    lst = "\n".join(f"  • {render.esc(r['title'])}" + (f" (@{r['username']})" if r.get("username") else "") for r in reqs) or "  (условий нет, голосовать может любой)"
    return (f"🔗 <b>Подписка на чаты и каналы</b>\n\nГолосовать смогут только подписчики всех этих чатов:\n{lst}\n\n"
            f"Чтобы добавить, пришлите ссылку (<code>t.me/название</code> или <code>@название</code>), до {flows.MAX_REQS} штук. "
            "Бот должен быть в этом чате, а в канале администратором, иначе проверить подписку не получится. "
            "Условия сохранятся для следующих премий, убрать можно крестиком.")


def reqs_kb(d: dict) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for i, r in enumerate(d.get("reqs") or []):
        b.button(text=f"✕ {r['title'][:40]}", callback_data=f"creq:del:{i}")
    b.button(text="✅ Готово", callback_data="creq:back")
    b.adjust(1)
    return b.as_markup()


async def show_reqs(msg: Message, d: dict, edit: bool = False) -> None:
    if edit:
        try:
            await msg.edit_text(reqs_text(d), reply_markup=reqs_kb(d), disable_web_page_preview=True)
            return
        except Exception:  # noqa: BLE001
            pass
    await msg.answer(reqs_text(d), reply_markup=reqs_kb(d), disable_web_page_preview=True)


@router.message(Create.reqs, F.text, ~F.text.startswith("/"))
async def step_reqs_add(m: Message, state: FSMContext):
    d = await state.get_data()
    reqs = list(d.get("reqs") or [])
    if len(reqs) >= flows.MAX_REQS:
        await m.answer(f"Можно не больше {flows.MAX_REQS} условий. Уберите лишнее крестиком.")
        return
    try:
        r = await flows.resolve_req(m.text)
    except AwardError as e:
        await m.answer(f"⚠️ {e}")
        return
    if not any(x["chat_id"] == r["chat_id"] for x in reqs):
        reqs.append(r)
    await state.update_data(reqs=reqs)
    await show_reqs(m, await state.get_data())


@router.callback_query(Create.reqs, F.data.startswith("creq:"))
async def cb_reqs(cb: CallbackQuery, state: FSMContext):
    parts = cb.data.split(":")
    d = await state.get_data()
    if parts[1] == "del":
        reqs = list(d.get("reqs") or [])
        try:
            reqs.pop(int(parts[2]))
        except (ValueError, IndexError):
            pass
        await state.update_data(reqs=reqs)
        await cb.answer("Убрано")
        await show_reqs(cb.message, await state.get_data(), edit=True)
        return
    await cb.answer()
    await state.set_state(Create.options)
    try:
        await cb.message.edit_text(OPTIONS_TEXT, reply_markup=options_kb(d))
    except Exception:  # noqa: BLE001
        await cb.message.answer(OPTIONS_TEXT, reply_markup=options_kb(d))


async def show_tz_list(cb: CallbackQuery, d: dict):
    await cb.answer()
    b = InlineKeyboardBuilder()
    for off, name in tzm.ZONES:
        mark = "✅ " if d.get("tz", 0) == off else ""
        b.button(text=f"{mark}{name} ({tzm.label(off)})", callback_data=f"ctz:{off}")
    b.adjust(2)
    try:
        await cb.message.edit_text(
            "🕒 Выберите часовой пояс. Время окончания премии будет показано в нём, а в скобках - разница с Москвой.\n"
            "Города с московским временем (Мытищи, Казань, Тула и другие) отдельно не нужны: выберите Москву.",
            reply_markup=b.as_markup(),
        )
    except Exception:  # noqa: BLE001
        pass


@router.callback_query(F.data.startswith("ctz:"))
async def cb_tz_set(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    await state.update_data(tz=tzm.clean(cb.data.split(":")[1]))
    d = await state.get_data()
    try:
        await cb.message.edit_text(OPTIONS_TEXT, reply_markup=options_kb(d))
    except Exception:  # noqa: BLE001
        pass


NOMINEES_TEXT = (
    "Шаг 6 из 6. Отправьте участников. Каждая строка - один участник. "
    "Описание добавляется после дефиса с пробелами:\n"
    "<code>Иван Петров - лучший игрок сезона</code>\n\n"
    "Можно отправлять несколько сообщений. Фото участникам можно добавить позже. "
    "Когда закончите, нажмите «Готово»."
)


@router.callback_query(Create.deadline, F.data.startswith("cdl:"))
async def step_deadline(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    await state.update_data(hours=int(cb.data.split(":")[1]))
    await state.set_state(Create.nominees)
    await edit_or_send(cb, NOMINEES_TEXT, kb([InlineKeyboardButton(text="✅ Готово", callback_data="cnm:done")], CANCEL_ROW))


@router.message(Create.nominees, F.text, ~F.text.startswith("/"))
async def step_nominees(m: Message, state: FSMContext):
    d = await state.get_data()
    items: list = list(d["nominees"])
    added = 0
    for line in m.text.splitlines():
        name, desc = service.parse_nominee_line(line)
        if name and len(items) < ctx.cfg.max_nominees:
            items.append([name, desc])
            added += 1
    await state.update_data(nominees=items)
    full = " Достигнут максимум." if len(items) >= ctx.cfg.max_nominees else ""
    await m.answer(
        f"Добавлено: {added}. Всего участников: {len(items)}.{full}\nМожно отправить ещё или нажать «Готово».",
        reply_markup=kb([InlineKeyboardButton(text="✅ Готово", callback_data="cnm:done")], CANCEL_ROW),
    )


def summary_text(d: dict, price_note: str) -> str:
    mode = "🗳 Голосование" if d["mode"] == "vote" else "⚖️ Судья"
    dl = "без срока" if not d["hours"] else f"{d['hours']} ч." if d["hours"] < 24 else f"{d['hours'] // 24} дн."
    noms = "\n".join(f"  • {render.esc(n[0])}" for n in d["nominees"][:15]) or "  (участников пока нет)"
    more = f"\n  … и ещё {len(d['nominees']) - 15}" if len(d["nominees"]) > 15 else ""
    flags = []
    if d["join_open"]:
        flags.append("заявки открыты")
    if d["hide_results"]:
        flags.append("результаты скрыты")
    if d["public"]:
        flags.append("в каталоге")
    if d["mode"] == "vote" and d.get("anti_bot", True):
        flags.append("поиск накрутки" + (", автоотсев" if d.get("anti_bot_auto") else ""))
    if d.get("vote_price"):
        flags.append(f"голос = {d['vote_price']} ⭐")
    if d.get("reqs"):
        flags.append("подписка: " + ", ".join(render.esc(r["title"]) for r in d["reqs"]))
    return (
        f"📋 <b>Проверьте премию</b>\n\n"
        f"<b>{render.esc(d['title'])}</b>\n"
        f"{render.esc(d['description']) or '(без описания)'}\n\n"
        f"Режим: {mode}\nСрок: {dl}\nНастройки: {', '.join(flags) or 'по умолчанию'}\n"
        f"Участники:\n{noms}{more}" + (f"\n\n{price_note}" if price_note else "")
    )


def price_note_for(user_id: int, d: dict, credits: int) -> tuple[str, bool]:
    free = d["official"] or (ctx.cfg.free_for_admins and ctx.is_admin(user_id))
    if free or ctx.cfg.price_stars == 0:
        return "", True
    if credits > 0:
        return f"🎁 У вас есть бесплатных запусков: {credits}. Будет использован один.", True
    return f"Стоимость запуска: <b>{ctx.cfg.price_stars} ⭐</b>", False


@router.callback_query(Create.nominees, F.data == "cnm:done")
async def step_done(cb: CallbackQuery, state: FSMContext):
    d = await state.get_data()
    if not d["nominees"] and not d["join_open"]:
        await cb.answer("Добавьте хотя бы одного участника или включите заявки", show_alert=True)
        return
    await cb.answer()
    user = await ctx.db.run(lambda c: repo.get_user(c, cb.from_user.id))
    note, free = price_note_for(cb.from_user.id, d, (user or {}).get("credits", 0))
    await state.set_state(Create.confirm)
    label = "🚀 Запустить" if free else f"⭐ Оплатить {ctx.cfg.price_stars} ⭐ и запустить"
    await edit_or_send(
        cb, summary_text(d, note),
        kb([InlineKeyboardButton(text=label, callback_data="cgo")], CANCEL_ROW),
    )


@router.callback_query(Create.confirm, F.data == "cgo")
async def step_go(cb: CallbackQuery, state: FSMContext):
    d = await state.get_data()
    if not d:
        await cb.answer("Сессия устарела, начните заново", show_alert=True)
        return
    user = cb.from_user
    if d.get("official") and not ctx.is_admin(user.id):
        await cb.answer("Только для администраторов", show_alert=True)
        return
    try:
        aid, how = await flows.create_and_launch(user.id, d)
    except AwardError as e:
        await cb.answer(str(e), show_alert=True)
        return
    await cb.answer()
    await state.clear()
    if how == "pay":
        await edit_or_send(cb, f"💳 Премия «{render.esc(d['title'])}» сохранена. Оплатите запуск в счёте ниже.")
        await flows.send_invoice(user.id, aid, d["title"])
    else:
        await edit_or_send(cb, "✅ Готово!")
        await flows.after_activation(aid)


# ---------- повторная оплата черновика ----------
@router.callback_query(F.data.startswith("pay:"))
async def cb_pay(cb: CallbackQuery):
    aid = int(cb.data.split(":")[1])
    a = await ctx.db.run(lambda c: repo.get_award(c, aid))
    if not a or a["owner_id"] != cb.from_user.id or a["status"] != "draft":
        await cb.answer("Черновик не найден", show_alert=True)
        return
    await cb.answer()
    await flows.send_invoice(cb.from_user.id, aid, a["title"])
