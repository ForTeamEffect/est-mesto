"""Клиенты Bot API Telegram и MAX, уведомления, ссылки на мини-приложения."""
import asyncio
import ssl
from urllib.parse import quote

import httpx

from . import config, db
from .util import log

_clients: dict[str, httpx.AsyncClient] = {}


def _client(platform: str) -> httpx.AsyncClient:
    if platform not in _clients:
        if platform == "telegram":  # с сервера api.telegram.org доступен только через прокси
            _clients[platform] = httpx.AsyncClient(proxy=config.TG_PROXY, trust_env=False)
        else:
            context = ssl.create_default_context()
            if config.MAX_CA_FILE:  # доверяем УЦ Минцифры только в запросах к MAX
                context.load_verify_locations(config.MAX_CA_FILE)
            _clients[platform] = httpx.AsyncClient(verify=context, trust_env=False)
    return _clients[platform]


async def close() -> None:
    for client in _clients.values():
        await client.aclose()
    _clients.clear()


class ApiError(Exception):
    pass


async def tg(method: str, body: dict | None = None, timeout: float = 8):
    attempts = 1 if method == "getUpdates" else 3
    for i in range(1, attempts + 1):
        try:
            r = await _client("telegram").post(f"https://api.telegram.org/bot{config.TG_TOKEN}/{method}", json=body or {}, timeout=timeout)
            data = r.json()
            if data.get("ok"):
                return data["result"]
            error, final = ApiError(f"telegram {method}: {data.get('description')}"), r.status_code < 500
        except (httpx.HTTPError, ValueError) as e:
            # В тексте ошибки httpx может быть адрес с токеном: пишем только её тип
            error, final = ApiError(f"telegram {method}: {type(e).__name__}"), False
        if final or i == attempts:
            raise error
        await asyncio.sleep(0.5 * i)


async def max_api(method: str, path: str, body: dict | None = None, timeout: float = 10) -> dict:
    try:
        r = await _client("max").request(method, config.MAX_API_URL + path, json=body, timeout=timeout,
                                         headers={"Authorization": config.MAX_TOKEN})
    except httpx.HTTPError as e:
        raise ApiError(f"max {method} {path.split('?')[0]}: {type(e).__name__}") from None
    if not r.is_success:
        raise ApiError(f"max {method} {path.split('?')[0]}: {r.status_code} {r.text[:200]}")
    return r.json()


def tg_button(text: str, path: str) -> dict:
    return {"reply_markup": {"inline_keyboard": [[{"text": text, "web_app": {"url": f"{config.PUBLIC_URL}/{path}"}}]]}}


def max_button(text: str, payload: str | None = None) -> list:
    button = {"type": "open_app", "text": text, "web_app": config.MAX_USERNAME, **({"payload": payload} if payload else {})}
    return [{"type": "inline_keyboard", "payload": {"buttons": [[button]]}}]


async def notify(user_id: int, text: str, button: str, path: str) -> None:
    """Сообщение во все привязанные мессенджеры. Сбой не влияет на запись: она уже сохранена."""
    for link in await db.pool().fetch("SELECT platform, external_id FROM messenger_links WHERE user_id=$1", user_id):
        try:
            if link["platform"] == "telegram" and config.TG_TOKEN:
                await tg("sendMessage", {"chat_id": link["external_id"], "text": text, **tg_button(button, path)})
            if link["platform"] == "max" and config.MAX_TOKEN:
                await max_api("POST", f"/messages?user_id={quote(link['external_id'])}",
                              {"text": text, **({"attachments": max_button(button)} if config.MAX_MINI_APP else {})})
        except ApiError as e:
            log.warning("Уведомление: %s", e)


def links(slug: str) -> dict:
    start = "startapp" if config.TG_MINI_APP else "start"
    return {
        "web": f"{config.PUBLIC_URL}/c/{slug}",
        "telegram": f"https://t.me/{config.TG_USERNAME}?{start}={slug}" if config.TG_USERNAME else None,
        "max": f"https://max.ru/{config.MAX_USERNAME}?startapp={slug}" if config.MAX_USERNAME and config.MAX_MINI_APP else None,
    }
