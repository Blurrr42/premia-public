"""Веб-сервер: статические файлы мини-приложения и REST API (aiohttp)."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from aiohttp import web

from .. import repo
from ..ctx import ctx
from ..service import AwardError
from . import api
from .auth import validate_init_data

log = logging.getLogger("premia.web")
STATIC = Path(__file__).parent / "static"
DEV_MODE = os.getenv("DEV_MODE", "").strip() == "1"  # только для локальной отладки, не включайте на Railway


async def authenticate(request: web.Request) -> int:
    init = request.headers.get("X-Init-Data") or request.query.get("auth", "")
    user = validate_init_data(init, ctx.cfg.bot_token)
    dev = request.headers.get("X-Dev-User") or request.query.get("dev", "")
    if not user and DEV_MODE and dev.isdigit():
        user = {"id": int(dev), "first_name": "Dev"}
    if not user:
        raise api.ApiError(401, "Откройте приложение из Telegram")
    uid = user["id"]
    banned = await ctx.db.run(
        lambda c: bool((repo.upsert_user(c, uid, user.get("username"), user.get("first_name")) or {}).get("banned"))
    )
    if banned and uid not in ctx.cfg.admin_ids:
        raise api.ApiError(403, "Доступ ограничен")
    return uid


def wrap(fn):
    async def handler(request: web.Request) -> web.Response:
        try:
            uid = await authenticate(request)
            body = {}
            if request.method in ("POST", "PUT", "PATCH") and request.can_read_body:
                try:
                    body = await request.json()
                except ValueError:
                    raise api.ApiError(400, "Некорректный JSON") from None
                if not isinstance(body, dict):
                    raise api.ApiError(400, "Некорректный JSON")
            data = await fn(uid, dict(request.match_info), dict(request.query), body)
            return web.json_response(data)
        except api.ApiError as e:
            return web.json_response({"error": e.message}, status=e.status)
        except AwardError as e:
            return web.json_response({"error": str(e)}, status=400)
        except Exception:  # noqa: BLE001
            log.exception("API error on %s", request.path)
            return web.json_response({"error": "Внутренняя ошибка сервера"}, status=500)

    return handler


async def upload_handler(request: web.Request) -> web.Response:
    try:
        uid = await authenticate(request)
        reader = await request.multipart()
        field = await reader.next()
        if field is None:
            raise api.ApiError(400, "Нет файла")
        data = bytes(await field.read(decode=False))
        return web.json_response(await api.upload(uid, data))
    except api.ApiError as e:
        return web.json_response({"error": e.message}, status=e.status)
    except Exception:  # noqa: BLE001
        log.exception("upload error")
        return web.json_response({"error": "Внутренняя ошибка сервера"}, status=500)


async def photo_handler(request: web.Request) -> web.Response:
    try:
        uid = await authenticate(request)
        data = await api.nominee_photo(uid, int(request.match_info["nid"]))
        return web.Response(body=data, content_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})
    except api.ApiError as e:
        return web.Response(status=e.status, text=e.message)
    except Exception:  # noqa: BLE001
        log.exception("photo error")
        return web.Response(status=500)


@web.middleware
async def no_cache(request: web.Request, handler):
    resp = await handler(request)
    if not request.path.startswith("/api/nphoto") and "Cache-Control" not in resp.headers:
        resp.headers["Cache-Control"] = "no-cache"
    return resp


async def index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC / "index.html")


async def health(request: web.Request) -> web.Response:
    return web.Response(text="ok")


def make_app() -> web.Application:
    app = web.Application(client_max_size=8 * 1024 * 1024, middlewares=[no_cache])
    app.router.add_get("/", index)
    app.router.add_get("/healthz", health)
    for method, path, fn in api.ROUTES:
        app.router.add_route(method, path, wrap(fn))
    app.router.add_post("/api/upload", upload_handler)
    app.router.add_get("/api/nphoto/{nid}", photo_handler)
    app.router.add_static("/static", STATIC, show_index=False)
    return app


async def start_web() -> web.AppRunner:
    runner = web.AppRunner(make_app())
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", ctx.cfg.port)
    await site.start()
    log.info("Мини-приложение: порт %s, адрес %s", ctx.cfg.port, ctx.cfg.webapp_url or "(WEBAPP_URL не задан)")
    return runner
