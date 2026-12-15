"""Inline-режим: отправка премий в любой чат через @бот."""
from __future__ import annotations

import re

from aiogram import Router
from aiogram.types import (
    ChosenInlineResult,
    InlineQuery,
    InlineQueryResultArticle,
    InlineQueryResultsButton,
    InputTextMessageContent,
)

from .. import flows, render, repo, service
from ..ctx import ctx

router = Router(name="inline")


def _article(v: dict) -> InlineQueryResultArticle:
    a = v["award"]
    text, kb = render.render_post(v, ctx.cfg)
    mode = "Голосование" if a["mode"] == "vote" else "Судья"
    state = "завершена" if a["status"] == "finished" else "идёт"
    return InlineQueryResultArticle(
        id=f"a{a['id']}",
        title=a["title"][:60],
        description=f"{mode} · {len(v['nominees'])} участн. · {state} · код {a['code']}",
        input_message_content=InputTextMessageContent(
            message_text=text, parse_mode="HTML", link_preview_options=flows.NO_PREVIEW
        ),
        reply_markup=kb,
    )


@router.inline_query()
async def on_inline(q: InlineQuery):
    text = (q.query or "").strip()
    uid = q.from_user.id

    def load(c):
        out = []
        if re.fullmatch(r"[A-Za-z0-9]{6}", text):
            a = repo.get_award_by_code(c, text)
            if a:
                v = service.build_view(c, a["id"], uid)
                if v and a["status"] in ("active", "finished"):
                    out.append(v)
                    return out
        if text[:1].lower() == "a" and text[1:].isdigit():
            v = service.build_view(c, int(text[1:]), uid)
            if v and v["award"]["status"] in ("active", "finished"):
                out.append(v)
            return out
        if text:
            rows = repo.search_active(c, text, 15)
        else:
            rows = repo.active_by_owner(c, uid, 20)
        for r in rows:
            v = service.build_view(c, r["id"], uid)
            if v:
                out.append(v)
        return out

    views = await ctx.db.run(load)
    results = [_article(v) for v in views]
    await q.answer(
        results,
        cache_time=0,
        is_personal=True,
        button=InlineQueryResultsButton(text="➕ Создать премию", start_parameter="new"),
    )


@router.chosen_inline_result()
async def on_chosen(r: ChosenInlineResult):
    """Приходит, если в BotFather включён /setinlinefeedback. Позволяет обновлять посты в чатах."""
    if not r.inline_message_id or not r.result_id.startswith("a"):
        return
    aid = int(r.result_id[1:])
    await ctx.db.run(lambda c: repo.add_post(c, aid, inline_id=r.inline_message_id))
