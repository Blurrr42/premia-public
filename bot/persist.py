"""Защита от потери базы: свежая копия хранится в закреплённом сообщении Telegram и сама возвращается при пустой базе.

Если на Railway не подключён Volume, файл базы стирается при каждом деплое. Тогда при запуске бот находит
закреплённый бэкап в чате администратора (или в BACKUP_CHAT_ID), скачивает его и восстанавливает все премии.
"""
from __future__ import annotations

import asyncio
import gzip
import logging
import os
import tempfile
from datetime import datetime, timezone

from aiogram.types import BufferedInputFile, InputMediaDocument

from . import repo
from .ctx import ctx

log = logging.getLogger("premia.persist")
_msg: tuple[int, int] | None = None  # (chat_id, message_id) закреплённой копии
MIN_GAP = 600  # не чаще раза в 10 минут


def target() -> int | None:
    return ctx.cfg.backup_chat_id or (min(ctx.cfg.admin_ids) if ctx.cfg.admin_ids else None)


async def _find_pinned(chat: int):
    try:
        info = await ctx.bot.get_chat(chat)
    except Exception as e:  # noqa: BLE001
        log.info("не удалось прочитать чат бэкапа: %s", e)
        return None
    pm = getattr(info, "pinned_message", None)
    if pm and getattr(pm, "document", None) and (pm.document.file_name or "").startswith("premia-"):
        return pm
    return None


async def restore_if_empty() -> bool:
    """Если база пустая, а в чате есть закреплённый бэкап, восстанавливаем из него."""
    chat = target()
    if not chat:
        return False
    s = await ctx.db.run(repo.stats)
    if s["users"] or s["awards"]:
        return False
    pm = await _find_pinned(chat)
    if not pm:
        return False
    doc = pm.document
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(suffix=".upload")
        os.close(fd)
        await ctx.bot.download(doc.file_id, destination=tmp)
        path = tmp
        with open(tmp, "rb") as f:
            head = f.read(2)
        if head == b"\x1f\x8b":
            path = tmp + ".db"
            with gzip.open(tmp, "rb") as src, open(path, "wb") as dst:
                dst.write(src.read())
        info = await asyncio.to_thread(ctx.db.restore_from, path)
    except Exception:  # noqa: BLE001
        log.exception("автовосстановление не удалось")
        return False
    finally:
        for p in filter(None, (tmp, (tmp or "") + ".db")):
            if os.path.exists(p):
                os.remove(p)
    global _msg
    _msg = (chat, pm.message_id)
    log.warning("База была пустой и восстановлена из закреплённого бэкапа: %s", info)
    for admin in ctx.cfg.admin_ids:
        try:
            await ctx.bot.send_message(admin, f"♻️ База была пустой (вероятно, не подключён постоянный диск), "
                                              f"я восстановил её из закреплённого бэкапа. {info}")
        except Exception:  # noqa: BLE001
            pass
    return True


async def push() -> bool:
    """Обновляет закреплённую копию базы (редактирует то же сообщение, новых не плодит)."""
    global _msg
    chat = target()
    if not chat:
        return False
    s = await ctx.db.run(repo.stats)
    if not s["users"] and not s["awards"]:
        return False  # пустую базу не сохраняем, чтобы не затереть хорошую копию
    data = await asyncio.to_thread(ctx.db.backup_bytes)
    name = f"premia-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M')}.db"
    if len(data) > 45 * 1024 * 1024:
        data, name = gzip.compress(data), name + ".gz"
    if len(data) > 45 * 1024 * 1024:
        return False
    caption = f"💾 Актуальная копия базы (обновляется сама)\nПользователей: {s['users']}, премий: {s['awards']}, голосов: {s['votes']}"
    if _msg is None:
        pm = await _find_pinned(chat)
        if pm:
            _msg = (chat, pm.message_id)
    if _msg:
        try:
            await ctx.bot.edit_message_media(
                media=InputMediaDocument(media=BufferedInputFile(data, filename=name), caption=caption),
                chat_id=_msg[0], message_id=_msg[1],
            )
            return True
        except Exception as e:  # noqa: BLE001
            if "not modified" in str(e).lower():
                return True
            log.info("не удалось обновить закреплённую копию, отправляю новую: %s", e)
    m = await ctx.bot.send_document(chat, BufferedInputFile(data, filename=name), caption=caption, disable_notification=True)
    try:
        await ctx.bot.pin_chat_message(chat, m.message_id, disable_notification=True)
    except Exception as e:  # noqa: BLE001
        log.warning("не удалось закрепить копию базы: %s", e)
    _msg = (chat, m.message_id)
    return True


async def loop() -> None:
    """Раз в 2 минуты проверяет, изменились ли данные, и не чаще раза в 10 минут обновляет копию."""
    last_fp, last_push = None, 0.0
    while True:
        await asyncio.sleep(120)
        try:
            s = await ctx.db.run(repo.stats)
            fp = (s["users"], s["awards"], s["votes"], s["active"], s["finished"])
            if fp != last_fp and asyncio.get_event_loop().time() - last_push >= MIN_GAP:
                if await push():
                    last_fp, last_push = fp, asyncio.get_event_loop().time()
        except Exception:  # noqa: BLE001
            log.exception("pinned backup failed")
