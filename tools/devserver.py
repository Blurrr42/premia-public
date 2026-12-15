"""Локальный сервер для просмотра мини-приложения БЕЗ Telegram и без интернета.

Запуск:  python tools/devserver.py   затем откройте http://localhost:8099/?dev=1
(dev=1 - это вход под пользователем с id 1, он администратор). Используется поддельный бот.
Если aiogram не установлен, подставляется заглушка из tests/stubs.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import re
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
try:
    import aiogram  # noqa: F401
except ImportError:
    sys.path.insert(0, str(ROOT / "tests" / "stubs"))

from bot import repo, service  # noqa: E402
from bot.config import Config  # noqa: E402
from bot.ctx import ctx  # noqa: E402
from bot.db import Database  # noqa: E402
from bot.webapp import api  # noqa: E402
from bot.webapp.auth import validate_init_data  # noqa: E402
from bot.service import AwardError  # noqa: E402

STATIC = ROOT / "bot" / "webapp" / "static"
TOKEN = "123456:TEST-TOKEN"


class O:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def tiny_jpeg() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (255, 210, 31)).save(buf, "JPEG")
    return buf.getvalue()


class FakeBot:
    def __init__(self):
        self.sent: list[tuple] = []
        self.n = 100

    async def get_chat_member(self, chat, uid):
        return O(status="member")

    async def send_message(self, chat_id, text, **kw):
        self.n += 1
        self.sent.append((chat_id, text))
        return O(chat=O(id=chat_id), message_id=self.n)

    async def create_invoice_link(self, **kw):
        return "https://t.me/$fake_invoice"

    async def save_prepared_inline_message(self, **kw):
        return O(id="prepared-1")

    async def send_photo(self, chat_id, photo, **kw):
        self.n += 1
        return O(photo=[O(file_id=f"FILE{self.n}")], message_id=self.n, chat=O(id=chat_id))

    async def delete_message(self, *a, **kw):
        return True

    async def get_user_profile_photos(self, uid, limit=1):
        return O(total_count=0 if uid >= 9000 else 1)  # id >= 9000 имитируют пустые аккаунты-ботов

    async def get_file(self, file_id):
        return O(file_path=file_id)

    async def download_file(self, path):
        return io.BytesIO(tiny_jpeg())

    async def edit_message_text(self, **kw):
        return True

    async def send_invoice(self, **kw):
        return True

    async def pin_chat_message(self, *a, **kw):
        return True


def setup(db_path: str | None = None) -> None:
    cfg = Config(bot_token=TOKEN, admin_ids={1}, price_stars=1, db_path=db_path or str(Path(tempfile.mkdtemp()) / "dev.db"),
                 bot_username="premia_dev_bot", official_chat_id=-100123, official_title="Тестовый канал",
                 official_username="test_channel", max_nominees=30)
    ctx.cfg = cfg
    ctx.db = Database(cfg.db_path)
    ctx.bot = FakeBot()


def _compile_routes():
    out = []
    for method, path, fn in api.ROUTES:
        rx = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", path) + "$")
        out.append((method, rx, fn))
    return out


ROUTES = _compile_routes()
LOOP = asyncio.new_event_loop()
threading.Thread(target=LOOP.run_forever, daemon=True).start()


def run(coro):
    return asyncio.run_coroutine_threadsafe(coro, LOOP).result(30)


def read_multipart(headers, body: bytes) -> bytes:
    ctype = headers.get("Content-Type", "")
    boundary = ctype.split("boundary=")[1].encode()
    for part in body.split(b"--" + boundary):
        if b"filename=" in part:
            data = part.split(b"\r\n\r\n", 1)[1]
            return data[:-2] if data.endswith(b"\r\n") else data
    return b""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, status, body: bytes, ctype="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, obj):
        self._send(status, json.dumps(obj, ensure_ascii=False).encode())

    def _auth(self, q) -> int:
        init = self.headers.get("X-Init-Data") or (q.get("auth") or [""])[0]
        user = validate_init_data(init, TOKEN)
        if not user:
            dev = self.headers.get("X-Dev-User") or (q.get("dev") or [""])[0]
            if dev.isdigit():
                user = {"id": int(dev), "first_name": f"Тест{dev}"}
        if not user:
            raise api.ApiError(401, "Откройте приложение из Telegram")
        run(ctx.db.run(lambda c: repo.upsert_user(c, user["id"], user.get("username"), user.get("first_name"))))
        return user["id"]

    def handle_any(self, method):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        path = u.path
        if method == "GET" and path in ("/", "/index.html"):
            return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
        if method == "GET" and path.startswith("/static/"):
            f = STATIC / path[len("/static/"):]
            if f.is_file():
                ct = {".js": "text/javascript", ".css": "text/css"}.get(f.suffix, "application/octet-stream")
                return self._send(200, f.read_bytes(), ct)
            return self._send(404, b"")
        if path.startswith("/dev/pay/"):  # имитация успешной оплаты
            aid = int(path.rsplit("/", 1)[1])
            run(ctx.db.run(lambda c: service.activate(c, aid, 1)))
            return self._json(200, {"ok": True})
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            uid = self._auth(q)
            if method == "POST" and path == "/api/upload":
                return self._json(200, run(api.upload(uid, read_multipart(self.headers, raw))))
            m = re.match(r"^/api/nphoto/(\d+)$", path)
            if method == "GET" and m:
                return self._send(200, run(api.nominee_photo(uid, int(m.group(1)))), "image/jpeg")
            for meth, rx, fn in ROUTES:
                mm = rx.match(path)
                if meth == method and mm:
                    body = json.loads(raw) if raw else {}
                    flat = {k: v[0] for k, v in q.items()}
                    return self._json(200, run(fn(uid, mm.groupdict(), flat, body)))
            return self._json(404, {"error": "not found"})
        except api.ApiError as e:
            return self._json(e.status, {"error": e.message})
        except AwardError as e:
            return self._json(400, {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            import traceback

            traceback.print_exc()
            return self._json(500, {"error": f"{type(e).__name__}: {e}"})

    def do_GET(self):
        self.handle_any("GET")

    def do_POST(self):
        self.handle_any("POST")

    def do_DELETE(self):
        self.handle_any("DELETE")


def serve(port: int = 8099, db_path: str | None = None) -> ThreadingHTTPServer:
    setup(db_path)
    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    return srv


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8099"))
    srv = serve(port)
    print(f"Откройте http://localhost:{port}/?dev=1  (Ctrl+C для остановки)")
    srv.serve_forever()
