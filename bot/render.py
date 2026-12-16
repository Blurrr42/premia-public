"""Текст и кнопки поста премии (без вызовов Telegram, чтобы легко тестировать)."""
from __future__ import annotations

import html
from datetime import datetime, timedelta, timezone
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from . import tz as tzm

MEDALS = ["🥇", "🥈", "🥉"]


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=False)


def fmt_dt(ts: int, a) -> str:
    off = tzm.clean((a or {}).get("tz", 0))
    zone = timezone(timedelta(hours=tzm.utc_hours(off)))
    return (
        datetime.fromtimestamp(ts, zone).strftime("%d.%m.%Y %H:%M")
        + f" ({tzm.label(off)})"
    )


def bar(share: float, width: int = 10) -> str:
    filled = max(0, min(width, round(share * width)))
    return "🟨" * filled + "⬜" * (width - filled)


def pct_text(share: float) -> str:
    p = round(share * 100, 1)
    return f"{int(p)}%" if p == int(p) else f"{p}%".replace(".", ",")


def start_link(cfg, payload: str) -> str:
    return f"https://t.me/{cfg.bot_username}?start={payload}"


def app_link(cfg, param: str) -> str:
    if cfg.webapp_shortname:
        return f"https://t.me/{cfg.bot_username}/{cfg.webapp_shortname}?startapp={param}"
    if getattr(cfg, "has_main_app", False):
        return f"https://t.me/{cfg.bot_username}?startapp={param}"
    return start_link(cfg, param)


def award_ref(a: dict) -> str:
    return a.get("code") or str(a["id"])


def open_link(cfg, a: dict) -> str:
    """В чате/канале: перекидывает в ЛС бота с payload a_<id> -> show_award -> виджет."""
    return start_link(cfg, f"a_{a['id']}")


def live_link(cfg, a: dict) -> str:
    """«Эфир»: открывает эфир в мини-приложении (или через ЛС бота)."""
    return app_link(cfg, f"l_{a['id']}")


def _app_url(cfg, path: str) -> str:
    base = (cfg.webapp_url or "").rstrip("/")
    return f"{base}/#{path}"


def plural_votes(n: int) -> str:
    n10, n100 = n % 10, n % 100
    if n10 == 1 and n100 != 11:
        return "голос"
    if 2 <= n10 <= 4 and not 12 <= n100 <= 14:
        return "голоса"
    return "голосов"


def render_post(v: dict, cfg, private: bool = False) -> tuple[str, InlineKeyboardMarkup | None]:
    a, noms = v["award"], v["nominees"]
    status, mode = a["status"], a["mode"]
    lines: list[str] = []
    icon = "🏆" if not a["official"] else "🏅"
    lines.append(f"{icon} {esc(a['title'])}")
    if a["description"]:
        lines.append(esc(a["description"]))
    lines.append("")

    if status == "cancelled":
        lines.append("❌ Премия отменена организатором")
    elif status == "draft":
        lines.append("📝 Черновик, ожидает оплаты")
    elif status == "finished":
        winners = [n for n in noms if n["is_winner"]]
        lines.append("🏁 Премия завершена")
        if len(winners) == 1:
            lines.append(f"🏆 Победитель: {esc(winners[0]['name'])}")
        elif winners:
            lines.append(
                "🏆 Победители (ничья): "
                + ", ".join(f"{esc(w['name'])}" for w in winners)
            )
        else:
            lines.append("🏆 Победитель не определён (нет голосов)")
    else:
        if mode == "vote":
            lines.append(
                "🗳 Голосуйте за лучшего кнопками ниже"
                if not a["vote_price"]
                else "💎 Выберите, за кого купить голос"
            )
        else:
            lines.append("⚖️ Победителя выберет судья")
        if a["ends_at"]:
            word = "Приём заявок до" if mode == "judge" else "До"
            lines.append(f"⏳ {word} {fmt_dt(a['ends_at'], a)}")
        if v["hidden"]:
            lines.append("🙈 Результаты откроются после завершения")
        if a["vote_price"]:
            lines.append(
                f"💎 Платные голоса: {a['vote_price']} ⭐ за голос (можно голосовать много раз)"
            )

    subs = []
    if a["require_chat"] and status == "active" and cfg.official_title:
        subs.append(esc(cfg.official_title))
    if status == "active":
        for r in v.get("reqs") or []:
            t = esc(r["title"])
            subs.append(f'<a href="https://t.me/{esc(r["username"])}">{t}</a>' if r.get("username") else t)
    if subs:
        lines.append("👥 Голосовать могут подписчики: " + ", ".join(subs))
    lines.append("")

    if status in ("active", "finished") and noms:
        show_counts = mode == "vote" and not v["hidden"]
        ordered = sorted(noms, key=lambda n: (-(n["votes"] or 0), n["id"]))
        total = v["total"] if show_counts else 0
        top = max(3, getattr(cfg, "widget_top", 10))
        shown = ordered[:top] if (show_counts and status == "active") else ordered

        for i, n in enumerate(shown):
            mark = "🏆 " if n["is_winner"] else ""
            if show_counts:
                pct = (n["votes"] / total) if total else 0
                medal = MEDALS[i] + " " if i < 3 and total and status == "active" else f"{i + 1}. "
                lines.append(
                    f"{medal}{mark}{esc(n['name'])} - {n['votes']} {plural_votes(n['votes'])}"
                )
                lines.append(f"{bar(pct)} {pct_text(pct)}")
            else:
                lines.append(f"{mark}• {esc(n['name'])}")

        if len(shown) < len(ordered):
            lines.append(f"…и ещё {len(ordered) - len(shown)} в приложении")
        if show_counts:
            lines.append("")
            lines.append(f"Всего голосов: {v['total']}")
    elif status == "active":
        lines.append("Участников пока нет")

    lines.append("")
    if a.get("show_owner", 1):
        lines.append(f"👤 Организатор: {esc(v['owner_name'])}")

    text = "\n".join(lines).strip()
    return text, post_markup(v, cfg, private)


def post_markup(v: dict, cfg, private: bool = False) -> InlineKeyboardMarkup | None:
    a, noms = v["award"], v["nominees"]
    if a["status"] in ("draft", "cancelled"):
        return None

    # Завершённая премия: строго одна кнопка «📱 Открыть» (открывает итоги)
    if a["status"] == "finished":
        if private and cfg.webapp_url:
            btn = InlineKeyboardButton(
                text="📱 Открыть",
                web_app=WebAppInfo(url=_app_url(cfg, f"/a/{a['id']}")),
            )
        else:
            btn = InlineKeyboardButton(
                text="📱 Открыть",
                url=open_link(cfg, a),
            )
        return InlineKeyboardMarkup(inline_keyboard=[[btn]])

    rows: list[list[InlineKeyboardButton]] = []

    if v["can_vote"] and a["mode"] == "vote" and a["status"] == "active":
        per_row = 1 if len(noms) <= 12 else 2
        row: list[InlineKeyboardButton] = []
        vote_icon = "⭐ " if a["vote_price"] else "🗳 "
        for n in noms:
            label = n["name"] if n["votes"] is None else f"{n['name']} · {n['votes']}"
            if len(label) > 40:
                label = label[:39] + "…"
            row.append(
                InlineKeyboardButton(
                    text=(vote_icon + label if per_row == 1 else label),
                    callback_data=f"v:{a['id']}:{n['id']}",
                )
            )
            if len(row) == per_row:
                rows.append(row)
                row = []
        if row:
            rows.append(row)

    foot: list[InlineKeyboardButton] = []

    if v["can_join"] and a["status"] == "active":
        foot.append(
            InlineKeyboardButton(
                text="➕ Участвовать",
                url=start_link(cfg, f"j_{a['id']}"),
            )
        )

    if private:
        # В ЛС бота (и в виджете): «Открыть» и «Эфир» открывают экраны мини-аппа
        if cfg.webapp_url:
            foot.append(
                InlineKeyboardButton(
                    text="🏆 Открыть",
                    web_app=WebAppInfo(url=_app_url(cfg, f"/a/{a['id']}")),
                )
            )
            if a["status"] == "active":
                foot.append(
                    InlineKeyboardButton(
                        text="📺 Эфир",
                        web_app=WebAppInfo(url=_app_url(cfg, f"/live/{a['id']}")),
                    )
                )
        else:
            foot.append(
                InlineKeyboardButton(
                    text="🏆 Открыть",
                    url=open_link(cfg, a),
                )
            )
    else:
        # В чате/канале: «Открыть» перекидывает в ЛС бота (там придёт пост + виджет),
        # «Эфир» открывает эфир в мини-аппе
        foot.append(
            InlineKeyboardButton(
                text="🏆 Открыть",
                url=open_link(cfg, a),
            )
        )
        if a["status"] == "active" and cfg.webapp_url:
            foot.append(
                InlineKeyboardButton(
                    text="📺 Эфир",
                    url=live_link(cfg, a),
                )
            )

    rows.append(foot)
    return InlineKeyboardMarkup(inline_keyboard=rows)
