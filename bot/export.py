"""Экспорт результатов премии: таблица CSV и картинка с пьедесталом для репоста."""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import tz as tz_mod
from .service import AwardError

FONTS = Path(__file__).parent / "assets" / "fonts"
W, H = 1080, 1350

GOLD = (255, 210, 31)
SILVER = (196, 202, 214)
BRONZE = (205, 127, 50)
WHITE = (245, 246, 248)
MUTED = (150, 155, 166)
PLACE_COLORS = [GOLD, SILVER, BRONZE]


def check_exportable(v: dict) -> None:
    a = v["award"]
    if a["status"] not in ("active", "finished"):
        raise AwardError("Экспорт доступен для идущих и завершённых премий")
    if a["status"] == "active" and v["hidden"]:
        raise AwardError("Результаты скрыты до завершения премии. Экспорт станет доступен после неё.")


def ranked(v: dict) -> list[dict]:
    """Участники по убыванию голосов с местами (при равенстве место общее)."""
    noms = [dict(n) for n in v["nominees"]]
    if v["award"]["mode"] != "vote":
        noms.sort(key=lambda n: (not n.get("is_winner"), n["id"]))
        for n in noms:
            n["place"] = 1 if n.get("is_winner") else None
        return noms
    noms.sort(key=lambda n: (-(n["votes"] or 0), n["id"]))
    place, prev = 0, None
    for i, n in enumerate(noms, 1):
        if n["votes"] != prev:
            place, prev = i, n["votes"]
        n["place"] = place
    return noms


def _when(a: dict, ts: int | None) -> str:
    if not ts:
        return ""
    off = tz_mod.clean(a.get("tz", 0))
    d = datetime.fromtimestamp(ts, timezone.utc) + timedelta(hours=3 + off)
    return d.strftime("%d.%m.%Y %H:%M") + f" ({tz_mod.label(off)})"


def build_csv(v: dict) -> bytes:
    check_exportable(v)
    a = v["award"]
    total = v["total"] or 0
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    vote = a["mode"] == "vote"
    w.writerow(["Место", "Участник", "Описание", "Голоса", "Доля, %", "Победитель"] if vote
               else ["Место", "Участник", "Описание", "Победитель"])
    for n in ranked(v):
        win = "да" if n.get("is_winner") else ""
        if vote:
            share = f"{n['votes'] / total * 100:.1f}".replace(".", ",") if total else "0"
            w.writerow([n["place"], n["name"], n.get("description") or "", n["votes"], share, win])
        else:
            w.writerow([n["place"] or "", n["name"], n.get("description") or "", win])
    if vote:
        w.writerow([])
        w.writerow(["", "Всего голосов", "", total])
    return ("﻿" + buf.getvalue()).encode("utf-8")  # BOM, чтобы Excel открыл кириллицу


def safe_name(title: str, aid: int) -> str:
    base = re.sub(r"[^\w\-]+", "_", title, flags=re.UNICODE).strip("_")[:40] or "premia"
    return f"{base}_{aid}"


# ---------- картинка ----------
def _font(bold: bool, size: int):
    from PIL import ImageFont

    return ImageFont.truetype(str(FONTS / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")), size)


def _wrap(draw, text: str, font, width: int, lines: int) -> list[str]:
    words, out, cur = text.split(), [], ""
    for wd in words:
        t = (cur + " " + wd).strip()
        if draw.textlength(t, font=font) <= width:
            cur = t
            continue
        if cur:
            out.append(cur)
        cur = wd
        while draw.textlength(cur, font=font) > width and len(cur) > 1:  # одно очень длинное слово
            cut = len(cur)
            while cut > 1 and draw.textlength(cur[:cut], font=font) > width:
                cut -= 1
            out.append(cur[:cut])
            cur = cur[cut:]
    if cur:
        out.append(cur)
    if len(out) > lines:
        out = out[:lines]
        last = out[-1]
        while last and draw.textlength(last + "…", font=font) > width:
            last = last[:-1]
        out[-1] = last.rstrip() + "…"
    return out or [""]


def _center(draw, x, y, text, font, fill):
    draw.text((x - draw.textlength(text, font=font) / 2, y), text, font=font, fill=fill)


def _crown(draw, cx, y, color):
    pts = [(-34, 40), (-42, 4), (-18, 22), (0, -8), (18, 22), (42, 4), (34, 40)]
    draw.polygon([(cx + dx, y + dy) for dx, dy in pts], fill=color)


def build_png(v: dict, photos: dict | None = None, username: str = "") -> bytes:
    """photos: {id участника: байты картинки}, username: имя бота без @."""
    from PIL import Image, ImageDraw

    check_exportable(v)
    a = v["award"]
    vote = a["mode"] == "vote"
    total = v["total"] or 0
    noms = ranked(v)

    img = Image.new("RGB", (W, H), (12, 13, 17))
    px = img.load()
    for y in range(H):  # мягкий вертикальный градиент
        k = y / H
        row = (int(22 - 10 * k), int(24 - 11 * k), int(32 - 15 * k))
        for x in range(0, W):
            px[x, y] = row
    glow = Image.new("RGB", (W, H), (0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((W / 2 - 520, -380, W / 2 + 520, 420), fill=(70, 56, 8))
    from PIL import ImageChops, ImageFilter
    img = ImageChops.add(img, glow.filter(ImageFilter.GaussianBlur(160)))
    d = ImageDraw.Draw(img)

    f_label, f_title, f_sub = _font(True, 26), _font(True, 56), _font(False, 28)
    label = "ИТОГИ ПРЕМИИ" if a["status"] == "finished" else "ТЕКУЩИЕ РЕЗУЛЬТАТЫ"
    d.text((72, 70), label, font=f_label, fill=GOLD)
    y = 118
    for line in _wrap(d, a["title"], f_title, W - 144, 2):
        d.text((72, y), line, font=f_title, fill=WHITE)
        y += 68
    sub = [f"Голосов: {total}" if vote else "Победитель выбран судьёй", f"Участников: {len(noms)}"]
    when = _when(a, a.get("finished_at") or a.get("ends_at")) if a["status"] == "finished" else ""
    if when:
        sub.append(when)
    d.text((72, y + 6), "  ·  ".join(sub), font=f_sub, fill=MUTED)

    if not noms:
        _center(d, W / 2, 640, "Участников пока нет", _font(True, 44), MUTED)
    elif vote and total == 0:
        _center(d, W / 2, 640, "Пока никто не проголосовал", _font(True, 44), MUTED)
    elif vote:
        _podium(img, d, noms[:3], total, base_y=880, photos=photos or {})
        _rows(img, d, noms[3:], total, y0=940, limit=3, photos=photos or {})
    else:
        _judge(d, noms)

    _center(d, W / 2, H - 92, "Триумф  ·  премии в Telegram", _font(False, 24), MUTED)
    if username:
        _center(d, W / 2, H - 58, "@" + username.lstrip("@"), _font(True, 30), GOLD)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


def _plural(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "участник"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "участника"
    return "участников"


def _avatar(img, d, cx, cy, r, name, photo, color):
    """Круглая аватарка: фото участника или буква на цветном фоне."""
    from PIL import Image, ImageDraw

    d.ellipse((cx - r - 4, cy - r - 4, cx + r + 4, cy + r + 4), fill=color)
    ph = None
    if photo:
        try:
            ph = Image.open(io.BytesIO(photo)).convert("RGB")
        except Exception:  # noqa: BLE001
            ph = None
    if ph is not None:
        side = min(ph.size)
        ph = ph.crop(((ph.width - side) // 2, (ph.height - side) // 2, (ph.width + side) // 2, (ph.height + side) // 2)).resize((2 * r, 2 * r))
        mask = Image.new("L", (2 * r, 2 * r), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, 2 * r - 1, 2 * r - 1), fill=255)
        img.paste(ph, (cx - r, cy - r), mask)
    else:
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(40, 43, 54))
        f = _font(True, int(r * 1.1))
        ch = (name or "?").strip()[:1].upper()
        _center(d, cx, cy - int(r * .72), ch, f, color)


def _podium(img, d, top, total, base_y, photos):
    f_votes, f_name, f_num = _font(True, 40), _font(True, 30), _font(True, 96)
    heights = {1: 300, 2: 220, 3: 160}
    col_w, gap = 290, 24
    x0 = (W - (3 * col_w + 2 * gap)) // 2
    order = [1, 0, 2]  # 2-е место слева, 1-е в центре, 3-е справа
    for slot, idx in enumerate(order):
        if idx >= len(top):
            continue
        n = top[idx]
        rank = min(n["place"], 3)
        color = PLACE_COLORS[rank - 1]
        h = heights[idx + 1]
        x = x0 + slot * (col_w + gap)
        top_y = base_y - h
        d.rounded_rectangle((x, top_y, x + col_w, base_y), radius=26, fill=tuple(int(c * .32) for c in color), outline=color, width=3)
        d.rounded_rectangle((x + 8, top_y + 8, x + col_w - 8, top_y + 26), radius=9, fill=tuple(int(c * .55) for c in color))
        _center(d, x + col_w / 2, top_y + (h - 96) / 2 + 14, str(n["place"]), f_num, color)
        _center(d, x + col_w / 2, top_y - 56, f"{n['votes']}", f_votes, color)
        lines = _wrap(d, n["name"], f_name, col_w, 2)
        ny = top_y - 56 - 8 - 38 * len(lines)
        ar = 52 if idx == 0 else 44
        ay = ny - ar - 14
        _avatar(img, d, int(x + col_w / 2), ay, ar, n["name"], photos.get(n["id"]), color)
        for i, ln in enumerate(lines):
            _center(d, x + col_w / 2, ny + i * 38, ln, f_name, WHITE)
        if n["place"] == 1 and idx == 0:
            _crown(d, x + col_w / 2, ay - ar - 34, GOLD)


def _rows(img, d, rest, total, y0, limit, photos):
    f_name, f_val, f_pct = _font(True, 32), _font(True, 32), _font(False, 24)
    for i, n in enumerate(rest[:limit]):
        y = y0 + i * 82
        share = n["votes"] / total if total else 0
        d.text((72, y + 4), f"{n['place']}", font=f_val, fill=MUTED)
        _avatar(img, d, 168, y + 26, 24, n["name"], photos.get(n["id"]), (70, 74, 88))
        name = _wrap(d, n["name"], f_name, 580, 1)[0]
        d.text((214, y), name, font=f_name, fill=WHITE)
        val = f"{n['votes']}"
        d.text((W - 72 - d.textlength(val, font=f_val), y), val, font=f_val, fill=GOLD)
        pct = f"{share * 100:.1f}%".replace(".", ",")
        d.text((W - 72 - d.textlength(val, font=f_val) - 20 - d.textlength(pct, font=f_pct), y + 6), pct, font=f_pct, fill=MUTED)
        d.rounded_rectangle((214, y + 56, W - 72, y + 64), radius=4, fill=(44, 47, 58))
        if share:
            d.rounded_rectangle((214, y + 56, 214 + max(10, int((W - 286) * share)), y + 64), radius=4, fill=GOLD)
    extra = len(rest) - limit
    if extra > 0:
        d.text((214, y0 + limit * 82), f"и ещё {extra} {_plural(extra)}", font=_font(False, 26), fill=MUTED)


def _judge(d, noms):
    wins = [n for n in noms if n.get("is_winner")]
    y = 430
    if wins:
        n = wins[0]
        d.rounded_rectangle((72, y, W - 72, y + 300), radius=34, fill=(60, 50, 10), outline=GOLD, width=4)
        _crown(d, W / 2, y + 28, GOLD)
        for i, ln in enumerate(_wrap(d, n["name"], _font(True, 60), W - 200, 2)):
            _center(d, W / 2, y + 100 + i * 72, ln, _font(True, 60), WHITE)
        y += 340
    f = _font(True, 32)
    for n in [x for x in noms if not x.get("is_winner")][:6]:
        d.text((90, y), _wrap(d, n["name"], f, W - 180, 1)[0], font=f, fill=MUTED)
        y += 60
