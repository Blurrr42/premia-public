"""Веб-сервер мини-приложения Premia (совместим с FadeHost и GitHub Pages)."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional

from aiohttp import web

from . import api as api_module

logger = logging.getLogger("premia.web")

STATIC_DIR = Path(__file__).resolve().parent / "static"


@web.middleware
async def cors_middleware(request: web.Request, handler):
    """Разрешает запросы с GitHub Pages и Telegram WebApp."""
    if request.method == "OPTIONS":
        response = web.Response(status=204)
    else:
        response = await handler(request)

    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = (
        "Content-Type, X-Init-Data, X-Telegram-Init-Data, Authorization"
    )
    response.headers["Access-Control-Allow-Methods"] = (
        "GET, POST, PUT, PATCH, DELETE, OPTIONS"
    )
    response.headers["Access-Control-Max-Age"] = "86400"
    return response


@web.middleware
async def no_cache_middleware(request: web.Request, handler):
    """Отключает кэширование ответов API."""
    response = await handler(request)
    if request.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        response.headers["Pragma"] = "no-cache"
    return response


async def _healthz(_request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


def _connect_api(app: web.Application, ctx: Any) -> None:
    """Подключает маршруты из bot/webapp/api.py независимо от способа регистрации."""
    # 1. Если в api.py объявлены RouteTableDef (routes / api_routes / router)
    for attr in ("routes", "api_routes", "router"):
        routes_obj = getattr(api_module, attr, None)
        if isinstance(routes_obj, web.RouteTableDef):
            app.add_routes(routes_obj)
            break

    # 2. Если в api.py есть функция настройки маршрутов
    for func_name in (
        "setup_routes",
        "setup_api",
        "register_routes",
        "init_routes",
        "add_routes",
    ):
        fn = getattr(api_module, func_name, None)
        if callable(fn):
            try:
                fn(app, ctx)
            except TypeError:
                try:
                    fn(app)
                except TypeError:
                    fn(ctx)
            break


def _setup_static(app: web.Application) -> None:
    """Раздаёт статику мини-приложения, если папка static существует."""
    if STATIC_DIR.exists() and STATIC_DIR.is_dir():
        app.router.add_static("/static", STATIC_DIR, name="static")

    async def index_handler(_request: web.Request) -> web.StreamResponse:
        index_file = STATIC_DIR / "index.html"
        if index_file.exists():
            return web.FileResponse(
                index_file,
                headers={"Cache-Control": "no-cache"},
            )
        return web.Response(text="Premia WebApp API is running", content_type="text/plain")

    app.router.add_get("/", index_handler)


async def start_web(ctx: Optional[Any] = None) -> web.AppRunner:
    """Запускает HTTP-сервер мини-приложения на порту из PORT / config."""
    cfg = getattr(ctx, "cfg", None) if ctx is not None else None

    if cfg is None:
        try:
            from ..config import load_config

            cfg = load_config()
        except Exception:
            cfg = None

    host = getattr(cfg, "webapp_host", None) or "0.0.0.0"
    port = getattr(cfg, "webapp_port", None) or getattr(cfg, "port", None)
    if not port:
        import os

        try:
            port = int(os.getenv("PORT", "8080"))
        except ValueError:
            port = 8080

    app = web.Application(middlewares=[cors_middleware, no_cache_middleware])
    app["ctx"] = ctx
    app["cfg"] = cfg

    app.router.add_get("/healthz", _healthz)
    _connect_api(app, ctx)
    _setup_static(app)

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()

    site = web.TCPSite(runner, host, int(port))
    await site.start()

    webapp_url = getattr(cfg, "webapp_url", "") or ""
    logger.info("Мини-приложение: порт %s, адрес %s", port, webapp_url)

    return runner
