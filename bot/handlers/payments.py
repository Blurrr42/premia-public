"""Платежи Telegram Stars: запуск премии и платные голоса."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.types import Message, PreCheckoutQuery

from .. import flows, render, repo, service
from ..ctx import ctx
from ..service import AwardError

log = logging.getLogger("premia.payments")
router = Router(name="payments")


def parse_payload(payload: str) -> tuple | None:
    """award:ID -> ('award', id); vote:AID:NID:QTY -> ('vote', aid, nid, qty)."""
    parts = (payload or "").split(":")
    try:
        if parts[0] == "award" and len(parts) == 2:
            return ("award", int(parts[1]))
        if parts[0] == "topup" and len(parts) == 3:
            return ("topup", int(parts[1]), int(parts[2]))
        if parts[0] == "vote" and len(parts) == 4:
            return ("vote", int(parts[1]), int(parts[2]), int(parts[3]))
    except ValueError:
        pass
    return None


@router.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    p = parse_payload(q.invoice_payload)
    try:
        if not p:
            raise AwardError("Неизвестный платёж")
        if p[0] == "topup":
            if p[1] != q.from_user.id or not 1 <= p[2] <= 10000 or q.total_amount != p[2]:
                raise AwardError("Неверные данные платежа")
        elif p[0] == "award":
            a = await ctx.db.run(lambda c: repo.get_award(c, p[1]))
            if not a or a["status"] != "draft" or a["owner_id"] != q.from_user.id:
                raise AwardError("Премия не найдена или уже оплачена. Создайте её заново.")
        else:
            _, aid, nid, qty = p
            a = await flows.check_can_buy(aid, q.from_user.id, nid, qty)
            if qty not in service.PACKS or q.total_amount != a["vote_price"] * qty:
                raise AwardError("Цена голоса изменилась. Откройте премию заново.")
    except AwardError as e:
        await q.answer(ok=False, error_message=str(e)[:200])
        return
    await q.answer(ok=True)


@router.message(F.successful_payment)
async def successful_payment(m: Message):
    sp = m.successful_payment
    p = parse_payload(sp.invoice_payload)
    uid = m.from_user.id
    if not p:
        return
    if p[0] == "vote":
        await handle_vote_payment(m, p, sp)
        return
    if p[0] == "topup":
        await handle_topup(m, p, sp)
        return
    aid = p[1]

    def tx(c):
        fresh = repo.add_payment(c, uid, aid, sp.total_amount, sp.telegram_payment_charge_id)
        if not fresh:
            return "dup"  # уведомление пришло повторно
        if service.activate(c, aid, sp.total_amount):
            return "ok"
        repo.add_credits(c, uid, 1)
        return "lost"

    result = await ctx.db.run(tx)
    if result == "dup":
        return
    if result == "ok":
        await m.answer("✅ Оплата получена. Спасибо!")
        await flows.after_activation(aid)
    else:
        await m.answer(
            "⚠️ Оплата получена, но черновик премии уже удалён. Мы начислили вам 1 бесплатный запуск: "
            "создайте премию заново."
        )


async def handle_topup(m: Message, p: tuple, sp) -> None:
    from .. import wallet

    uid, n = m.from_user.id, p[2]

    def tx(c):
        if not repo.add_payment(c, uid, 0, sp.total_amount, sp.telegram_payment_charge_id):
            return None  # повторное уведомление
        wallet.topup(c, uid, sp.total_amount, sp.telegram_payment_charge_id)
        return wallet.balance(c, uid)

    bal = await ctx.db.run(tx)
    if bal is None:
        return
    await m.answer(f"✅ Счёт пополнен на <b>{sp.total_amount} ⭐</b>. Баланс: <b>{bal} ⭐</b>.\nПотратить: /shop")


async def handle_vote_payment(m: Message, p: tuple, sp) -> None:
    _, aid, nid, qty = p
    uid = m.from_user.id

    def tx(c):
        if not repo.add_payment(c, uid, aid, sp.total_amount, sp.telegram_payment_charge_id):
            return "dup"
        try:
            ok = service.paid_vote(c, aid, uid, nid, qty, sp.total_amount, sp.telegram_payment_charge_id)
        except AwardError:
            return "late"
        return "ok" if ok else "dup"

    result = await ctx.db.run(tx)
    if result == "dup":
        return
    if result == "ok":
        ctx.mark_dirty(aid)
        n = await ctx.db.run(lambda c: repo.get_nominee(c, nid))
        await m.answer(f"✅ Засчитано голосов: {qty} за «{render.esc(n['name'])}». Спасибо!")
    else:
        await m.answer(
            "⚠️ Оплата получена, но голосование уже закрылось. Напишите администратору (/paysupport), "
            "мы вернём звёзды."
        )
