"""Веб-сервер мини-приложения Premia (единый хостинг на FadeHost)."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qsl

from aiohttp import web

from ..ctx import ctx as global_ctx
from ..service import AwardError
from . import api as api_module

log = logging.getLogger("premia.web")

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _find_static_dir() -> Optional[Path]:
    candidates = [
        STATIC_DIR,
        Path(__file__).resolve().parent.parent / "static",
        Path(__file__).resolve().parents[2] / "webapp" / "static",
        Path(__file__).resolve().parents[2] / "static",
    ]
    for p in candidates:
        if p.is_dir() and (p / "index.html").exists():
            return p
    for p in candidates:
        if p.is_dir():
            return p
    return None


def _check_init_data(init_data: str, bot_token: str) -> Optional[int]:
    if not init_data or not bot_token:
        return None
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = pairs.pop("hash", "")
        if not received_hash:
            return None
        data_check_string = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
        secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        calc_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc_hash, received_hash):
            return None
        user_raw = pairs.get("user")
        if not user_raw:
            return None
        user = json.loads(user_raw)
        uid = user.get("id")
        return int(uid) if uid else None
    except Exception:
        return None


def _get_auth_uid(request: web.Request) -> int:
    cfg = global_ctx.cfg
    init_data = (
        request.headers.get("X-Init-Data")
        or request.headers.get("X-Telegram-Init-Data")
        or request.query.get("auth")
        or ""
    )
    auth_header = request.headers.get("Authorization", "")
    if not init_data and auth_header.lower().startswith("tma "):
        init_data = auth_header[4:].strip()

    if init_data:
        uid = _check_init_data(init_data, cfg.bot_token)
        if uid:
            return uid
        raise api_module.ApiError(401, "Неверная подпись initData")

    dev = request.headers.get("X-Dev-User") or request.query.get("dev")
    if dev and str(dev).isdigit():
        return int(dev)

    raise api_module.ApiError(401, "Требуется авторизация Telegram")


@web.middleware
async def cors_middleware(request: web.Request, handler):
    if request.method == "OPTIONS":
        response = web.Response(status=204)
    else:
        response = await handler(request)
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Init-Data, X-Telegram-Init-Data, X-Dev-User, Authorization"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
    return response


@web.middleware
async def no_cache_middleware(request: web.Request, handler):
    response = await handler(request)
    if request.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        response.headers["Pragma"] = "no-cache"
    return response


def _wrap_handler(func):
    async def handler(request: web.Request) -> web.Response:
        try:
            uid = _get_auth_uid(request)
            p = dict(request.match_info)
            q = dict(request.query)
            body = {}
            if request.method in ("POST", "PUT", "PATCH", "DELETE"):
                raw = await request.read()
                if raw:
                    try:
                        body = json.loads(raw.decode("utf-8"))
                    except Exception:
                        body = {}
            res = await func(uid, p, q, body)
            return web.json_response(res)
        except api_module.ApiError as e:
            return web.json_response({"error": e.message}, status=e.status)
        except AwardError as e:
            return web.json_response({"error": str(e)}, status=400)
        except Exception as e:
            log.exception("API error on %s %s: %s", request.method, request.path, e)
            return web.json_response({"error": "Внутренняя ошибка сервера"}, status=500)

    return handler


async def _upload_handler(request: web.Request) -> web.Response:
    try:
        uid = _get_auth_uid(request)
        ct = request.headers.get("Content-Type", "")
        if "multipart/form-data" in ct:
            post = await request.post()
            field = post.get("file") or next(iter(post.values()), None)
            if field is None or not hasattr(field, "file"):
                raise api_module.ApiError(400, "Файл не передан")
            data = field.file.read()
        else:
            data = await request.read()
        res = await api_module.upload(uid, data)
        return web.json_response(res)
    except api_module.ApiError as e:
        return web.json_response({"error": e.message}, status=e.status)
    except Exception as e:
        log.exception("upload error: %s", e)
        return web.json_response({"error": "Ошибка загрузки"}, status=500)


async def _photo_handler(request: web.Request) -> web.Response:
    try:
        uid = _get_auth_uid(request)
        nid = int(request.match_info["nid"])
        data = await api_module.nominee_photo(uid, nid)
        return web.Response(body=data, content_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})
    except api_module.ApiError as e:
        return web.json_response({"error": e.message}, status=e.status)
    except Exception:
        return web.json_response({"error": "Нет фото"}, status=404)


async def _healthz(request: web.Request) -> web.Response:
    routes = []
    try:
        for r in request.app.router.routes():
            routes.append(f"{r.method} {r.resource.canonical}")
    except Exception:
        pass
    return web.json_response({
        "status": "ok",
        "static_dir": str(_find_static_dir()),
        "routes": routes,
    })


def _setup_routes(app: web.Application) -> None:
    for method, path, func in api_module.ROUTES:
        app.router.add_route(method, path, _wrap_handler(func))

    app.router.add_route("GET", "/api/awards/by_code/{code}", _wrap_handler(api_module.by_code))

    app.router.add_post("/api/upload", _upload_handler)
    app.router.add_get("/api/nphoto/{nid}", _photo_handler)
    app.router.add_get("/api/photo/{nid}", _photo_handler)
    app.router.add_get("/api/nominees/{nid}/photo", _photo_handler)


def _setup_static(app: web.Application) -> None:
    static_dir = _find_static_dir()

    async def index_handler(_request: web.Request) -> web.StreamResponse:
        if static_dir and (static_dir / "index.html").exists():
            return web.FileResponse(static_dir / "index.html", headers={"Cache-Control": "no-cache"})
        return web.Response(text="Premia WebApp API", content_type="text/plain")

    app.router.add_get("/", index_handler)
    app.router.add_get("/index.html", index_handler)

    if not static_dir:
        log.warning("Папка static не найдена")
        return

    log.info("Статика: %s", static_dir)
    app.router.add_static("/static", static_dir, name="static")
    app.router.add_static("/", static_dir, name="root_static")


async def start_web(ctx_arg: Any = None) -> web.AppRunner:
    cfg = global_ctx.cfg

    host = getattr(cfg, "webapp_host", None) or "0.0.0.0"
    port = getattr(cfg, "webapp_port", None) or getattr(cfg, "port", None) or os.getenv("PORT") or "8080"
    try:
        port = int(port)
    except (TypeError, ValueError):
        port = 8080

    app = web.Application(middlewares=[cors_middleware, no_cache_middleware])
    app["ctx"] = global_ctx
    app["cfg"] = cfg

    app.router.add_get("/healthz", _healthz)
    _setup_routes(app)
    _setup_static(app)

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()

    site = web.TCPSite(runner, host, port)
    await site.start()

    webapp_url = getattr(cfg, "webapp_url", "") or ""
    log.info("Мини-приложение: порт %s, адрес %s", port, webapp_url)
    return runner
