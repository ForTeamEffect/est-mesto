"""Мелкие общие функции."""
import asyncio
import hashlib
import hmac
import logging
import re
import secrets
import time
from collections.abc import Coroutine
from datetime import datetime, timezone

log = logging.getLogger("mesto")


class AppError(Exception):
    """Ошибка, текст которой можно показать человеку."""

    def __init__(self, status: int, message: str, code: str | None = None):
        super().__init__(message)
        self.status, self.message, self.code = status, message, code


def clean(value: str | None, limit: int = 200) -> str:
    return re.sub(r"\s+", " ", (value or "").replace("\0", "")).strip()[:limit]


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def safe_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def iso(at: datetime) -> str:
    return at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_phone(raw: str | None) -> str | None:
    """→ +7XXXXXXXXXX (или +<цифры> для других стран), None если это не номер."""
    d = re.sub(r"[^0-9]", "", raw or "")
    if len(d) == 11 and d[0] == "8":
        d = "7" + d[1:]
    if len(d) == 10 and d[0] == "9":
        d = "7" + d
    if len(d) == 11 and d[0] == "7":
        return "+" + d
    if 10 <= len(d) <= 15 and d[0] not in "78":
        return "+" + d
    return None


_RU = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
               "a b v g d e e zh z i y k l m n o p r s t u f h ts ch sh sch _ y _ e yu ya".split()))
_ABC = "abcdefghjkmnpqrstuvwxyz23456789"


def make_slug(name: str) -> str:
    """«Студия Босса» → studiya-bossa-k3x9f2. Хвост случайный: ссылку нельзя угадать по названию."""
    latin = "".join(_RU.get(c, c).replace("_", "") for c in name.lower())
    base = re.sub(r"[^a-z0-9]+", "-", latin).strip("-")[:28].rstrip("-")
    tail = "".join(secrets.choice(_ABC) for _ in range(6))
    return f"{base}-{tail}" if base else tail


# Лимит частоты в памяти процесса: для прототипа с одним экземпляром достаточно
_hits: dict[str, list[float]] = {}


def rate_limit(key: str, maximum: int, window: float) -> None:
    now = time.monotonic()
    recent = [t for t in _hits.get(key, []) if now - t < window]
    if len(recent) >= maximum:
        raise AppError(429, "Слишком много попыток. Подождите пару минут и попробуйте снова")
    _hits[key] = [*recent, now]
    if len(_hits) > 10_000:
        for k in [k for k, v in _hits.items() if now - v[-1] > 3600]:
            del _hits[k]


_tasks: set[asyncio.Task] = set()


def spawn(coro: Coroutine) -> None:
    """Фоновая задача: ссылку храним, иначе сборщик мусора может её прервать; ошибку пишем в лог."""
    def done(task: asyncio.Task) -> None:
        _tasks.discard(task)
        if not task.cancelled() and task.exception():
            log.error("Фоновая задача: %r", task.exception())

    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(done)


def cancel_spawned() -> None:
    for task in list(_tasks):
        task.cancel()
