"""Проверка подписи данных запуска мини-приложения."""
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from urllib.parse import parse_qsl

from . import config
from .util import safe_equal


@dataclass
class Account:
    platform: str
    external_id: str
    first_name: str
    last_name: str


def verify(init_data: str, token: str, ttl: int = config.INIT_DATA_TTL) -> dict | None:
    """Telegram и MAX используют один алгоритм, отличается только токен бота."""
    if not init_data or not token:
        return None
    pairs = parse_qsl(init_data, keep_blank_values=True)
    hashes = [v for k, v in pairs if k == "hash"]
    if len(hashes) != 1:
        return None
    signed = sorted(((k, v) for k, v in pairs if k != "hash"), key=lambda p: p[0])
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    text = "\n".join(f"{k}={v}" for k, v in signed)
    if not safe_equal(hmac.new(secret, text.encode(), hashlib.sha256).hexdigest(), hashes[0].lower()):
        return None
    data = dict(signed)
    try:
        if time.time() - int(data.get("auth_date", 0)) > ttl:
            return None
        for key in ("user", "contact"):
            if data.get(key):
                data[key] = json.loads(data[key])
    except ValueError:
        return None
    return data


def account(platform: str | None, init_data: str | None) -> Account | None:
    if platform not in config.BOT_TOKENS:
        return None
    user = (verify(init_data or "", config.BOT_TOKENS[platform]) or {}).get("user")
    if not isinstance(user, dict) or not user.get("id"):
        return None
    return Account(platform, str(user["id"]), user.get("first_name") or "", user.get("last_name") or "")


def telegram_contact_phone(response: str, external_id: str) -> str | None:
    """requestContact отдаёт подписанный контакт: ему можно верить без кода."""
    contact = (verify(response, config.TG_TOKEN, 3600) or {}).get("contact")
    if not isinstance(contact, dict) or str(contact.get("user_id")) != external_id:
        return None
    return contact.get("phone_number")
