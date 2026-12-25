"""Запись и отмена. Главное правило: участников никогда не больше, чем мест."""
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

import asyncpg

from . import db, instructors, schedule
from .util import AppError, iso

CALENDAR = """SELECT c.*, u.first_name AS owner_first, u.last_name AS owner_last
              FROM calendars c JOIN users u ON u.id = c.owner_id"""


@dataclass
class Result:
    booking: asyncpg.Record
    calendar: asyncpg.Record
    taken: int
    instructor: dict | None


def title(c: asyncpg.Record) -> str:
    return c["business_name"] or f"{c['owner_first']} {c['owner_last']}".strip()


async def _enqueue(conn: asyncpg.Connection, event: str, r: Result) -> None:
    """Событие пишется в той же транзакции, что и запись: либо есть оба, либо ни одного."""
    b, cal = r.booking, r.calendar
    event_id = str(uuid.uuid4())
    payload = {
        "id": event_id, "event": event, "createdAt": iso(datetime.now(timezone.utc)),
        "booking": {"id": b["id"], "status": b["status"], "startsAt": iso(b["starts_at"]),
                    "endsAt": iso(b["starts_at"] + schedule.LESSON), "durationMinutes": 60, "source": b["source"]},
        "client": {"firstName": b["first_name"], "lastName": b["last_name"], "phone": b["phone"]},
        "calendar": {"slug": cal["slug"], "name": title(cal), "timezone": cal["timezone"],
                     "format": cal["format"], "capacity": cal["capacity"], "taken": r.taken},
        **({"instructor": r.instructor} if r.instructor else {}),
    }
    for destination in ["internal"] + (["external"] if cal["webhook_url"] else []):
        await conn.execute(
            "INSERT INTO webhook_deliveries (id, calendar_id, event, payload, destination) VALUES ($1,$2,$3,$4,$5)",
            uuid.uuid4(), cal["id"], event, payload, destination)


async def book(slug: str, user: asyncpg.Record, at: datetime, source: str) -> Result:
    """Строка календаря блокируется до конца транзакции, поэтому параллельные запросы на последнее
    место идут по очереди. Уникальный индекс по номеру места страхует на уровне базы."""
    async with db.pool().acquire() as conn, conn.transaction():
        cal = await conn.fetchrow(f"{CALENDAR} WHERE c.slug=$1 FOR UPDATE OF c", slug)
        if not cal:
            raise AppError(404, "Такого календаря нет. Проверьте ссылку")
        weekly = await conn.fetch("SELECT weekday, start_min FROM weekly_slots WHERE calendar_id=$1", cal["id"])
        if not schedule.is_open([tuple(w) for w in weekly], cal["timezone"], at):
            raise AppError(409, "Это время уже закрыто для записи. Выберите другое", "closed")
        active = await conn.fetch(
            "SELECT seat, client_id FROM bookings WHERE calendar_id=$1 AND starts_at=$2 AND status='active'", cal["id"], at)
        if any(b["client_id"] == user["id"] for b in active):
            raise AppError(409, "Вы уже записаны на это время", "already")
        if len(active) >= cal["capacity"]:
            raise AppError(409, "Последнее место только что заняли. Выберите другое время", "full")
        used = {b["seat"] for b in active}
        seat = next(n for n in range(1, len(used) + 2) if n not in used)
        booking = await conn.fetchrow(
            """INSERT INTO bookings (calendar_id, client_id, starts_at, seat, first_name, last_name, phone, source)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8) RETURNING *""",
            cal["id"], user["id"], at, seat, user["first_name"], user["last_name"], user["phone"], source)
        result = Result(booking, cal, len(active) + 1, await instructors.of_booking(conn, booking["id"]))
        await _enqueue(conn, "booking.created", result)
        return result


async def cancel(booking_id: int, user: asyncpg.Record) -> Result:
    async with db.pool().acquire() as conn, conn.transaction():
        calendar_id = await conn.fetchval("SELECT calendar_id FROM bookings WHERE id=$1 AND client_id=$2", booking_id, user["id"])
        if not calendar_id:
            raise AppError(404, "Запись не найдена")
        cal = await conn.fetchrow(f"{CALENDAR} WHERE c.id=$1 FOR UPDATE OF c", calendar_id)
        booking = await conn.fetchrow(
            """UPDATE bookings SET status='cancelled', cancelled_at=now()
               WHERE id=$1 AND status='active' AND starts_at > now() RETURNING *""", booking_id)
        if not booking:
            raise AppError(409, "Эту запись уже нельзя отменить: она отменена или время прошло")
        taken = await conn.fetchval(
            "SELECT count(*) FROM bookings WHERE calendar_id=$1 AND starts_at=$2 AND status='active'", calendar_id, booking["starts_at"])
        result = Result(booking, cal, taken, await instructors.of_booking(conn, booking_id))
        await _enqueue(conn, "booking.cancelled", result)
        return result
