"""Методы Bot API 10.4 для HTML-виджетов. Если в вашей версии aiogram их ещё нет, они вызываются отсюда."""
from __future__ import annotations

from typing import Union

from aiogram.methods import TelegramMethod
from aiogram.types import InlineKeyboardMarkup, Message


class SendWidget(TelegramMethod[Message]):
    """https://core.telegram.org/bots/api#sendwidget - в продакшене только для личных чатов."""

    __returning__ = Message
    __api_method__ = "sendWidget"

    chat_id: Union[int, str]
    html: str
    caption: str | None = None
    parse_mode: str | None = None
    allow_queries: bool | None = None
    chat_data: str | None = None
    public_data: str | None = None
    width: int | None = None
    height: int | None = None
    reply_markup: InlineKeyboardMarkup | None = None
    disable_notification: bool | None = None


class EditMessageWidgetData(TelegramMethod[Union[Message, bool]]):
    """https://core.telegram.org/bots/api#editmessagewidgetdata - меняет состояние виджета без пересылки HTML."""

    __returning__ = Union[Message, bool]
    __api_method__ = "editMessageWidgetData"

    chat_id: Union[int, str] | None = None
    message_id: int | None = None
    inline_message_id: str | None = None
    chat_data: str | None = None
    public_data: str | None = None


class GetAvailableGifts(TelegramMethod[dict]):
    """https://core.telegram.org/bots/api#getavailablegifts - каталог подарков, которые бот может отправлять."""

    __returning__ = dict
    __api_method__ = "getAvailableGifts"


class SendGift(TelegramMethod[bool]):
    """https://core.telegram.org/bots/api#sendgift - подарок оплачивается звёздами со счёта бота."""

    __returning__ = bool
    __api_method__ = "sendGift"

    user_id: int | None = None
    gift_id: str
    pay_for_upgrade: bool | None = None
    text: str | None = None
    text_parse_mode: str | None = None


class GetMyStarBalance(TelegramMethod[dict]):
    """https://core.telegram.org/bots/api#getmystarbalance - звёзды на счёте бота."""

    __returning__ = dict
    __api_method__ = "getMyStarBalance"
