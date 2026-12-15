"""Часовые пояса России. Смещение хранится относительно Москвы (МСК = 0)."""
from __future__ import annotations

# (смещение от МСК, город). Города с тем же временем, что и в Москве (Мытищи, Тула, Казань и т.д.), отдельно не нужны.
ZONES: list[tuple[int, str]] = [
    (-1, "Калининград"),
    (0, "Москва"),
    (1, "Самара"),
    (2, "Екатеринбург"),
    (3, "Омск"),
    (4, "Красноярск"),
    (5, "Иркутск"),
    (6, "Якутск"),
    (7, "Владивосток"),
    (8, "Магадан"),
    (9, "Камчатка"),
]
VALID = {o for o, _ in ZONES}
MSK_UTC = 3


def clean(v) -> int:
    try:
        v = int(v)
    except (TypeError, ValueError):
        return 0
    return v if v in VALID else 0


def label(off: int) -> str:
    """МСК, МСК+1, МСК-1."""
    return "МСК" if not off else f"МСК{off:+d}"


def city(off: int) -> str:
    return dict(ZONES).get(off, "Москва")


def utc_hours(off: int) -> int:
    return MSK_UTC + off
