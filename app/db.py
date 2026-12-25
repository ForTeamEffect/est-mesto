"""Пул PostgreSQL и миграции."""
import json

import asyncpg

from . import config

_pool: asyncpg.Pool | None = None


async def _setup(conn: asyncpg.Connection) -> None:
    await conn.set_type_codec("jsonb", schema="pg_catalog", encoder=json.dumps, decoder=json.loads)


async def connect() -> None:
    global _pool
    _pool = await asyncpg.create_pool(config.DATABASE_URL, min_size=1, max_size=10, init=_setup)


async def close() -> None:
    await pool().close()


def pool() -> asyncpg.Pool:
    assert _pool, "Сначала db.connect()"
    return _pool


async def migrate() -> None:
    async with pool().acquire() as conn:
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
        done = {r["name"] for r in await conn.fetch("SELECT name FROM schema_migrations")}
        for file in sorted((config.ROOT / "migrations").glob("*.sql")):
            if file.name in done:
                continue
            async with conn.transaction():
                await conn.execute(file.read_text("utf-8"))
                await conn.execute("INSERT INTO schema_migrations (name) VALUES ($1)", file.name)
            print(f"[migrate] {file.name}", flush=True)
