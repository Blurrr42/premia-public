"""Профиль, внутренний счёт, магазин подарков, пополнение и нижние (reply) кнопки."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, Message,
    ReplyKeyboardMarkup,
)

from .. import render, repo, shop, wallet
from ..ctx import ctx
from ..wallet import TOPUP_AMOUNTS, TOPUP_MAX, topup_invoice_args

log = logging.getLogger("premia.wallet")
router = Router(name="wallet")

PAGE = 8

BTN_NEW = "➕ Создать премию"
BTN_MY = "🏆 Мои премии"
BTN_PROFILE = "👤 Профиль"
BTN_SHOP = "🎁 Магазин"
BTN_HELP = "ℹ️ Помощь"
MENU_TEXTS = {BTN_NEW, BTN_MY, BTN_PROFILE, BTN_SHOP, BTN_HELP}


def reply_menu() -> ReplyKeyboardMarkup:
    """Удобные кнопки внизу экрана вместо команд (только в личных чатах)."""
    first = [KeyboardButton(text=BTN_NEW), KeyboardButton(text=BTN_MY)]
    second = [KeyboardButton(text=BTN_PROFILE), KeyboardButton(text=BTN_SHOP)]
    third = [KeyboardButton(text=BTN_HELP)]
    return ReplyKeyboardMarkup(keyboard=[first, second, third], resize_keyboard=True, is_persistent=True,
                               input_field_placeholder="Выберите действие или напишите /help")


async def send_reply_menu(m: Message, text: str = "Кнопки меню внизу 👇") -> None:
    if m.chat.type == "private":
        await m.answer(text, reply_markup=reply_menu())


def _date(ts: int | None) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%d.%m.%Y") if ts else "-"


def _plural(n: int, a: str, b: str, c: str) -> str:
    m10, m100 = n % 10, n % 100
    if m10 == 1 and m100 != 11:
        return a
    if 2 <= m10 <= 4 and not 12 <= m100 <= 14:
        return b
    return c


def profile_text(name: str, p: dict) -> str:
    badges = "  ".join(f"{i} {t}" for i, t in p["badges"]) or "пока нет, всё впереди"
    pending = f"\n⏳ Ожидает завершения премий: <b>{p['pending']} ⭐</b>" if p["pending"] else ""
    return (
        f"👤 <b>Профиль: {render.esc(name)}</b>\n"
        f"🏅 Уровень: <b>{p['level']}</b>\n"
        f"📅 В боте с {_date(p['since'])}\n\n"
        f"🏆 <b>Премии</b>\n"
        f"Создано: <b>{p['created']}</b> (идут: {p['active']}, завершены: {p['finished']})\n"
        f"Участников в них: {p['participants']}\n"
        f"Голосов получено: <b>{p['votes_received']}</b> (платных: {p['paid_votes_received']})\n"
        f"Побед в чужих премиях: <b>{p['wins']}</b>\n"
        f"Вы проголосовали: {p['votes_cast']} раз(а), потратили {p['spent_on_votes']} ⭐\n\n"
        f"💰 <b>Звёздный счёт</b>\n"
        f"Баланс: <b>{p['balance']} ⭐</b>{pending}\n"
        f"Заработано на платных голосах: {p['earned']} ⭐\n"
        f"Пополнено: {p['topped_up']} ⭐\n"
        f"Выведено подарками: <b>{p['gifts_stars']} ⭐</b> ({p['gifts_count']} {_plural(p['gifts_count'], 'подарок', 'подарка', 'подарков')})\n\n"
        f"🎖 <b>Достижения</b>\n{badges}"
    )


def profile_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="🎁 Магазин подарков", callback_data="shop:all:0"),
         InlineKeyboardButton(text="➕ Пополнить", callback_data="topup")],
        [InlineKeyboardButton(text="📜 История счёта", callback_data="pf:hist"),
         InlineKeyboardButton(text="🏆 Мои премии", callback_data="my:0")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def render_profile(uid: int, name: str) -> tuple[str, InlineKeyboardMarkup]:
    p = await ctx.db.run(lambda c: wallet.profile(c, uid))
    return profile_text(name, p), profile_kb()


@router.message(Command("profile"))
@router.message(Command("balance"))
@router.message(F.text == BTN_PROFILE)
async def cmd_profile(m: Message, state: FSMContext):
    await state.clear()
    text, kb = await render_profile(m.from_user.id, m.from_user.first_name or "Профиль")
    await m.answer(text, reply_markup=kb)


@router.callback_query(F.data == "pf:main")
async def cb_profile(cb: CallbackQuery):
    await cb.answer()
    from .common import edit_or_send

    text, kb = await render_profile(cb.from_user.id, cb.from_user.first_name or "Профиль")
    await edit_or_send(cb, text, kb)


@router.callback_query(F.data == "pf:hist")
async def cb_history(cb: CallbackQuery):
    await cb.answer()
    from .common import edit_or_send

    rows = await ctx.db.run(lambda c: wallet.history(c, cb.from_user.id, 12))
    kinds = {"award": "💰", "award_refund": "↩️", "topup": "➕", "topup_refund": "↩️", "gift": "🎁", "gift_back": "↩️"}
    lines = ["📜 <b>История счёта</b>\n"]
    for r in rows:
        sign = f"+{r['delta']}" if r["delta"] > 0 else str(r["delta"])
        lines.append(f"{kinds.get(r['kind'], '•')} {_date(r['created_at'])}  <b>{sign} ⭐</b>  {render.esc(r['note'])}")
    if not rows:
        lines.append("Пока пусто. Звёзды появятся, когда в ваших премиях с платными голосами закончится голосование, или после пополнения.")
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⬅️ Профиль", callback_data="pf:main")]])
    await edit_or_send(cb, "\n".join(lines), kb)


# ---------- магазин ----------
def shop_header(bal: int, flt: str) -> str:
    names = {"all": "все подарки", "bear": "мишки 🧸", "lim": "временные ⏳"}
    return (f"🎁 <b>Магазин подарков</b>\nНа счёте: <b>{bal} ⭐</b>\nПоказано: {names.get(flt, 'все')}\n\n"
            "Подарки отправляет сам Telegram, они придут вам в профиль. Временные подарки (например, сезонные мишки) "
            "появляются и исчезают, пока их продаёт Telegram.")


async def render_shop(uid: int, flt: str, page: int) -> tuple[str, InlineKeyboardMarkup]:
    if not shop.enabled():
        bal = await ctx.db.run(lambda c: wallet.balance(c, uid))
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="➕ Пополнить", callback_data="topup"),
                                                    InlineKeyboardButton(text="👤 Профиль", callback_data="pf:main")]])
        return f"🎁 <b>Магазин</b>\nНа счёте: <b>{bal} ⭐</b>\n\n{shop.STUB}", kb
    items = shop.filtered(await shop.catalog(), flt)
    bal = await ctx.db.run(lambda c: wallet.balance(c, uid))
    pages = max(1, (len(items) + PAGE - 1) // PAGE)
    page = max(0, min(page, pages - 1))
    chunk = items[page * PAGE:(page + 1) * PAGE]
    rows = []
    for i in range(0, len(chunk), 2):
        rows.append([InlineKeyboardButton(text=shop.label(g)[:40], callback_data=f"gift:{g['id']}") for g in chunk[i:i + 2]])
    if not chunk:
        rows.append([InlineKeyboardButton(text="Пусто, показать все", callback_data="shop:all:0")])
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀️", callback_data=f"shop:{flt}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{pages}", callback_data="noop"))
        if page < pages - 1:
            nav.append(InlineKeyboardButton(text="▶️", callback_data=f"shop:{flt}:{page + 1}"))
        rows.append(nav)
    chips = [("all", "Все"), ("bear", "🧸 Мишки"), ("lim", "⏳ Временные")]
    rows.append([InlineKeyboardButton(text=("• " if k == flt else "") + t, callback_data=f"shop:{k}:0") for k, t in chips])
    rows.append([InlineKeyboardButton(text="➕ Пополнить", callback_data="topup"),
                 InlineKeyboardButton(text="👤 Профиль", callback_data="pf:main")])
    return shop_header(bal, flt), InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("shop"))
@router.message(F.text == BTN_SHOP)
async def cmd_shop(m: Message, state: FSMContext):
    await state.clear()
    try:
        text, kb = await render_shop(m.from_user.id, "all", 0)
    except shop.ShopError as e:
        await m.answer(f"⚠️ {e}")
        return
    await m.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("shop:"))
async def cb_shop(cb: CallbackQuery):
    from .common import edit_or_send

    try:
        _, flt, page = cb.data.split(":")
        text, kb = await render_shop(cb.from_user.id, flt if flt in ("all", "bear", "lim") else "all", int(page))
    except shop.ShopError as e:
        await cb.answer(str(e), show_alert=True)
        return
    except ValueError:
        await cb.answer()
        return
    await cb.answer()
    await edit_or_send(cb, text, kb)


@router.callback_query(F.data == "noop")
async def cb_noop(cb: CallbackQuery):
    await cb.answer()


@router.callback_query(F.data.startswith("gift:"))
async def cb_gift(cb: CallbackQuery):
    from .common import edit_or_send

    gid = cb.data.split(":", 1)[1]
    if not shop.enabled():
        await cb.answer("Магазин пока пуст", show_alert=True)
        return
    try:
        items = await shop.catalog()
    except shop.ShopError as e:
        await cb.answer(str(e), show_alert=True)
        return
    g = next((x for x in items if x["id"] == gid), None)
    if not g:
        await cb.answer("Подарок уже недоступен", show_alert=True)
        return
    await cb.answer()
    bal = await ctx.db.run(lambda c: wallet.balance(c, cb.from_user.id))
    extra = ""
    if g["limited"]:
        extra = "\n⏳ Временный подарок" + (f", осталось {g['remaining']} из {g['total']}" if g["remaining"] is not None else "")
    rows = []
    if g["sold_out"]:
        extra += "\n❌ Раскуплен"
    elif bal >= g["stars"]:
        rows.append([InlineKeyboardButton(text=f"🎁 Купить за {g['stars']} ⭐", callback_data=f"gbuy:{g['id']}")])
    else:
        rows.append([InlineKeyboardButton(text=f"➕ Пополнить (не хватает {g['stars'] - bal} ⭐)", callback_data="topup")])
    rows.append([InlineKeyboardButton(text="⬅️ В магазин", callback_data="shop:all:0")])
    text = (f"{g['emoji']} <b>Подарок за {g['stars']} ⭐</b>{extra}\n\nНа счёте: <b>{bal} ⭐</b>\n"
            "Подарок придёт вам от имени бота и появится в вашем профиле Telegram.")
    await edit_or_send(cb, text, InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("gbuy:"))
async def cb_gift_buy(cb: CallbackQuery):
    from .common import edit_or_send

    gid = cb.data.split(":", 1)[1]
    try:
        res = await shop.buy(cb.from_user.id, gid)
    except shop.ShopError as e:
        await cb.answer(str(e)[:190], show_alert=True)
        return
    await cb.answer("🎁 Подарок отправлен!")
    g = res["gift"]
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🎁 Ещё подарок", callback_data="shop:all:0"),
                                                InlineKeyboardButton(text="👤 Профиль", callback_data="pf:main")]])
    await edit_or_send(cb, f"✅ Подарок {g['emoji']} за {g['stars']} ⭐ отправлен вам!\nОстаток на счёте: <b>{res['balance']} ⭐</b>", kb)


# ---------- пополнение ----------
def topup_kb() -> InlineKeyboardMarkup:
    rows = []
    for i in range(0, len(TOPUP_AMOUNTS), 3):
        rows.append([InlineKeyboardButton(text=f"{n} ⭐", callback_data=f"tu:{n}") for n in TOPUP_AMOUNTS[i:i + 3]])
    rows.append([InlineKeyboardButton(text="✏️ Своя сумма", callback_data="tu:custom")])
    rows.append([InlineKeyboardButton(text="⬅️ Профиль", callback_data="pf:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


class TopUp(StatesGroup):
    amount = State()


@router.callback_query(F.data == "tu:custom")
async def cb_topup_custom(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    await state.set_state(TopUp.amount)
    await cb.message.answer(f"✏️ Напишите число звёзд, от 1 до {TOPUP_MAX}. Отмена: /cancel")


@router.message(TopUp.amount, F.text, ~F.text.startswith("/"), ~F.text.in_(MENU_TEXTS))
async def msg_topup_amount(m: Message, state: FSMContext):
    raw = (m.text or "").replace(" ", "").replace("⭐", "")
    if not raw.isdigit() or not 1 <= int(raw) <= TOPUP_MAX:
        await m.answer(f"Нужно целое число от 1 до {TOPUP_MAX}. Попробуйте ещё раз или /cancel.")
        return
    await state.clear()
    n = int(raw)
    await ctx.bot.send_invoice(chat_id=m.from_user.id, **topup_invoice_args(m.from_user.id, n))


@router.message(Command("topup"))
async def cmd_topup(m: Message, state: FSMContext):
    await state.clear()
    bal = await ctx.db.run(lambda c: wallet.balance(c, m.from_user.id))
    await m.answer(f"➕ <b>Пополнение счёта</b>\nНа счёте: <b>{bal} ⭐</b>\nВыберите сумму, оплата звёздами Telegram:", reply_markup=topup_kb())


@router.callback_query(F.data == "topup")
async def cb_topup(cb: CallbackQuery):
    from .common import edit_or_send

    await cb.answer()
    bal = await ctx.db.run(lambda c: wallet.balance(c, cb.from_user.id))
    await edit_or_send(cb, f"➕ <b>Пополнение счёта</b>\nНа счёте: <b>{bal} ⭐</b>\nВыберите сумму, оплата звёздами Telegram:", topup_kb())


@router.callback_query(F.data.startswith("tu:"))
async def cb_topup_pick(cb: CallbackQuery):
    try:
        n = int(cb.data.split(":")[1])
    except ValueError:  # в том числе "custom" (его ловит отдельный обработчик)
        await cb.answer()
        return
    if not 1 <= n <= TOPUP_MAX:
        await cb.answer("Недопустимая сумма", show_alert=True)
        return
    await cb.answer()
    await ctx.bot.send_invoice(chat_id=cb.from_user.id, **topup_invoice_args(cb.from_user.id, n))


# ---------- нижние кнопки ----------
@router.message(Command("menu"))
async def cmd_menu(m: Message, state: FSMContext):
    await state.clear()
    await send_reply_menu(m)


@router.message(F.text == BTN_MY)
async def btn_my(m: Message, state: FSMContext):
    await state.clear()
    from .common import render_my

    text, kb = await render_my(m.from_user.id, 0)
    await m.answer(text, reply_markup=kb)


@router.message(F.text == BTN_NEW)
async def btn_new(m: Message, state: FSMContext):
    await state.clear()
    from .create import begin_wizard

    await begin_wizard(m, state, official=False)


@router.message(F.text == BTN_HELP)
async def btn_help(m: Message, state: FSMContext):
    await state.clear()
    from .common import help_text

    await m.answer(help_text())
