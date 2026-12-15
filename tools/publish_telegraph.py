"""Публикует docs/telegraph.md на telegra.ph и печатает ссылку.

Запуск (нужен интернет, только стандартная библиотека Python):
    python tools/publish_telegraph.py
    python tools/publish_telegraph.py --token ВАШ_ТОКЕН   # чтобы обновлять ту же страницу, смотрите вывод

Скрипт создаёт аккаунт Telegraph, сохраняет токен в docs/.telegraph_token (в git он не попадёт) и
публикует страницу. Если токен уже сохранён, он используется повторно.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "docs" / "telegraph.md"
TOKEN_FILE = ROOT / "docs" / ".telegraph_token"
API = "https://api.telegra.ph/"

INLINE = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\))")


def inline_nodes(text: str) -> list:
    out: list = []
    for part in INLINE.split(text):
        if not part:
            continue
        if part.startswith("**"):
            out.append({"tag": "strong", "children": [part[2:-2]]})
        elif part.startswith("`"):
            out.append({"tag": "code", "children": [part[1:-1]]})
        elif part.startswith("["):
            label, url = re.match(r"\[([^\]]+)\]\(([^)]+)\)", part).groups()
            out.append({"tag": "a", "attrs": {"href": url}, "children": [label]})
        else:
            out.append(part)
    return out


def markdown_to_nodes(md: str) -> tuple[str, list]:
    title = "Документация"
    nodes: list = []
    items: list = []

    def flush():
        nonlocal items
        if items:
            nodes.append({"tag": "ul", "children": items})
            items = []

    for raw in md.splitlines():
        line = raw.rstrip()
        if line.startswith("# "):
            title = line[2:].strip()
        elif line.startswith("### "):
            flush()
            nodes.append({"tag": "h4", "children": inline_nodes(line[4:])})
        elif line.startswith("## "):
            flush()
            nodes.append({"tag": "h3", "children": inline_nodes(line[3:])})
        elif line.startswith("- "):
            items.append({"tag": "li", "children": inline_nodes(line[2:])})
        elif line.startswith("> "):
            flush()
            nodes.append({"tag": "blockquote", "children": inline_nodes(line[2:])})
        elif not line.strip():
            flush()
        else:
            flush()
            nodes.append({"tag": "p", "children": inline_nodes(line)})
    flush()
    return title, nodes


def call(method: str, **params) -> dict:
    data = urllib.parse.urlencode({k: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for k, v in params.items()}).encode()
    with urllib.request.urlopen(urllib.request.Request(API + method, data=data), timeout=30) as r:
        res = json.load(r)
    if not res.get("ok"):
        sys.exit(f"Telegraph вернул ошибку: {res}")
    return res["result"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--token")
    ap.add_argument("--author", default="Триумф")
    args = ap.parse_args()
    token = args.token or (TOKEN_FILE.read_text().strip() if TOKEN_FILE.exists() else "")
    if not token:
        acc = call("createAccount", short_name="Triumph", author_name=args.author)
        token = acc["access_token"]
        TOKEN_FILE.write_text(token)
        print("Создан аккаунт Telegraph, токен сохранён в docs/.telegraph_token")
    title, nodes = markdown_to_nodes(SRC.read_text(encoding="utf-8"))
    page = call("createPage", access_token=token, title=title, author_name=args.author, content=nodes, return_content="false")
    print("Готово:", page["url"])


if __name__ == "__main__":
    main()
