"""Фоновые задачи: обновление постов, дедлайны, автобэкап, уборка черновиков."""
from __future__ import annotations

import asyncio
import logging

from . import flows, repo, render
from .ctx import ctx
from .service import AwardError

log = logging.getLogger("premia.jobs")


async def refresher() -> None:
    """Раз в пару секунд обновляет посты премий, в которых что-то изменилось."""
    while True:
        await asyncio.sleep(2)
        if not ctx.dirty:
            continue
        ids = list(ctx.dirty)
        ctx.dirty.clear()
        for aid in ids:
            try:
                await flows.refresh_award(aid)
            except Exception:  # noqa: BLE001
                log.exception("refresh failed for %s", aid)


async def process_deadlines() -> None:
    due = await ctx.db.run(lambda c: repo.due_awards(c, repo.now()))
    for a in due:
        aid = a["id"]
        try:
            if a["mode"] == "vote":
                await flows.finish_and_announce(aid)
            elif not a["end_notified"]:
                await ctx.db.run(lambda c: repo.update_award(c, aid, end_notified=1))
                ctx.mark_dirty(aid)
                await flows.safe_send(
                    a["owner_id"],
                    f"⏰ Срок премии «{render.esc(a['title'])}» вышел. Приём заявок закрыт, "
                    "самое время выбрать победителя.",
                )
                await flows.send_manage(a["owner_id"], aid)
        except AwardError:
            pass
        except Exception:  # noqa: BLE001
            log.exception("deadline failed for %s", aid)


async def ticker() -> None:
    last_cleanup = 0.0
    while True:
        await asyncio.sleep(5)
        try:
            await process_deadlines()
            if asyncio.get_event_loop().time() - last_cleanup > 3600:
                last_cleanup = asyncio.get_event_loop().time()
                n = await ctx.db.run(lambda c: repo.cleanup_drafts(c, repo.now() - 7 * 86400))
                if n:
                    log.info("removed %s old drafts", n)
        except Exception:  # noqa: BLE001
            log.exception("ticker failed")


async def auto_backup() -> None:
    hours = ctx.cfg.auto_backup_hours
    if hours <= 0:
        return
    from .handlers.admin import send_backup

    target = ctx.cfg.backup_chat_id or (min(ctx.cfg.admin_ids) if ctx.cfg.admin_ids else None)
    if not target:
        log.warning("Автобэкап включён, но нет ни BACKUP_CHAT_ID, ни ADMIN_IDS")
        return
    while True:
        await asyncio.sleep(600)
        try:
            last = int(await ctx.db.run(lambda c: repo.get_meta(c, "last_backup", "0")) or 0)
            if repo.now() - last >= hours * 3600:
                if await send_backup(target, "(автоматически)"):
                    await ctx.db.run(lambda c: repo.set_meta(c, "last_backup", str(repo.now())))
        except Exception:  # noqa: BLE001
            log.exception("auto backup failed")


async def widget_probe() -> None:
    """Раз в несколько часов проверяет, разрешает ли Telegram виджеты этому боту (тихо, тестовое сообщение сразу удаляется).
    Пока нет, кнопка виджета скрыта; как только разрешат, виджеты вернутся сами."""
    from . import wstate
    from .tg_methods import SendWidget

    if not ctx.cfg.admin_ids:
        return
    chat = min(ctx.cfg.admin_ids)
    while True:
        try:
            msg = await ctx.bot(SendWidget(chat_id=chat, html="<b>.</b>", disable_notification=True))
            wstate.mark_ok()
            try:
                await ctx.bot.delete_message(chat, msg.message_id)
            except Exception:  # noqa: BLE001
                pass
        except Exception as e:  # noqa: BLE001
            if wstate.is_not_allowed(str(e)):
                wstate.mark_unavailable()
            log.info("проверка виджетов: %s", str(e).splitlines()[0] if str(e) else e)
        await asyncio.sleep(wstate.RETRY_SECONDS)
