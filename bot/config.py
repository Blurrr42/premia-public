from __future__ import annotations

import os
from dataclasses import dataclass, field


def _ids(raw: str) -> set[int]:
    out: set[int] = set()
    for part in (raw or "").replace(";", ",").split(","):
        part = part.strip()
        if part.lstrip("-").isdigit():
            out.add(int(part))
    return out


def _bool(raw: str | None, default: bool) -> bool:
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on", "да")


def _int(raw: str | None, default: int) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return default


@dataclass
class Config:
    bot_token: str = ""
    admin_ids: set[int] = field(default_factory=set)
    db_path: str = "data/premia.db"
    price_stars: int = 0
    docs_url: str = "https://telegra.ph/Triumf-kak-sozdavat-premii-v-Telegram-11-11"
    card_widget: bool = True
    shop_enabled: bool = False
    widget_top: int = 10
    has_main_app: bool = False
    antibot_burst: int = 12
    free_for_admins: bool = True
    official_channel: str = ""
    webapp_url: str = ""
    webapp_shortname: str = ""
    port: int = 8080
    tz_offset: int = 3
    backup_chat_id: int | None = None
    auto_backup_hours: int = 24
    max_active_per_user: int = 20
    max_nominees: int = 30

    # заполняется при запуске
    bot_username: str = ""
    official_chat_id: int | None = None
    official_title: str = ""
    official_username: str = ""


def _load_dotenv(path: str = ".env") -> None:
    """Мини-загрузчик .env для локального запуска (на Railway переменные задаются в панели)."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            v = v.split(" #")[0].strip().strip('"').strip("'")
            os.environ.setdefault(k.strip(), v)


def _shortname(raw: str) -> str:
    """Короткое имя Mini App из /newapp: только латиница, цифры и _ (5-32 символа). Иначе игнорируем."""
    import re
    name = (raw or "").strip().strip("/")
    if "/" in name:  # вставили целую ссылку t.me/бот/имя
        name = name.rsplit("/", 1)[-1]
    name = name.split("?")[0]
    return name if re.fullmatch(r"[A-Za-z0-9_]{3,32}", name) else ""


def load_config() -> Config:
    _load_dotenv()
    domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
    webapp_url = os.getenv("WEBAPP_URL", "").strip() or (f"https://{domain}" if domain else "")
    backup_chat = os.getenv("BACKUP_CHAT_ID", "").strip()
    return Config(
        bot_token=os.getenv("BOT_TOKEN", "").strip(),
        admin_ids=_ids(os.getenv("ADMIN_IDS", "")),
        db_path=os.getenv("DB_PATH", "").strip() or (os.getenv("RAILWAY_VOLUME_MOUNT_PATH", "").rstrip("/") + "/premia.db" if os.getenv("RAILWAY_VOLUME_MOUNT_PATH") else "data/premia.db"),
        # Платное создание выключено навсегда (премии бесплатные). Включить можно только явно: ENABLE_PAID_CREATION=1.
        docs_url=os.getenv("DOCS_URL", "https://telegra.ph/Triumf-kak-sozdavat-premii-v-Telegram-11-11").strip(),
        card_widget=os.getenv("CARD_WIDGET", "1").strip() != "0",
        shop_enabled=_bool(os.getenv("SHOP_ENABLED"), False),
        widget_top=max(3, min(_int(os.getenv("WIDGET_TOP"), 10), 15)),
        antibot_burst=max(6, _int(os.getenv("ANTIBOT_BURST"), 12)),
        price_stars=max(0, _int(os.getenv("PRICE_STARS"), 0)) if os.getenv("ENABLE_PAID_CREATION", "") == "1" else 0,
        free_for_admins=_bool(os.getenv("FREE_FOR_ADMINS"), True),
        official_channel=os.getenv("OFFICIAL_CHANNEL", "").strip(),
        webapp_url=webapp_url.rstrip("/"),
        webapp_shortname=_shortname(os.getenv("WEBAPP_SHORTNAME", "")),
        port=_int(os.getenv("PORT"), 8080),
        tz_offset=_int(os.getenv("TZ_OFFSET_HOURS"), 3),
        backup_chat_id=int(backup_chat) if backup_chat.lstrip("-").isdigit() else None,
        auto_backup_hours=max(0, _int(os.getenv("AUTO_BACKUP_HOURS"), 24)),
        max_active_per_user=max(1, _int(os.getenv("MAX_ACTIVE_PER_USER"), 20)),
        max_nominees=max(2, min(60, _int(os.getenv("MAX_NOMINEES"), 30))),
    )
