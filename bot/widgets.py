"""HTML-виджеты Telegram (Bot API 10.4): живой топ участников по голосам.

Виджет - маленький HTML-документ (до 32 КБ, после zlib до 4 КБ). Его код не меняется после отправки,
меняется только состояние chat_data (до 1024 байт), которое бот обновляет методом editMessageWidgetData.
Поэтому в виджете лежит одна неизменная вёрстка, а топ приходит данными. В продакшене виджеты работают
только в личном чате с ботом, поэтому в каналы и группы уходит обычный текстовый пост.
"""
from __future__ import annotations

import json
import re
import zlib

MAX_DATA_BYTES = 1000  # лимит Telegram 1024 байта, оставляем запас

HTML = """<style>
body{margin:0;background:#0a0a0a;color:#f6f4ec;font:14px system-ui,sans-serif}
#w{padding:12px}
h1{margin:0;font-size:16px;color:#ffd21f}
.s{margin:2px 0 8px;font-size:11px;color:#8f8d84}
.r{position:relative;height:30px;margin:5px 0;background:#161616;border-radius:9px;overflow:hidden}
.b{position:absolute;left:0;top:0;bottom:0;background:#ffd21f40}
.t{position:absolute;left:9px;right:9px;top:0;bottom:0;display:flex;align-items:center;justify-content:space-between}
.n{overflow:hidden;white-space:nowrap;text-overflow:ellipsis;font-weight:600}
.v{margin-left:8px;color:#ffd21f;font-weight:800}
.w .b{background:#ffd21f99}
</style>
<div id="w"></div>
<script>
var W=window.TelegramWidget;
function E(c,t){var e=document.createElement('div');e.className=c;if(t!=null)e.textContent=t;return e}
function R(){
var d=null;try{d=JSON.parse(W.chatData)}catch(e){}
var w=document.getElementById('w');w.textContent='';
if(!d){w.appendChild(E('s','...'));return}
var h=E('','');h.style.cssText='font-size:16px;font-weight:800;color:#ffd21f';h.textContent='🏆 '+d.t;w.appendChild(h);
w.appendChild(E('s',d.s));
var m=1;d.n.forEach(function(x){if(x[1]>m)m=x[1]});
d.n.forEach(function(x,i){
var r=E('r'+(x[2]?' w':''),null),b=E('b',null),t=E('t',null);
b.style.width=(x[1]==null?0:Math.round(x[1]/m*100))+'%';
t.appendChild(E('n',(x[2]?'👑 ':(i+1)+'. ')+x[0]));
t.appendChild(E('v',x[1]==null?'?':x[1]));
r.appendChild(b);r.appendChild(t);w.appendChild(r)})}
R();W.onEvent('chatDataChanged',R);
</script>"""


def html_size() -> tuple[int, int]:
    """(размер HTML в байтах, размер после zlib уровня 9). Лимиты Telegram: 32768 и 4096."""
    raw = HTML.encode("utf-8")
    return len(raw), len(zlib.compress(raw, 9))


def _clip(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _plural(n: int) -> str:
    a, b = n % 10, n % 100
    if a == 1 and b != 11:
        return "голос"
    if 2 <= a <= 4 and not 12 <= b <= 14:
        return "голоса"
    return "голосов"


def top_rows(v: dict, top_n: int) -> list[list]:
    a, noms = v["award"], list(v["nominees"])
    hidden = bool(v.get("hidden"))
    if a["mode"] == "vote" and not hidden:
        noms.sort(key=lambda n: (-(n["votes"] or 0), n["id"]))
    elif a["status"] == "finished":
        noms.sort(key=lambda n: (not n["is_winner"], n["id"]))
    rows = []
    for n in noms[:top_n]:
        rows.append([n["name"], None if hidden else n["votes"], 1 if n["is_winner"] else 0])
    return rows


def status_line(v: dict, shown: int) -> str:
    a = v["award"]
    total_noms = len(v["nominees"])
    if a["status"] == "finished":
        head = "Завершена"
    elif v.get("hidden"):
        head = "Идёт · результаты скрыты"
    elif a["mode"] == "vote":
        head = f"Идёт · {v['total']} {_plural(v['total'])}"
    else:
        head = "Идёт · выбирает судья"
    if total_noms > shown:
        head += f" · топ {shown} из {total_noms}"
    return head


def build_data(v: dict, top_n: int = 10) -> str:
    """JSON состояния виджета не длиннее 1000 байт: при нехватке места режем имена, потом строки."""
    rows = top_rows(v, top_n)
    title_len, name_len = 40, 22
    while True:
        data = {
            "t": _clip(v["award"]["title"], title_len),
            "s": status_line(v, len(rows)),
            "n": [[_clip(r[0], name_len), r[1], r[2]] for r in rows],
        }
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        if len(raw.encode("utf-8")) <= MAX_DATA_BYTES:
            return raw
        if name_len > 10:
            name_len -= 3
            title_len = max(20, title_len - 3)
        elif len(rows) > 3:
            rows = rows[:-1]
        else:
            return json.dumps({"t": "Премия", "s": "", "n": []}, ensure_ascii=False)


def caption(v: dict, top_n: int = 10) -> str:
    """Текст для приложений без поддержки виджетов (до 1024 символов)."""
    rows = top_rows(v, top_n)
    lines = [f"🏆 {_clip(v['award']['title'], 60)}", status_line(v, len(rows))]
    for i, r in enumerate(rows, 1):
        votes = "" if r[1] is None else f" - {r[1]}"
        lines.append(f"{'👑' if r[2] else str(i) + '.'} {_clip(r[0], 30)}{votes}")
    return "\n".join(lines)[:1000]
