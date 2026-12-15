"""Команды администратора: статистика, бэкап и восстановление базы, выдача запусков, баны, возвраты, рассылка."""
from __future__ import annotations

import asyncio
import gzip
import logging
import os
import tempfile
from datetime import datetime, timezone

from aiogram import F, Router
from aiogram.filters import Command, CommandObject, Filter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, Message

from .. import repo, texts, version, widgets, wstate
from ..ctx import ctx
from ..db import Database

log = logging.getLogger("premia.admin")
router = Router(name="admin")

TG_UPLOAD_LIMIT = 45 * 1024 * 1024  # бот может отправлять файлы до 50 МБ
TG_DOWNLOAD_LIMIT = 20 * 1024 * 1024  # бот может скачивать файлы только до 20 МБ


class AdminOnly(Filter):
    async def __call__(self, event) -> bool:
        u = getattr(event, "from_user", None)
        return bool(u and ctx.is_admin(u.id))


class Restore(StatesGroup):
    wait = State()


# ---------- бэкап ----------
async def send_backup(chat_id: int, note: str = "") -> bool:
    data = await asyncio.to_thread(ctx.db.backup_bytes)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    name = f"premia-{stamp}.db"
    if len(data) > TG_UPLOAD_LIMIT:
        data = gzip.compress(data)
        name += ".gz"
    if len(data) > TG_UPLOAD_LIMIT:
        await ctx.bot.send_message(chat_id, "⚠️ База больше 50 МБ, Telegram не позволит отправить файл.")
        return False
    stats = await ctx.db.run(repo.stats)
    caption = (
        f"💾 Бэкап базы {note}\n"
        f"Пользователей: {stats['users']}, премий: {stats['awards']}, голосов: {stats['votes']}\n"
        f"Чтобы восстановить: отправьте этот файл боту с подписью /restore"
    )
    await ctx.bot.send_document(chat_id, BufferedInputFile(data, filename=name), caption=caption)
    return True


@router.message(Command("backup"), AdminOnly())
async def cmd_backup(m: Message):
    await m.answer("⏳ Готовлю копию базы...")
    await send_backup(m.chat.id)


# ---------- восстановление ----------
@router.message(Command("restore"), AdminOnly())
async def cmd_restore(m: Message, state: FSMContext):
    await state.set_state(Restore.wait)
    await m.answer(
        "📥 Отправьте файл базы (<code>.db</code> или <code>.db.gz</code>), который вы получили командой /backup.\n\n"
        "⚠️ Текущие данные будут заменены. Перед заменой бот сохранит копию рядом с базой.\n"
        "Для отмены: /cancel"
    )


async def do_restore(m: Message) -> None:
    doc = m.document
    if doc.file_size and doc.file_size > TG_DOWNLOAD_LIMIT:
        await m.answer(
            "⚠️ Файл больше 20 МБ, бот не может скачать его из Telegram. "
            "Сожмите файл в .gz или восстановите базу вручную (см. README, раздел про миграцию)."
        )
        return
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(suffix=".upload")
        os.close(fd)
        await ctx.bot.download(doc.file_id, destination=tmp)
        with open(tmp, "rb") as f:
            head = f.read(2)
        path = tmp
        if head == b"\x1f\x8b":
            path = tmp + ".db"
            with gzip.open(tmp, "rb") as src, open(path, "wb") as dst:
                dst.write(src.read())
        info = await asyncio.to_thread(ctx.db.restore_from, path)
    except ValueError as e:
        await m.answer(f"❌ Файл не подходит: {e}")
        return
    except Exception as e:  # noqa: BLE001
        log.exception("restore failed")
        await m.answer(f"❌ Не удалось восстановить: {e}")
        return
    finally:
        for p in filter(None, (tmp, (tmp or "") + ".db")):
            if os.path.exists(p):
                os.remove(p)
    await m.answer(f"✅ База восстановлена. {info}")


@router.message(Restore.wait, F.document, AdminOnly())
async def msg_restore_file(m: Message, state: FSMContext):
    await state.clear()
    await do_restore(m)


@router.message(F.document, F.caption.startswith("/restore"), AdminOnly())
async def msg_restore_caption(m: Message, state: FSMContext):
    await state.clear()
    await do_restore(m)


# ---------- прочее ----------
@router.message(Command("admin"), AdminOnly())
async def cmd_admin(m: Message):
    await m.answer(texts.ADMIN_HELP)


@router.message(Command("diag"), AdminOnly())
async def cmd_diag(m: Message):
    """Проверка виджетов по шагам: показывает, какая именно часть отклоняется Telegram."""
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

    from ..tg_methods import SendWidget

    cfg = ctx.cfg
    out = [f"🔧 <b>Диагностика</b>\nСборка: <code>{version.BUILD}</code>", f"CARD_WIDGET: {cfg.card_widget}, WIDGET_TOP: {cfg.widget_top}",
           f"База: <code>{cfg.db_path}</code>", f"WEBAPP_SHORTNAME: <code>{cfg.webapp_shortname or '-'}</code>, главное приложение: {cfg.has_main_app}"]
    view = {"award": {"title": "Тест", "mode": "vote", "status": "active"},
            "nominees": [{"id": 1, "name": "А", "votes": 2, "is_winner": False}, {"id": 2, "name": "Б", "votes": 1, "is_winner": False}],
            "total": 3, "hidden": False}
    cb_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🗳 А · 2", callback_data="noop")]])
    kinds = [("минимальный виджет", dict(html="<b>ok</b>")),
             ("наш HTML и данные", dict(html=widgets.HTML, chat_data=widgets.build_data(view, cfg.widget_top))),
             ("+ подпись и обычные кнопки", dict(html=widgets.HTML, chat_data=widgets.build_data(view, cfg.widget_top),
                                                 caption="Подпись", reply_markup=cb_kb))]
    if cfg.webapp_url:
        wk = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📱 Открыть", web_app=WebAppInfo(url=cfg.webapp_url))]])
        kinds.append(("+ кнопка web_app", dict(html=widgets.HTML, chat_data=widgets.build_data(view, cfg.widget_top), caption="Подпись", reply_markup=wk)))
    for name, kw in kinds:
        try:
            msg = await ctx.bot(SendWidget(chat_id=m.chat.id, **kw))
            out.append(f"✅ {name}")
            try:
                await ctx.bot.delete_message(m.chat.id, msg.message_id)
            except Exception:  # noqa: BLE001
                pass
        except Exception as e:  # noqa: BLE001
            out.append(f"❌ {name}: <code>{str(e).splitlines()[0][:200]}</code>")
            if wstate.is_not_allowed(str(e)):
                out.append("Telegram не разрешает этому боту отправлять виджеты (на стороне Telegram). Бот скрывает кнопки виджета и пробует снова раз в 6 часов.")
                break
        else:
            wstate.mark_ok()
    await m.answer("\n".join(out))


@router.message(Command("stats"), AdminOnly())
async def cmd_stats(m: Message):
    from .. import shop, wallet

    s = await ctx.db.run(repo.stats)
    owed = await ctx.db.run(wallet.totals)
    bal = await shop.bot_balance()
    bal_txt = "недоступен" if bal is None else f"{bal} ⭐" + ("" if bal >= owed["owed"] else " ⚠️ меньше, чем долг пользователям")
    await m.answer(
        "📊 <b>Статистика</b>\n\n"
        f"Пользователей: {s['users']}\n"
        f"Премий запущено: {s['awards']} (идут: {s['active']}, завершены: {s['finished']}, официальных: {s['official']})\n"
        f"Голосов: {s['votes']}\n"
        f"Платежей: {s['payments']}, получено ⭐: {s['stars']}\n\n"
        f"💰 Внутренние счета: бот должен пользователям {owed['owed']} ⭐, отправлено подарков на {owed['gifts']} ⭐\n"
        f"Баланс бота в Telegram: {bal_txt}"
    )


@router.message(Command("grant"), AdminOnly())
async def cmd_grant(m: Message, command: CommandObject):
    parts = (command.args or "").split()
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].lstrip("-").isdigit():
        await m.answer("Использование: /grant <code>user_id</code> <code>N</code>")
        return
    uid, n = int(parts[0]), int(parts[1])
    await ctx.db.run(lambda c: repo.add_credits(c, uid, n))
    await m.answer(f"✅ Пользователю {uid} выдано бесплатных запусков: {n}")


@router.message(Command("ban"), AdminOnly())
async def cmd_ban(m: Message, command: CommandObject):
    arg = (command.args or "").strip()
    if not arg.isdigit():
        await m.answer("Использование: /ban <code>user_id</code>")
        return
    await ctx.db.run(lambda c: repo.set_banned(c, int(arg), True))
    await m.answer(f"🚫 Пользователь {arg} заблокирован")


@router.message(Command("unban"), AdminOnly())
async def cmd_unban(m: Message, command: CommandObject):
    arg = (command.args or "").strip()
    if not arg.isdigit():
        await m.answer("Использование: /unban <code>user_id</code>")
        return
    await ctx.db.run(lambda c: repo.set_banned(c, int(arg), False))
    await m.answer(f"✅ Пользователь {arg} разблокирован")


@router.message(Command("payments"), AdminOnly())
async def cmd_payments(m: Message):
    rows = await ctx.db.run(lambda c: repo.recent_payments(c, 10))
    if not rows:
        await m.answer("Платежей пока нет.")
        return
    lines = ["💳 <b>Последние платежи</b>\n"]
    for p in rows:
        mark = " (возврат)" if p["refunded"] else ""
        lines.append(f"• польз. {p['user_id']}, премия №{p['award_id']}, {p['stars']} ⭐{mark}\n  <code>{p['charge_id']}</code>")
    await m.answer("\n".join(lines))


@router.message(Command("refund"), AdminOnly())
async def cmd_refund(m: Message, command: CommandObject):
    charge = (command.args or "").strip()
    if not charge:
        await m.answer("Использование: /refund <code>charge_id</code> (смотрите в /payments)")
        return
    p = await ctx.db.run(lambda c: repo.get_payment(c, charge))
    if not p:
        await m.answer("Платёж не найден в базе.")
        return
    if p["refunded"]:
        await m.answer("Этот платёж уже возвращён.")
        return
    try:
        await ctx.bot.refund_star_payment(user_id=p["user_id"], telegram_payment_charge_id=charge)
    except Exception as e:  # noqa: BLE001
        await m.answer(f"❌ Telegram отказал: {e}")
        return
    def tx(c):
        from .. import wallet

        repo.mark_refunded(c, charge)
        if p["award_id"] == 0:  # пополнение счёта
            wallet.reverse_topup(c, p["user_id"], p["stars"], charge)
            return 0
        removed = repo.delete_paid_vote(c, charge)
        if removed:
            wallet.reverse_paid_vote(c, p["award_id"], p["stars"], charge)
        return removed

    removed = await ctx.db.run(tx)
    if removed:
        ctx.mark_dirty(p["award_id"])
    await m.answer(f"✅ Возвращено {p['stars']} ⭐ пользователю {p['user_id']}")


@router.message(Command("broadcast"), AdminOnly())
async def cmd_broadcast(m: Message):
    src = m.reply_to_message
    if not src:
        await m.answer("Ответьте командой /broadcast на сообщение, которое нужно разослать всем пользователям.")
        return
    ids = await ctx.db.run(repo.all_user_ids)
    await m.answer(f"📣 Рассылка на {len(ids)} пользователей запущена...")
    ok = fail = 0
    for uid in ids:
        try:
            await ctx.bot.copy_message(uid, src.chat.id, src.message_id)
            ok += 1
        except Exception:  # noqa: BLE001
            fail += 1
        await asyncio.sleep(0.06)
    await m.answer(f"✅ Доставлено: {ok}, не доставлено: {fail}")
