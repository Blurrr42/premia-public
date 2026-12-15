"""Доступность виджетов. Если Telegram отклоняет их для бота (INPUT_MEDIA_WIDGET_NOT_ALLOWED), на время отключаем,
не показываем кнопки виджета и не шлём пользователям предупреждений. Через несколько часов пробуем снова."""
from __future__ import annotations

import time

RETRY_SECONDS = 6 * 3600
_off_until = 0.0


def available() -> bool:
    return time.time() >= _off_until


def mark_unavailable() -> None:
    global _off_until
    _off_until = time.time() + RETRY_SECONDS


def mark_ok() -> None:
    global _off_until
    _off_until = 0.0


def is_not_allowed(err: str) -> bool:
    e = (err or "").upper()
    return "WIDGET_NOT_ALLOWED" in e or "WIDGETS_NOT_ALLOWED" in e
