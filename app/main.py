"""Приложение: API, имитация внешней системы, страницы."""
import asyncio
import html
import json
import re
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException

from . import api, bookings, bot, config, db, live, messenger, photos, webhooks
from .util import AppError, cancel_spawned, log, safe_equal, spawn

MAX_BODY = 50_000


async def _cleanup() -> None:
    while True:
        await asyncio.sleep(3600)
        try:
            await db.pool().execute("DELETE FROM sessions WHERE expires_at < now()")
        except Exception as e:
            log.warning("Очистка сессий: %r", e)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await db.connect()
    await db.migrate()
    spawn(webhooks.worker())
    spawn(_cleanup())
    if config.WS_INLINE:
        spawn(live.listen())
    bot.start()
    print(f"[mesto] {config.PUBLIC_URL} порт={config.PORT} telegram={bool(config.TG_TOKEN)} "
          f"max={bool(config.MAX_TOKEN)} maxPolling={config.MAX_POLLING}", flush=True)
    yield
    cancel_spawned()
    await messenger.close()
    await db.close()


app = FastAPI(title="Есть место", version="2.0.0", lifespan=lifespan, docs_url=None, redoc_url=None,
              openapi_url="/api/openapi.json", servers=[{"url": config.BASE_PATH.rstrip("/") or "/"}])
app.include_router(api.router)
if config.WS_INLINE:
    app.include_router(live.router)


@app.middleware("http")
async def _guard(request: Request, call_next):
    size = request.headers.get("content-length", "0")
    limit = photos.MAX_BYTES if request.url.path == "/api/calendar/photo" else MAX_BODY
    if not size.isdigit() or int(size) > limit:
        return JSONResponse({"error": "Слишком большой запрос"}, 413)
    response = await call_next(request)
    # Telegram Web открывает мини-приложение во фрейме, поэтому X-Frame-Options не ставим
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


# ---------- ошибки ----------
@app.exception_handler(AppError)
async def _app_error(_: Request, e: AppError):
    return JSONResponse({"error": e.message, "code": e.code}, e.status)


@app.exception_handler(RequestValidationError)
async def _bad_request(_: Request, e: RequestValidationError):
    return JSONResponse({"error": "Проверьте данные и попробуйте ещё раз", "fields": [".".join(map(str, x["loc"][1:])) for x in e.errors()]}, 400)


@app.exception_handler(HTTPException)
async def _http_error(request: Request, e: HTTPException):
    if request.url.path.startswith("/api/") or request.method not in ("GET", "HEAD"):
        return JSONResponse({"error": "Нет такого метода"}, e.status_code)
    return _page(404, "Страница не найдена")


@app.exception_handler(Exception)
async def _crash(_: Request, e: Exception):  # трассировку в лог пишет uvicorn
    return JSONResponse({"error": "Что-то сломалось на сервере. Попробуйте ещё раз"}, 500)


# ---------- имитация внешней системы ----------
@app.post("/mock-crm/{slug}", tags=["Имитация CRM"])
async def mock_crm(slug: str, request: Request):
    """Принимает вебхуки, как это делала бы CRM: проверяет подпись и отсеивает дубли."""
    body = await request.body()
    secret = await db.pool().fetchval("SELECT webhook_secret FROM calendars WHERE slug=$1", slug)
    found = re.fullmatch(r"t=(\d{1,12}),v1=([0-9a-f]{64})", request.headers.get("x-mesto-signature", ""), re.ASCII)
    if not secret or not found or abs(time.time() - int(found[1])) > 300 or not safe_equal(webhooks.sign(secret, found[1], body), found[2]):
        raise AppError(401, "bad signature")
    event = json.loads(body)
    await db.pool().execute("INSERT INTO mock_crm_events (delivery_id, slug, event, payload) VALUES ($1,$2,$3,$4) ON CONFLICT DO NOTHING",
                            event["id"], slug, event["event"], event)
    return {"ok": True}


# ---------- страницы ----------
_PUBLIC = config.ROOT / "public"
_TEMPLATE = (_PUBLIC / "index.html").read_text("utf-8")
_DESC = "Откройте часы для записи и отправьте клиентам одну ссылку. Работает на сайте, в Telegram и в MAX."


def _page(status: int, title: str, desc: str = _DESC) -> HTMLResponse:
    values = {"BASE": config.BASE_PATH, "TITLE": title, "DESC": desc, "DEMO": config.DEMO_SLUG}
    text = re.sub(r"\{\{(\w+)\}\}", lambda x: html.escape(values[x[1]]), _TEMPLATE)
    return HTMLResponse(text, status, {"Cache-Control": "no-cache"})


@app.get("/health", include_in_schema=False)
async def health():
    await db.pool().fetchval("SELECT 1")
    return {"ok": True}


@app.get("/docs", include_in_schema=False)
async def docs():
    return get_swagger_ui_html(openapi_url=f"{config.BASE_PATH}api/openapi.json", title="Есть место: API")


@app.api_route("/c/{slug}", methods=["GET", "HEAD"], include_in_schema=False)
async def calendar_page(slug: str):
    cal = await db.pool().fetchrow(f"{bookings.CALENDAR} WHERE c.slug=$1", slug)
    if not cal:
        return _page(404, "Календарь не найден")
    return _page(200, f"{bookings.title(cal)}: онлайн-запись", "Выберите день и время")


async def app_page():
    return _page(200, "Есть место: онлайн-запись по одной ссылке")


for _path in ("/", "/index.html", "/start", "/my", "/admin", "/admin/schedule", "/admin/instructors", "/admin/integration"):
    app.add_api_route(_path, app_page, methods=["GET", "HEAD"], include_in_schema=False)


class _Static(StaticFiles):
    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "public, max-age=604800" if path.startswith(("fonts", "vendor", "img")) else "no-cache"
        return response


app.mount("/", _Static(directory=_PUBLIC))
