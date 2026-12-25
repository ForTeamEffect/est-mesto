"""Живые обновления по WebSocket: PostgreSQL LISTEN → открытые страницы.

По сокету уходит только сигнал «обновитесь», без данных, поэтому вход не нужен: данные страница
запрашивает через обычный API со своими правами.
Отдельный сервис: python -m app.live. При обычном запуске python -m app работает внутри него.
"""
import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager

import asyncpg
from fastapi import APIRouter, FastAPI, WebSocket, WebSocketDisconnect

from . import config
from .util import cancel_spawned, log, spawn

MAX_SOCKETS = 2000
router = APIRouter()
_rooms: dict[str, set[WebSocket]] = defaultdict(set)


async def _send(slug: str, ws: WebSocket) -> None:
    try:
        await asyncio.wait_for(ws.send_text("changed"), 5)
    except Exception:  # страница закрылась или зависла
        _leave(slug, ws)


def _leave(slug: str, ws: WebSocket) -> None:
    if slug in _rooms:
        _rooms[slug].discard(ws)
        if not _rooms[slug]:
            del _rooms[slug]


def _changed(slug: str) -> None:
    for ws in list(_rooms.get(slug, ())):
        spawn(_send(slug, ws))


async def listen() -> None:
    first = True
    while True:
        conn = None
        try:
            conn = await asyncpg.connect(config.DATABASE_URL)
            await conn.add_listener("calendar", lambda *a: _changed(a[3]))
            if not first:  # пока связи с базой не было, изменения могли пройти мимо
                for slug in list(_rooms):
                    _changed(slug)
            first = False
            while True:
                await asyncio.sleep(20)
                await conn.execute("SELECT 1", timeout=5)
        except Exception as e:
            log.warning("Живые обновления: %r", e)
            await asyncio.sleep(2)
        finally:
            if conn:
                conn.terminate()


@router.websocket("/ws/{slug}")
async def socket(ws: WebSocket, slug: str):
    if len(slug) > 64 or sum(map(len, _rooms.values())) >= MAX_SOCKETS:
        return await ws.close(1013)
    await ws.accept()
    _rooms[slug].add(ws)
    try:
        while True:  # от страницы ничего не ждём, чтение нужно, чтобы заметить закрытие
            await ws.receive_text()
    except (WebSocketDisconnect, KeyError):
        pass
    finally:
        _leave(slug, ws)


@asynccontextmanager
async def _lifespan(_: FastAPI):
    spawn(listen())
    print(f"[mesto-ws] порт={config.WS_PORT}", flush=True)
    yield
    cancel_spawned()


app = FastAPI(title="Есть место: живые обновления", lifespan=_lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(router)


@app.get("/health")
async def health():
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.live:app", host=config.HOST, port=config.WS_PORT, log_level="warning", ws_max_size=1024)
