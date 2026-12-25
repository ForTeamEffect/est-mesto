"""Ответы ботов: длинный опрос, входящие адреса открывать не нужно."""
import asyncio
import re

from . import config, db
from .bookings import CALENDAR, title
from .messenger import max_api, max_button, tg, tg_button
from .util import log, spawn

HELLO = ("Здесь записываются на занятия и приёмы, а владельцы открывают свой календарь.\n\n"
         "Чтобы записаться, откройте ссылку от вашего мастера или студии. Свои записи и календарь — по кнопке ниже.")


async def _calendar(slug: str | None):
    if not re.fullmatch(r"[a-z0-9-]{3,64}", slug or ""):
        return None
    return await db.pool().fetchrow(f"{CALENDAR} WHERE c.slug=$1", slug)


def _invite(cal) -> str:
    return f"{title(cal)}\n\nВыберите день и время, запись займёт минуту."


async def on_telegram(update: dict) -> None:
    message = update.get("message")
    if not message or message["chat"]["type"] != "private":
        return
    found = re.match(r"/start\s+(\S+)", message.get("text") or "")
    slug = found[1] if found else None
    cal = await _calendar(slug)
    if cal:
        text, button = _invite(cal), tg_button("Выбрать время", f"c/{cal['slug']}")
    else:
        text = "Такого календаря нет. Попросите у мастера или студии новую ссылку." if slug else HELLO
        button = tg_button("Открыть", "")
    await tg("sendMessage", {"chat_id": message["chat"]["id"], "text": text, **button})


async def on_max(update: dict) -> None:
    message = update.get("message") or {}
    chat = update.get("chat_id") or (message.get("recipient") or {}).get("chat_id")
    text = (message.get("body") or {}).get("text") or ""
    if not chat or not (update.get("update_type") == "bot_started" or text.startswith("/start")):
        return
    cal = await _calendar(update.get("payload"))
    await max_api("POST", f"/messages?chat_id={int(chat)}", {
        "text": _invite(cal) if cal else HELLO,
        "attachments": max_button("Выбрать время", cal["slug"]) if cal else max_button("Открыть")})


async def _handle(handler, update: dict) -> None:
    try:
        await handler(update)
    except Exception as e:  # одно плохое сообщение не должно останавливать бота
        log.warning("Бот: %r", e)


async def _poll_telegram() -> None:
    offset = 0
    while True:
        try:
            for u in await tg("getUpdates", {"offset": offset, "timeout": 25, "allowed_updates": ["message"]}, 35):
                offset = u["update_id"] + 1
                await _handle(on_telegram, u)
        except Exception as e:
            log.warning("Опрос Telegram: %s", e)
            await asyncio.sleep(3)


async def _poll_max() -> None:
    marker = ""
    while True:
        try:
            r = await max_api("GET", f"/updates?timeout=25&types=bot_started,message_created{marker}", timeout=40)
            if r.get("marker"):
                marker = f"&marker={r['marker']}"
            for u in r.get("updates") or []:
                await _handle(on_max, u)
        except Exception as e:
            log.warning("Опрос MAX: %s", e)
            await asyncio.sleep(3)


def start() -> None:
    if config.TG_TOKEN:
        spawn(_poll_telegram())
    if config.MAX_TOKEN and config.MAX_POLLING:
        spawn(_poll_max())
