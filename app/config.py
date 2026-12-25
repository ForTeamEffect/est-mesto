"""Настройки из окружения и файла .env. Переменные окружения важнее файла."""
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    path = ROOT / ".env"
    if os.getenv("NO_DOTENV") or not path.exists():
        return
    for line in path.read_text("utf-8").splitlines():
        m = re.match(r"\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$", line)
        if m:
            os.environ.setdefault(m[1], re.sub(r"^(['\"])(.*)\1$", r"\2", m[2]))


_load_dotenv()
_env = os.environ.get


def _flag(name: str) -> bool:
    return _env(name) == "1"


PORT = int(_env("PORT") or 3200)
WS_PORT = int(_env("WS_PORT") or 3201)
# 0, если вебсокеты обслуживает отдельный процесс python -m app.live
WS_INLINE = _env("WS_INLINE") != "0"
HOST = _env("HOST") or "127.0.0.1"
PUBLIC_URL = (_env("PUBLIC_URL") or f"http://localhost:{PORT}").rstrip("/")
BASE_PATH = urlsplit(PUBLIC_URL).path.rstrip("/") + "/"  # "/" или "/mesto/"
DATABASE_URL = _env("DATABASE_URL") or "postgres://localhost:5432/mesto"
TEST_CODE = _env("TEST_CODE") or "0000"
HORIZON_DAYS = int(_env("HORIZON_DAYS") or 28)
SESSION_DAYS = 60
INIT_DATA_TTL = int(_env("INIT_DATA_TTL") or 86400)
DEMO_SLUG = _env("DEMO_SLUG") or "demo"
# Только для тестов: разрешает вебхуки на http и внутренние адреса
ALLOW_PRIVATE_WEBHOOKS = _flag("ALLOW_PRIVATE_WEBHOOKS")

TG_TOKEN = _env("TG_BOT_TOKEN") or ""
TG_USERNAME = (_env("TG_BOT_USERNAME") or "").lstrip("@")
TG_PROXY = _env("TG_PROXY") or None
TG_MINI_APP = _flag("TG_MINI_APP")  # в BotFather включён Main Mini App: работают ссылки ?startapp=

MAX_TOKEN = _env("MAX_BOT_TOKEN") or ""
MAX_USERNAME = (_env("MAX_BOT_USERNAME") or "").lstrip("@")
MAX_API_URL = (_env("MAX_API_URL") or "https://platform-api2.max.ru").rstrip("/")
MAX_CA_FILE = _env("MAX_CA_FILE") or None  # API MAX подписан УЦ Минцифры
MAX_POLLING = _flag("MAX_POLLING")  # только если этого бота больше никто не опрашивает
MAX_MINI_APP = _flag("MAX_MINI_APP")  # когда адрес мини-приложения в кабинете MAX ведёт сюда

BOT_TOKENS = {"telegram": TG_TOKEN, "max": MAX_TOKEN}
