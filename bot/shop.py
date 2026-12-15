"""Магазин подарков: каталог подарков Telegram (в том числе временные, например мишки к Хэллоуину) и покупка за звёзды со счёта."""
from __future__ import annotations

import asyncio
import logging
import secrets
import time

from . import repo, wallet
from .ctx import ctx

log = logging.getLogger("premia.shop")

CACHE_SECONDS = 300
_cache: dict = {"at": 0.0, "items": []}
_locks: dict[int, asyncio.Lock] = {}


class ShopError(Exception):
    pass


def enabled() -> bool:
    return bool(getattr(ctx.cfg, "shop_enabled", False))


STUB = ("Здесь пока ничего нет. Звёзды за платные голоса всё равно копятся на вашем внутреннем балансе, "
        "потратить их можно будет, когда в магазине появятся подарки.")


def _norm(g: dict) -> dict:
    sticker = g.get("sticker") or {}
    total = g.get("total_count")
    remaining = g.get("remaining_count")
    emoji = sticker.get("emoji") or "🎁"
    return {
        "id": str(g.get("id")),
        "emoji": emoji,
        "stars": int(g.get("star_count") or 0),
        "upgrade": int(g.get("upgrade_star_count") or 0),
        "total": total,
        "remaining": remaining,
        "limited": total is not None,  # временные и лимитированные подарки (в том числе сезонные мишки)
        "sold_out": remaining is not None and remaining <= 0,
        "bear": emoji == "🧸",
    }


async def catalog(force: bool = False) -> list[dict]:
    """Каталог из Telegram (кэш на 5 минут). Временные подарки идут первыми."""
    from .tg_methods import GetAvailableGifts

    if not force and _cache["items"] and time.time() - _cache["at"] < CACHE_SECONDS:
        return _cache["items"]
    try:
        raw = await ctx.bot(GetAvailableGifts())
    except Exception as e:  # noqa: BLE001
        log.warning("getAvailableGifts: %s", e)
        if _cache["items"]:
            return _cache["items"]
        raise ShopError("Каталог подарков сейчас недоступен. Попробуйте позже.") from e
    items = [_norm(g) for g in (raw.get("gifts") or []) if g.get("id") and (g.get("star_count") or 0) > 0]
    items.sort(key=lambda g: (g["sold_out"], not g["limited"], g["stars"]))
    _cache.update(at=time.time(), items=items)
    return items


def filtered(items: list[dict], flt: str) -> list[dict]:
    if flt == "bear":
        return [g for g in items if g["bear"]]
    if flt == "lim":
        return [g for g in items if g["limited"]]
    return items


def label(g: dict) -> str:
    tail = ""
    if g["sold_out"]:
        tail = " · раскуплен"
    elif g["limited"]:
        tail = f" · ⏳ осталось {g['remaining']}" if g["remaining"] is not None else " · ⏳ временный"
    return f"{g['emoji']} {g['stars']} ⭐{tail}"


async def bot_balance() -> int | None:
    from .tg_methods import GetMyStarBalance

    try:
        r = await ctx.bot(GetMyStarBalance())
        return int(r.get("amount", 0))
    except Exception as e:  # noqa: BLE001
        log.info("getMyStarBalance: %s", e)
        return None


async def buy(uid: int, gift_id: str, text: str = "Подарок от бота Триумф 🏆") -> dict:
    """Покупка подарка себе: списываем звёзды со счёта, отправляем подарок, при ошибке возвращаем звёзды."""
    if not enabled():
        raise ShopError("Магазин пока пуст.")
    from .tg_methods import SendGift

    lock = _locks.setdefault(uid, asyncio.Lock())
    async with lock:
        items = await catalog(force=True)
        g = next((x for x in items if x["id"] == str(gift_id)), None)
        if not g:
            raise ShopError("Этого подарка уже нет в каталоге.")
        if g["sold_out"]:
            raise ShopError("Подарок раскуплен.")
        ref = f"{uid}-{int(time.time())}-{secrets.token_hex(3)}"
        title = f"{g['emoji']} {g['stars']} ⭐"
        ok = await ctx.db.run(lambda c: wallet.spend_gift(c, uid, g["stars"], ref, title))
        if not ok:
            raise ShopError("Недостаточно звёзд на счёте.")
        bal = await bot_balance()
        if bal is not None and bal < g["stars"]:
            await ctx.db.run(lambda c: wallet.refund_gift(c, uid, g["stars"], ref, title))
            raise ShopError("У бота временно не хватает звёзд для отправки подарка. Звёзды вернулись на ваш счёт, попробуйте позже.")
        try:
            await ctx.bot(SendGift(user_id=uid, gift_id=g["id"], text=text[:128]))
        except Exception as e:  # noqa: BLE001
            msg = str(e).splitlines()[0][:200]
            log.warning("sendGift failed: %s", e)

            def back(c):
                wallet.refund_gift(c, uid, g["stars"], ref, title)
                wallet.log_gift(c, uid, g["id"], title, g["stars"], "failed", msg)

            await ctx.db.run(back)
            raise ShopError(f"Telegram не отправил подарок ({msg}). Звёзды вернулись на ваш счёт.") from e
        await ctx.db.run(lambda c: wallet.log_gift(c, uid, g["id"], title, g["stars"], "sent"))
        new_bal = await ctx.db.run(lambda c: wallet.balance(c, uid))
        return {"gift": g, "balance": new_bal}
