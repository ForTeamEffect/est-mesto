"""API-тесты идут через настоящий сервер и настоящий Postgres. База очищается при каждом запуске."""
import asyncio
import os
import threading
import time

os.environ.update(NO_DOTENV="1", ALLOW_PRIVATE_WEBHOOKS="1", TG_BOT_TOKEN="", MAX_BOT_TOKEN="",
                  DATABASE_URL=os.getenv("TEST_DATABASE_URL", "postgres://localhost:5432/mesto_test"),
                  PORT=os.getenv("TEST_PORT", "3299"))
assert "test" in os.environ["DATABASE_URL"].rsplit("/", 1)[1], "В имени тестовой базы должно быть слово test"

import asyncpg
import httpx
import pytest
import uvicorn

from app import config, util


class Server:
    base = f"http://127.0.0.1:{config.PORT}"

    def __init__(self):
        self.http = httpx.Client(base_url=self.base, timeout=30, trust_env=False, limits=httpx.Limits(max_connections=50))
        self.count = 0

    def call(self, method, url, body=None, token=None):
        r = self.http.request(method, "/api" + url, json=body, headers={"authorization": f"Bearer {token}"} if token else {})
        return r.status_code, r.json()

    def ok(self, method, url, body=None, token=None):
        status, data = self.call(method, url, body, token)
        assert status == 200, data
        return data

    def run(self, coro):
        """Выполнить корутину в цикле событий сервера."""
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(30)

    def sql(self, query, *args):
        from app import db
        return self.run(db.pool().fetch(query, *args))

    def login(self, first="Анна", last="Тестова"):
        self.count += 1
        util._hits.pop("codeip:127.0.0.1", None)  # все тесты идут с одного адреса
        phone = f"+7900000{1000 + self.count}"
        self.ok("POST", "/auth/code", {"phone": phone})
        return self.ok("POST", "/auth/verify", {"phone": phone, "code": "0000", "firstName": first, "lastName": last})["token"]


async def _reset():
    conn = await asyncpg.connect(config.DATABASE_URL)
    await conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    await conn.close()


@pytest.fixture(scope="session")
def server():
    asyncio.run(_reset())
    s = Server()
    uv = uvicorn.Server(uvicorn.Config("app.main:app", port=config.PORT, log_level="warning"))

    async def serve():
        s.loop = asyncio.get_running_loop()
        await uv.serve()

    thread = threading.Thread(target=asyncio.run, args=(serve(),), daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not uv.started:
        assert thread.is_alive() and time.time() < deadline, "Сервер не запустился"
        time.sleep(0.05)
    yield s
    s.http.close()
    uv.should_exit = True
    thread.join(10)
