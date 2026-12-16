"""Веб-сервер мини-приложения Premia (единый хостинг на FadeHost)."""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Any, Optional

from aiohttp import web

from . import api as api_module

logger = logging.getLogger("premia.web")

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent


def _find_static_dir() -> Optional[Path]:
    candidates = [
        HERE / "static",
        HERE.parent / "static",
        ROOT / "webapp" / "static",
        ROOT / "static",
        ROOT / "bot" / "webapp" / "static",
        ROOT,
    ]
    for path in candidates:
        if path.is_dir() and ((path / "index.html").exists() or list(path.glob("*.js"))):
            return path
    for path in candidates:
        if path.is_dir():
            return path
    return None


@web.middleware
async def no_cache_middleware(request: web.Request, handler):
    response = await handler(request)
    if request.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        response.headers["Pragma"] = "no-cache"
    return response


async def _healthz(_request: web.Request) -> web.Response:
    static_dir = _find_static_dir()
    routes = []
    try:
        for r in _request.app.router.routes():
            routes.append(f"{r.method} {r.resource.canonical}")
    except Exception as exc:
        routes = [f"error: {exc}"]

    return web.json_response(
        {
            "status": "ok",
            "cwd": str(Path.cwd()),
            "here": str(HERE),
            "root": str(ROOT),
            "static_dir": str(static_dir) if static_dir else None,
            "index_exists": bool(static_dir and (static_dir / "index.html").exists()),
            "api_file": getattr(api_module, "__file__", None),
            "api_attrs": [n for n in dir(api_module) if not n.startswith("_")],
            "routes": routes,
        }
    )


def _connect_api(app: web.Application, ctx: Any) -> None:
    for attr in ("routes", "api_routes", "router", "route_table"):
        obj = getattr(api_module, attr, None)
        if isinstance(obj, web.RouteTableDef):
            app.add_routes(obj)
            logger.info("API: подключены маршруты из api.%s", attr)
            break

    for func_name in (
        "setup_routes", "setup_api", "register_routes", "register_api",
        "init_routes", "init_app", "add_routes", "attach_routes",
        "connect_api", "setup", "register", "init",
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
            logger.info("API: вызвана функция api.%s", func_name)
            break


def _setup_static(app: web.Application) -> None:
    static_dir = _find_static_dir()

    async def index_handler(_request: web.Request) -> web.StreamResponse:
        if static_dir and (static_dir / "index.html").exists():
            return web.FileResponse(static_dir / "index.html", headers={"Cache-Control": "no-cache"})
        return web.Response(text="Premia WebApp API is running", content_type="text/plain")

    app.router.add_get("/", index_handler)
    app.router.add_get("/index.html", index_handler)

    if not static_dir:
        logger.warning("Папка static не найдена")
        return

    logger.info("Статика: %s", static_dir)

    try:
        app.router.add_static("/static", static_dir, name="static")
    except Exception as exc:
        logger.warning("add_static /static: %s", exc)

    try:
        app.router.add_static("/", static_dir, name="root_static")
    except Exception as exc:
        logger.warning("add_static /: %s", exc)

    for filename in ("app.js", "style.css", "favicon.ico", "manifest.json"):
        file_path = static_dir / filename
        if file_path.exists():
            async def _serve_file(_request, fp=file_path):
                return web.FileResponse(fp)
            try:
                app.router.add_get(f"/{filename}", _serve_file)
            except Exception:
                pass


async def start_web(ctx: Optional[Any] = None) -> web.AppRunner:
    cfg = None
    if ctx is not None:
        cfg = getattr(ctx, "cfg", None)
        if cfg is None and hasattr(ctx, "port"):
            cfg = ctx

    if cfg is None:
        try:
            from ..config import load_config
            cfg = load_config()
        except Exception:
            cfg = None

    host = getattr(cfg, "webapp_host", None) or "0.0.0.0"
    port = getattr(cfg, "webapp_port", None) or getattr(cfg, "port", None) or os.getenv("PORT") or "8080"
    try:
        port = int(port)
    except (TypeError, ValueError):
        port = 8080

    app = web.Application(middlewares=[no_cache_middleware])
    app["ctx"] = ctx
    app["cfg"] = cfg

    app.router.add_get("/healthz", _healthz)
    _connect_api(app, ctx)
    _setup_static(app)

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()

    site = web.TCPSite(runner, host, port)
    await site.start()

    webapp_url = getattr(cfg, "webapp_url", "") or ""
    logger.info("Мини-приложение: порт %s, адрес %s", port, webapp_url)

    return runner
