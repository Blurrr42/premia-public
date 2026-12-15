"""Общий контекст приложения: конфиг, база, бот, очередь обновления постов."""
from __future__ import annotations

from typing import Any


class Ctx:
    cfg: Any = None
    db: Any = None
    bot: Any = None

    def __init__(self) -> None:
        self.dirty: set[int] = set()

    def mark_dirty(self, aid: int) -> None:
        """Пометить премию: фоновая задача обновит все её посты (с объединением частых правок)."""
        self.dirty.add(int(aid))

    def is_admin(self, uid: int) -> bool:
        return uid in self.cfg.admin_ids


ctx = Ctx()
