"""Ведущие: недельное назначение и замены на дату.

Кто ведёт занятие: замена на эту дату, если она есть, иначе назначение «каждую неделю».
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import asyncpg

from . import config, db, schedule
from .util import AppError

_LOCAL = "(b.starts_at AT TIME ZONE c.timezone)"


def _minutes(ts: str) -> str:
    return f"(extract(hour FROM {ts}) * 60 + extract(minute FROM {ts}))::int"


# Присоединяет к записи (b) и её календарю (c) имя ведущего: i.id, i.name
JOIN = f"""
  LEFT JOIN slot_overrides o ON o.calendar_id = c.id AND o.date = {_LOCAL}::date AND o.start_min = {_minutes(_LOCAL)}
  LEFT JOIN weekly_slots w ON w.calendar_id = c.id AND w.weekday = extract(isodow FROM {_LOCAL}) AND w.start_min = {_minutes(_LOCAL)}
  LEFT JOIN instructors i ON i.id = CASE WHEN o.calendar_id IS NOT NULL THEN o.instructor_id ELSE w.instructor_id END"""


@dataclass
class Roster:
    """Все назначения одного календаря."""
    names: dict[int, str]
    weekly: dict[tuple[int, int], int | None]  # (день недели, минуты) → ведущий
    overrides: dict[tuple[date, int], int | None]  # (дата, минуты) → ведущий

    def who(self, day: date, start_min: int) -> int | None:
        if (day, start_min) in self.overrides:
            return self.overrides[day, start_min]
        return self.weekly.get((day.isoweekday(), start_min))

    def name(self, day: date, start_min: int) -> str | None:
        return self.names.get(self.who(day, start_min))


async def load(calendar_id: int, conn: asyncpg.Connection | asyncpg.Pool | None = None) -> Roster:
    conn = conn or db.pool()
    names = await conn.fetch("SELECT id, name FROM instructors WHERE calendar_id=$1 ORDER BY created_at, id", calendar_id)
    weekly = await conn.fetch("SELECT * FROM weekly_slots WHERE calendar_id=$1 ORDER BY weekday, start_min", calendar_id)
    # Со вчерашнего дня: занятие могло начаться до полуночи и ещё идти
    overrides = await conn.fetch(
        "SELECT * FROM slot_overrides WHERE calendar_id=$1 AND date >= current_date - 2 ORDER BY date, start_min", calendar_id)
    return Roster(
        {r["id"]: r["name"] for r in names},
        {(r["weekday"], r["start_min"]): r["instructor_id"] for r in weekly},
        {(r["date"], r["start_min"]): r["instructor_id"] for r in overrides})


async def of_booking(conn: asyncpg.Connection, booking_id: int) -> dict | None:
    r = await conn.fetchrow(
        f"SELECT i.id, i.name FROM bookings b JOIN calendars c ON c.id=b.calendar_id {JOIN} WHERE b.id=$1", booking_id)
    return {"id": r["id"], "name": r["name"]} if r and r["id"] else None


def _check_known(roster: Roster, rows: list[tuple]) -> None:
    if not {row[2] for row in rows} - {None} <= roster.names.keys():
        raise AppError(409, "Этого ведущего уже удалили. Обновите страницу", "stale")


async def set_weekly(conn: asyncpg.Connection, calendar_id: int, roster: Roster, rows: list[tuple[int, int, int | None]]) -> None:
    """Назначает ведущих на каждую неделю. Вызывать внутри транзакции с блокировкой календаря."""
    _check_known(roster, rows)
    for wd, m, who in rows:
        if (wd, m) not in roster.weekly:
            raise AppError(409, "Расписание изменилось: один из часов уже закрыт. Обновите страницу", "stale")
        await conn.execute("UPDATE weekly_slots SET instructor_id=$4 WHERE calendar_id=$1 AND weekday=$2 AND start_min=$3",
                           calendar_id, wd, m, who)
        roster.weekly[wd, m] = who


async def assign(calendar: asyncpg.Record, *, opens: list[tuple[int, int]],
                 weekly: list[tuple[int, int, int | None]], dates: list[tuple[date, int, int | None]]) -> None:
    """Сохраняет черновик админа целиком или не сохраняет ничего."""
    async with db.pool().acquire() as conn, conn.transaction():
        await conn.execute("SELECT 1 FROM calendars WHERE id=$1 FOR UPDATE", calendar["id"])
        roster = await load(calendar["id"], conn)
        _check_known(roster, [*weekly, *dates])

        for wd, m in opens:
            if (wd, m) in roster.weekly:
                continue
            if any(d == wd and abs(m - other) < 60 for d, other in roster.weekly):
                raise AppError(400, "Занятия длятся 60 минут и не должны пересекаться")
            await conn.execute("INSERT INTO weekly_slots (calendar_id, weekday, start_min) VALUES ($1,$2,$3)", calendar["id"], wd, m)
            roster.weekly[wd, m] = None

        await set_weekly(conn, calendar["id"], roster, weekly)

        today, _ = schedule.local(datetime.now(timezone.utc), calendar["timezone"])
        booked = await booked_counts(calendar, conn)
        for day, m, who in dates:
            if not today <= day <= today + timedelta(days=config.HORIZON_DAYS + 7):
                raise AppError(400, "Замену можно поставить только на ближайшие недели")
            regular = (day.isoweekday(), m)
            if regular not in roster.weekly and (day, m) not in booked:
                raise AppError(409, "Расписание изменилось: один из часов уже закрыт. Обновите страницу", "stale")
            if regular in roster.weekly and roster.weekly[regular] == who:  # как обычно: замена не нужна
                await conn.execute("DELETE FROM slot_overrides WHERE calendar_id=$1 AND date=$2 AND start_min=$3", calendar["id"], day, m)
            else:
                await conn.execute(
                    """INSERT INTO slot_overrides (calendar_id, date, start_min, instructor_id) VALUES ($1,$2,$3,$4)
                       ON CONFLICT (calendar_id, date, start_min) DO UPDATE SET instructor_id=EXCLUDED.instructor_id""",
                    calendar["id"], day, m, who)


async def booked_counts(calendar: asyncpg.Record, conn: asyncpg.Connection | asyncpg.Pool | None = None) -> dict[tuple[date, int], int]:
    rows = await (conn or db.pool()).fetch(
        "SELECT starts_at, count(*)::int AS n FROM bookings WHERE calendar_id=$1 AND status='active' AND starts_at > now() GROUP BY 1", calendar["id"])
    return {schedule.local(r["starts_at"], calendar["timezone"]): r["n"] for r in rows}


async def replace_weekly(conn: asyncpg.Connection, calendar: asyncpg.Record, new_tz: str, slots: set[tuple[int, int]]) -> None:
    """Меняет рабочие часы, не теряя ведущих."""
    cid, old_tz = calendar["id"], calendar["timezone"]
    roster = await load(cid, conn)
    old = roster.weekly
    removed, added = old.keys() - slots, slots - old.keys()

    # Час закрывают или меняют пояс, а сделанные записи остаются: закрепляем за ними ведущего по датам
    for r in await conn.fetch("SELECT DISTINCT starts_at FROM bookings WHERE calendar_id=$1 AND status='active' AND starts_at > now()", cid):
        day, m = schedule.local(r["starts_at"], old_tz)
        who = roster.who(day, m)
        if new_tz != old_tz or (who and (day.isoweekday(), m) in removed):
            new_day, new_m = schedule.local(r["starts_at"], new_tz)
            await conn.execute(
                """INSERT INTO slot_overrides (calendar_id, date, start_min, instructor_id) VALUES ($1,$2,$3,$4)
                   ON CONFLICT (calendar_id, date, start_min) DO UPDATE SET instructor_id=EXCLUDED.instructor_id""",
                cid, new_day, new_m, who)

    for wd, m in removed:
        await conn.execute("DELETE FROM weekly_slots WHERE calendar_id=$1 AND weekday=$2 AND start_min=$3", cid, wd, m)
    for wd, m in added:
        # Сдвиг 10:00 → 10:30 это то же занятие: ведущий и замены переезжают
        before = (wd, m - 30 if m % 60 else m + 30)
        moved = before in removed
        await conn.execute("INSERT INTO weekly_slots (calendar_id, weekday, start_min, instructor_id) VALUES ($1,$2,$3,$4)",
                           cid, wd, m, old[before] if moved else None)
        if moved:
            await conn.execute(
                """INSERT INTO slot_overrides SELECT calendar_id, date, $4, instructor_id FROM slot_overrides
                   WHERE calendar_id=$1 AND extract(isodow FROM date)=$2 AND start_min=$3 AND date >= current_date - 1
                   ON CONFLICT DO NOTHING""", cid, wd, before[1], m)
