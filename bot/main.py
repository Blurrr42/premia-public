"""Точка входа: бот (long polling) и веб-сервер мини-приложения работают в одном процессе."""
from __future__ import annotations

import asyncio
import os
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BotCommand,
    BotCommandScopeChat,
    ChatAdministratorRights,
    MenuButtonDefault,
    MenuButtonWebApp,
    WebAppInfo,
)

from . import jobs, persist, repo, service, texts
from .config import load_config
from .ctx import ctx
from .db import Database
from .handlers import admin, chats, common, create, inline, manage, payments
from .handlers import wallet as wallet_h

log = logging.getLogger("premia")


class HiddenCommand(BotCommand):
    """BotCommand с полем is_ephemeral из Bot API 10.2 (в старых версиях aiogram его нет)."""

    is_ephemeral: bool | None = None


async def resolve_official() -> None:
    cfg = ctx.cfg
    if not cfg.official_channel:
        return
    raw = cfg.official_channel
    chat_ref = int(raw) if raw.lstrip("-").isdigit() else (raw if raw.startswith("@") else "@" + raw)
    try:
        chat = await ctx.bot.get_chat(chat_ref)
        cfg.official_chat_id = chat.id
        cfg.official_title = chat.title or ""
        cfg.official_username = chat.username or ""
        log.info("Официальный канал: %s (%s)", cfg.official_title, chat.id)
    except Exception as e:  # noqa: BLE001
        log.warning("Не удалось найти OFFICIAL_CHANNEL=%s: %s. Добавьте бота админом в канал.", raw, e)


async def setup_profile() -> None:
    """Описание, команды, кнопка меню и права по умолчанию задаются автоматически при запуске."""
    bot, cfg = ctx.bot, ctx.cfg

    import hashlib

    # Telegram жёстко ограничивает частоту set_my_*: каждую настройку выполняем только если она изменилась
    # (иначе flood control при каждом деплое), и запоминаем успех отдельно для каждой.
    async def attempt(coro_fn, what: str, value: str) -> None:
        sig = hashlib.sha1(value.encode("utf-8")).hexdigest()
        key = "prof_" + what
        if await ctx.db.run(lambda c: repo.get_meta(c, key, "")) == sig:
            return
        try:
            await coro_fn()
        except Exception as e:  # noqa: BLE001
            log.warning("Не удалось настроить %s: %s", what, e)
            return
        await ctx.db.run(lambda c: repo.set_meta(c, key, sig))

    await attempt(lambda: bot.set_my_name(name=texts.BOT_NAME), "имя бота", texts.BOT_NAME)
    await attempt(lambda: bot.set_my_description(texts.DESCRIPTION), "описание", texts.DESCRIPTION)
    await attempt(lambda: bot.set_my_short_description(texts.SHORT_DESCRIPTION), "короткое описание", texts.SHORT_DESCRIPTION)
    # в меню команд только пользовательские; админские работают, но не показываются (список: /admin)
    # Bot API 10.2: is_ephemeral скрывает команду от других участников чата (видит только отправитель и бот)
    cmds = [HiddenCommand(command=c, description=d, is_ephemeral=True) for c, d in texts.USER_COMMANDS]
    await attempt(lambda: bot.set_my_commands(cmds), "команды", repr(texts.USER_COMMANDS) + "eph")

    async def reset_admin_cmds() -> None:
        for uid in cfg.admin_ids:
            await bot.delete_my_commands(scope=BotCommandScopeChat(chat_id=uid))

    await attempt(reset_admin_cmds, "сброс команд админов", ",".join(map(str, sorted(cfg.admin_ids))))

    # Кнопка меню открывает мини-приложение по WEBAPP_URL
    menu = (lambda: bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="🏆 Премии", web_app=WebAppInfo(url=cfg.webapp_url)))) \
        if cfg.webapp_url else (lambda: bot.set_chat_menu_button(menu_button=MenuButtonDefault()))
    await attempt(menu, "кнопку меню", "🏆 Премии" + (cfg.webapp_url or "default"))

    # права по умолчанию при добавлении бота админом в канал или группу.
    # Заполняем ВСЕ обязательные поля автоматически, чтобы не зависеть от версии aiogram.
    def rights(**kw) -> ChatAdministratorRights:
        data = {name: False for name in ChatAdministratorRights.model_fields}
        data.update(kw)
        return ChatAdministratorRights(**data)

    async def set_rights() -> None:
        await bot.set_my_default_administrator_rights(
            rights=rights(can_manage_chat=True, can_post_messages=True, can_edit_messages=True, can_pin_messages=True),
            for_channels=True,
        )
        await bot.set_my_default_administrator_rights(
            rights=rights(can_manage_chat=True, can_pin_messages=True), for_channels=False
        )

    await attempt(set_rights, "права администратора по умолчанию", "rights-v1")


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config()
    if not cfg.bot_token:
        sys.exit("Не задан BOT_TOKEN. Добавьте его в переменные окружения (см. README).")
    if not cfg.admin_ids:
        log.warning("ADMIN_IDS пуст: команды администратора и бесплатные официальные премии недоступны.")

    ctx.cfg = cfg
    ctx.db = Database(cfg.db_path)
    ctx.bot = Bot(cfg.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    service.MAX_NOMINEES = cfg.max_nominees
    repo.FARM_BURST = cfg.antibot_burst

    # веб-сервер поднимаем первым: пока бот настраивает профиль и восстанавливает базу,
    # хостинг уже получает ответы от приложения
    from .webapp.server import start_web

    runner = await start_web()
    me = await ctx.bot.get_me()
    cfg.bot_username = me.username or ""
    extra = getattr(me, "model_extra", None) or {}
    cfg.has_main_app = bool(getattr(me, "has_main_web_app", None) or extra.get("has_main_web_app"))
    if cfg.webapp_url and not cfg.webapp_shortname and not cfg.has_main_app:
        log.warning(
            "Кнопки «Открыть» в постах каналов и групп откроют не приложение, а чат с ботом. Чтобы они открывали "
            "приложение сразу, настройте главное мини-приложение (BotFather: Bot Settings, Configure Mini App) "
            "или создайте /newapp и задайте WEBAPP_SHORTNAME."
        )
    log.info("Бот @%s запущен. База: %s", cfg.bot_username, cfg.db_path)

    # Проверка постоянного диска (Railway / FadeHost)
    on_railway = bool(os.getenv("RAILWAY_PROJECT_ID") or os.getenv("RAILWAY_ENVIRONMENT"))
    vol = os.getenv("RAILWAY_VOLUME_MOUNT_PATH", "").rstrip("/")
    abs_db = os.path.abspath(cfg.db_path)

    if on_railway and (not vol or not abs_db.startswith(vol + "/")):
        warn = (
            "⚠️ <b>База данных лежит не на постоянном диске.</b> После каждого деплоя все премии пропадут.\n\n"
            "Исправление в Railway: сервис → Settings → Volumes → добавить Volume с путём <code>/data</code>, "
            "затем в Variables задать <code>DB_PATH=/data/premia.db</code>.\n"
            f"Сейчас: <code>{cfg.db_path}</code>, Volume: {vol or 'не подключён'}.\n\n"
            "Если есть свежий бэкап, после настройки отправьте его боту с подписью /restore."
        )
        log.warning(warn)
        for admin_id in cfg.admin_ids:
            try:
                await ctx.bot.send_message(admin_id, warn)
            except Exception:  # noqa: BLE001
                pass
    elif not on_railway and os.path.isdir("/data") and not abs_db.startswith("/data/"):
        log.warning(
            "FadeHost: найден каталог /data, но DB_PATH=%s вне него. "
            "Задайте DB_PATH=/data/premia.db, иначе база пропадёт при редеплое.",
            cfg.db_path,
        )

    try:
        await asyncio.wait_for(persist.restore_if_empty(), timeout=60)
    except Exception:  # noqa: BLE001
        log.exception("автовосстановление")
    try:
        await resolve_official()
        await setup_profile()
    except Exception:  # noqa: BLE001
        log.exception("Не удалось настроить профиль бота, продолжаю работу")

    dp = Dispatcher(storage=MemoryStorage())
    mw = common.UserMiddleware()
    for observer in (dp.message, dp.callback_query, dp.inline_query, dp.pre_checkout_query):
        observer.outer_middleware(mw)
    for r in (admin.router, payments.router, chats.router, wallet_h.router, create.router, manage.router, inline.router, common.router):
        dp.include_router(r)

    tasks = [
        asyncio.create_task(jobs.refresher()),
        asyncio.create_task(jobs.ticker()),
        asyncio.create_task(jobs.auto_backup()),
        asyncio.create_task(persist.loop()),
        asyncio.create_task(jobs.widget_probe()),
    ]
    try:
        await ctx.bot.delete_webhook(drop_pending_updates=False)
        await dp.start_polling(ctx.bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        try:  # при остановке (деплой) успеваем сохранить свежую копию
            await asyncio.wait_for(persist.push(), timeout=8)
        except Exception:  # noqa: BLE001
            pass
        for t in tasks:
            t.cancel()
        await runner.cleanup()
        await ctx.bot.session.close()


def run() -> None:
    asyncio.run(main())


if __name__ == "__main__":
    run()
