"""Очередь вебхуков: повторы, подпись, защита от запросов во внутреннюю сеть."""
import asyncio
import hashlib
import hmac
import ipaddress
import json
import re
import socket
import time
from datetime import timedelta
from urllib.parse import urlsplit

import asyncpg
import httpx

from . import config, db
from .util import AppError, log

BACKOFF = [10, 60, 300, 1800, 7200]  # секунды; после шестой неудачи только вручную
_BATCH = 20


def sign(secret: str, ts: int | str, body: bytes) -> str:
    return hmac.new(secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()


# ---------- адрес вводит пользователь, поэтому внутрь сервера и его сети не ходим (SSRF) ----------
def is_public(raw: str) -> bool:
    ip = ipaddress.ip_address(raw.split("%")[0])
    if ip.version == 6:
        if ip.ipv4_mapped:
            return is_public(str(ip.ipv4_mapped))
        if ip.sixtofour or ip.teredo or ip not in ipaddress.ip_network("2000::/3"):
            return False
    return ip.is_global and not ip.is_multicast


def _literal_ip(host: str) -> str | None:
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    if re.fullmatch(r"[0-9a-fx.]+", host, re.I):  # 0x7f000001, 2130706433, 127.1
        try:
            return socket.inet_ntoa(socket.inet_aton(host))
        except OSError:
            pass
    return None


def check_url(raw: str) -> str:
    try:
        u = urlsplit(raw)
        host, _ = u.hostname, u.port
        httpx.URL(raw)
    except (ValueError, httpx.InvalidURL):
        host = None
    if not host or u.scheme not in ("http", "https"):
        raise AppError(400, "Введите полный адрес, например https://crm.example.ru/hook")
    if config.ALLOW_PRIVATE_WEBHOOKS:
        return raw
    if u.scheme != "https":
        raise AppError(400, "Адрес должен начинаться с https://")
    if u.username or u.password:
        raise AppError(400, "Уберите логин и пароль из адреса")
    ip = _literal_ip(host)
    if ip and not is_public(ip):
        raise AppError(400, "Этот адрес ведёт во внутреннюю сеть")
    return raw


async def _post_external(url: str, body: bytes, headers: dict) -> int:
    check_url(url)
    target, extensions = httpx.URL(url), {}
    if not config.ALLOW_PRIVATE_WEBHOOKS:
        # Соединяемся ровно с тем IP, который проверили: подмена DNS между проверкой и запросом не сработает
        found = await asyncio.get_running_loop().getaddrinfo(target.host, target.port or 443, type=socket.SOCK_STREAM)
        ips = [f[4][0] for f in found]
        if not ips or not all(map(is_public, ips)):
            raise AppError(400, "Адрес ведёт во внутреннюю сеть")
        ip = next((x for x in ips if ":" not in x), ips[0])
        headers = {**headers, "host": target.netloc.decode()}
        extensions = {"sni_hostname": target.raw_host.decode()}
        target = target.copy_with(host=ip)
    return await _post(target, body, headers, extensions)


async def _post(url: httpx.URL | str, body: bytes, headers: dict, extensions: dict | None = None) -> int:
    async with httpx.AsyncClient(timeout=8, trust_env=False, follow_redirects=False) as client:
        async with client.stream("POST", url, content=body, headers=headers, extensions=extensions or {}) as r:
            return r.status_code  # тело ответа не читаем


async def _deliver(d: asyncpg.Record) -> None:
    body = json.dumps(d["payload"], ensure_ascii=False).encode()
    ts = int(time.time())
    headers = {"content-type": "application/json", "user-agent": "est-mesto-webhook/1", "x-mesto-event": d["event"],
               "x-mesto-delivery": str(d["id"]), "x-mesto-signature": f"t={ts},v1={sign(d['webhook_secret'], ts, body)}"}
    code, error, final = None, None, False
    try:
        async with asyncio.timeout(12):
            if d["destination"] == "internal":
                code = await _post(f"http://127.0.0.1:{config.PORT}/mock-crm/{d['slug']}", body, headers)
            elif d["webhook_url"]:
                code = await _post_external(d["webhook_url"], body, headers)
            else:
                error, final = "Адрес CRM удалён", True
        if code is not None and not 200 <= code <= 299:
            error = f"Ответ {code}"
    except AppError as e:
        error = e.message
    except (TimeoutError, httpx.TimeoutException):
        error = "Нет ответа за 8 секунд"
    except (OSError, httpx.HTTPError) as e:
        error = f"Не удалось соединиться: {e}"[:200]
    if error is None:
        await db.pool().execute(
            """UPDATE webhook_deliveries SET status='delivered', attempts=attempts+1, response_code=$2, last_error=NULL, delivered_at=now()
               WHERE id=$1""", d["id"], code)
        return
    wait = None if final or d["attempts"] >= len(BACKOFF) else BACKOFF[d["attempts"]]
    await db.pool().execute(
        """UPDATE webhook_deliveries SET status=$2, attempts=attempts+1, response_code=$3, last_error=$4, next_attempt_at=now()+$5
           WHERE id=$1""", d["id"], "pending" if wait else "failed", code, error, timedelta(seconds=wait or 0))
    log.warning("Вебхук %s, попытка %s: %s", d["id"], d["attempts"] + 1, error)


_lock = asyncio.Lock()


async def drain() -> None:
    """Отправляет созревшее. Строка берётся в аренду на минуту: если процесс упадёт, она вернётся в очередь."""
    async with _lock:
        while True:
            rows = await db.pool().fetch(
                """UPDATE webhook_deliveries w SET next_attempt_at = now() + interval '1 minute'
                   FROM calendars c
                   WHERE c.id = w.calendar_id AND w.id IN (
                     SELECT id FROM webhook_deliveries WHERE status='pending' AND next_attempt_at <= now()
                     ORDER BY created_at LIMIT $1 FOR UPDATE SKIP LOCKED)
                   RETURNING w.*, c.slug, c.webhook_url, c.webhook_secret""", _BATCH)
            await asyncio.gather(*map(_deliver, rows))
            if len(rows) < _BATCH:
                return


async def worker() -> None:
    while True:
        try:
            await drain()
        except Exception as e:  # база могла перезапуститься: очередь должна пережить это
            log.error("Очередь вебхуков: %r", e)
        await asyncio.sleep(5)
