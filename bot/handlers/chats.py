"""Запоминаем группы и каналы, куда добавили бота (для публикации сразу в несколько чатов)."""
from __future__ import annotations

from aiogram import Router
from aiogram.types import ChatMemberUpdated

from .. import repo
from ..ctx import ctx

router = Router(name="chats")


@router.my_chat_member()
async def on_my_chat_member(ev: ChatMemberUpdated):
    chat = ev.chat
    if chat.type == "private":
        return
    status = ev.new_chat_member.status
    if status in ("member", "administrator"):
        by = ev.from_user.id if ev.from_user and not ev.from_user.is_bot else None
        await ctx.db.run(lambda c: repo.upsert_chat(c, chat.id, chat.title, chat.type, chat.username, by))
    else:
        await ctx.db.run(lambda c: repo.deactivate_chat(c, chat.id))
