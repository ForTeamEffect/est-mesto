"""Демо-календарь: вымышленная студия, ведущие и участники. Повторный запуск ничего не дублирует.

Запуск: python -m scripts.seed_demo
"""
import asyncio
import secrets
from datetime import timedelta

from app import config, db, schedule

WEEK = {1: [11, 18, 19, 20], 2: [18, 19, 20], 3: [11, 18, 19, 20], 4: [18, 19, 20], 5: [18, 19], 6: [11, 12, 13, 16], 7: [12, 13]}
PEOPLE = [("Анна", "Соколова"), ("Игорь", "Мельник"), ("Дарья", "Котова"), ("Павел", "Яшин"),
          ("Лена", "Орлова"), ("Тимур", "Ахметов"), ("Ольга", "Белова"), ("Марк", "Зимин")]
LOAD = [5, 8, 3, 6, 2, 7, 4, 1, 8, 0, 3]


async def user(phone: str, first: str, last: str):
    return await db.pool().fetchrow(
        """INSERT INTO users (phone, first_name, last_name) VALUES ($1,$2,$3)
           ON CONFLICT (phone) DO UPDATE SET phone=EXCLUDED.phone RETURNING *""", phone, first, last)


async def bookings(calendar_id: int) -> None:
    people = [await user(f"+7000000001{i}", *n) for i, n in enumerate(PEOPLE)]
    weekly = [(d, h * 60) for d, hours in WEEK.items() for h in hours]
    slots = [s for _, day in schedule.expand(weekly, "Europe/Moscow", days=10) for s in day]
    for k, slot in enumerate(slots):
        for i, p in enumerate(people[:LOAD[k % len(LOAD)]]):
            await db.pool().execute(
                """INSERT INTO bookings (calendar_id, client_id, starts_at, seat, first_name, last_name, phone)
                   VALUES ($1,$2,$3,$4,$5,$6,$7)""",
                calendar_id, p["id"], slot.starts_at, i + 1, p["first_name"], p["last_name"], p["phone"])


async def teachers(calendar_id: int) -> None:
    """Часть занятий намеренно без ведущего, и одна замена на дату: так видно все состояния."""
    p = db.pool()
    alina, roman = [await p.fetchval("INSERT INTO instructors (calendar_id, name) VALUES ($1,$2) RETURNING id", calendar_id, n)
                    for n in ("Алина Рощина", "Роман Гай")]
    await p.execute("UPDATE weekly_slots SET instructor_id=$2 WHERE calendar_id=$1 AND weekday IN (1,3,6)", calendar_id, alina)
    await p.execute("UPDATE weekly_slots SET instructor_id=$2 WHERE calendar_id=$1 AND weekday IN (2,4) AND start_min < 1200", calendar_id, roman)
    monday = next(day for day, _ in schedule.expand([], "Europe/Moscow") if day.isoweekday() == 1) + timedelta(days=7)
    await p.execute("INSERT INTO slot_overrides VALUES ($1,$2,1080,$3) ON CONFLICT DO NOTHING", calendar_id, monday, roman)


async def main() -> None:
    await db.connect()
    await db.migrate()
    p = db.pool()
    owner = await user("+70000000001", "Вера", "Лебедева")
    calendar_id = await p.fetchval(
        """INSERT INTO calendars (owner_id, slug, business_name, format, capacity, webhook_secret)
           VALUES ($1,$2,'Студия танца «Босса»','group',8,$3) ON CONFLICT DO NOTHING RETURNING id""",
        owner["id"], config.DEMO_SLUG, secrets.token_hex(24))
    if calendar_id:
        for day, hours in WEEK.items():
            for h in hours:
                await p.execute("INSERT INTO weekly_slots (calendar_id, weekday, start_min) VALUES ($1,$2,$3)", calendar_id, day, h * 60)
        await bookings(calendar_id)
        print(f"Демо создано: /c/{config.DEMO_SLUG}")
    demo = await p.fetchval("SELECT id FROM calendars WHERE slug=$1 AND owner_id=$2", config.DEMO_SLUG, owner["id"])
    if demo and not await p.fetchval("SELECT EXISTS (SELECT 1 FROM instructors WHERE calendar_id=$1)", demo):
        await teachers(demo)
        print("Ведущие добавлены в демо")
    await db.close()


if __name__ == "__main__":
    asyncio.run(main())
