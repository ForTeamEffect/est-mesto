"""HTTP API."""
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Annotated
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, Header, Path, Request
from fastapi.responses import Response

from . import bookings, config, db, initdata, instructors, messenger, photos, schedule, webhooks
from . import models as m
from .util import AppError, clean, iso, make_slug, normalize_phone, rate_limit, safe_equal, sha, spawn

router = APIRouter(prefix="/api")
Id = Annotated[int, Path(ge=1, le=2**53)]


# ---------- вход ----------
def _token(authorization: Annotated[str, Header()] = "") -> str:
    return authorization.removeprefix("Bearer ")


Token = Annotated[str, Depends(_token)]


async def _session_user(token: str) -> asyncpg.Record | None:
    return await db.pool().fetchrow(
        "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=$1 AND s.expires_at > now()", sha(token)) if token else None


async def _require_user(token: Token) -> asyncpg.Record:
    user = await _session_user(token)
    if not user:
        raise AppError(401, "Войдите по номеру телефона", "auth")
    return user


User = Annotated[asyncpg.Record, Depends(_require_user)]


async def _require_calendar(user: User) -> asyncpg.Record:
    cal = await db.pool().fetchrow(f"{bookings.CALENDAR} WHERE c.owner_id=$1", user["id"])
    if not cal:
        raise AppError(404, "Сначала создайте календарь", "nocalendar")
    return cal


OwnCalendar = Annotated[asyncpg.Record, Depends(_require_calendar)]


def _phone(raw: str) -> str:
    phone = normalize_phone(raw)
    if not phone:
        raise AppError(400, "Проверьте номер: нужно 11 цифр, например +7 900 123-45-67", "phone")
    return phone


def _user_view(u: asyncpg.Record) -> dict:
    return {"firstName": u["first_name"], "lastName": u["last_name"], "phone": u["phone"]}


async def _has_calendar(user_id: int) -> bool:
    return await db.pool().fetchval("SELECT EXISTS (SELECT 1 FROM calendars WHERE owner_id=$1)", user_id)


async def _open_session(user: asyncpg.Record) -> dict:
    token = secrets.token_urlsafe(32)
    await db.pool().execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES ($1,$2,$3)",
                            sha(token), user["id"], datetime.now(timezone.utc) + timedelta(days=config.SESSION_DAYS))
    return {"token": token, "user": _user_view(user), "hasCalendar": await _has_calendar(user["id"])}


async def _upsert_user(phone: str, first: str, last: str) -> asyncpg.Record:
    return await db.pool().fetchrow(
        """INSERT INTO users (phone, first_name, last_name) VALUES ($1,$2,$3)
           ON CONFLICT (phone) DO UPDATE SET first_name = COALESCE(NULLIF($2,''), users.first_name),
                                             last_name = COALESCE(NULLIF($3,''), users.last_name)
           RETURNING *""", phone, clean(first, 60), clean(last, 60))


async def _link(account: initdata.Account, user: asyncpg.Record) -> None:
    await db.pool().execute(
        """INSERT INTO messenger_links (platform, external_id, user_id) VALUES ($1,$2,$3)
           ON CONFLICT (platform, external_id) DO UPDATE SET user_id = EXCLUDED.user_id""",
        account.platform, account.external_id, user["id"])


def _account(data: m.Messenger | None) -> initdata.Account | None:
    return initdata.account(data.platform, data.init_data) if data else None


@router.post("/auth/code")
async def request_code(body: m.CodeRequest, request: Request):
    phone = _phone(body.phone)
    rate_limit(f"code:{phone}", 6, 600)
    rate_limit(f"codeip:{request.client.host if request.client else ''}", 60, 600)
    # Здесь подключается SMS-провайдер. В тестовом режиме код всегда один.
    await db.pool().execute(
        """INSERT INTO auth_codes (phone, code_hash, expires_at) VALUES ($1,$2, now()+interval '10 minutes')
           ON CONFLICT (phone) DO UPDATE SET code_hash=EXCLUDED.code_hash, attempts=0, expires_at=EXCLUDED.expires_at""",
        phone, sha(phone + config.TEST_CODE))
    return {"ok": True, "testMode": True}


@router.post("/auth/verify")
async def verify_code(body: m.Verify):
    phone = _phone(body.phone)
    rate_limit(f"verify:{phone}", 15, 600)
    code_hash = await db.pool().fetchval(
        "UPDATE auth_codes SET attempts=attempts+1 WHERE phone=$1 AND expires_at > now() AND attempts < 5 RETURNING code_hash", phone)
    if not code_hash:
        raise AppError(400, "Код устарел. Запросите новый", "expired")
    if not safe_equal(code_hash, sha(phone + clean(body.code, 10))):
        raise AppError(400, "Неверный код. Для теста подходит 0000", "code")
    await db.pool().execute("DELETE FROM auth_codes WHERE phone=$1", phone)
    user = await _upsert_user(phone, body.first_name, body.last_name)
    if account := _account(body.messenger):
        await _link(account, user)
    return await _open_session(user)


@router.post("/auth/messenger")
async def messenger_login(body: m.MessengerLogin):
    """Вход из мини-приложения: по привязке или по подписанному контакту Telegram."""
    account = _account(body)
    if not account:
        raise AppError(401, "Не удалось проверить данные мессенджера. Закройте и откройте приложение снова", "initdata")
    rate_limit(f"msg:{account.platform}:{account.external_id}", 60, 600)
    if account.platform == "telegram" and body.contact:
        phone = normalize_phone(initdata.telegram_contact_phone(body.contact, account.external_id))
        if not phone:
            raise AppError(400, "Telegram не подтвердил номер. Введите его вручную")
        user = await _upsert_user(phone, body.first_name, body.last_name)
        await _link(account, user)
        return await _open_session(user)
    user = await db.pool().fetchrow(
        "SELECT u.* FROM messenger_links l JOIN users u ON u.id=l.user_id WHERE l.platform=$1 AND l.external_id=$2",
        account.platform, account.external_id)
    if user:
        return await _open_session(user)
    return {"token": None, "profile": {"firstName": account.first_name, "lastName": account.last_name}}


@router.post("/auth/logout")
async def logout(body: m.Logout, user: User, token: Token):
    await db.pool().execute("DELETE FROM sessions WHERE token_hash=$1", sha(token))
    if account := _account(body.messenger):
        await db.pool().execute("DELETE FROM messenger_links WHERE platform=$1 AND external_id=$2", account.platform, account.external_id)
    return {"ok": True}


@router.get("/me")
async def me(user: User):
    return {"user": _user_view(user), "hasCalendar": await _has_calendar(user["id"])}


# ---------- календарь администратора ----------
async def _calendar_view(calendar_id: int) -> dict:
    c = await db.pool().fetchrow(f"{bookings.CALENDAR} WHERE c.id=$1", calendar_id)
    roster = await instructors.load(calendar_id)
    return {"slug": c["slug"], "businessName": c["business_name"], "timezone": c["timezone"], "format": c["format"],
            "capacity": c["capacity"], "slots": [list(s) for s in roster.weekly], "links": messenger.links(c["slug"]),
            "photo": (await photos.versions([calendar_id])).get(calendar_id),
            "instructors": [{"id": i, "name": n} for i, n in roster.names.items()],
            "assigned": [[wd, start, who] for (wd, start), who in roster.weekly.items() if who]}


@router.post("/calendar")
async def create_calendar(body: m.NewCalendar, user: User):
    if not user["first_name"] or not user["last_name"]:
        raise AppError(400, "Укажите имя и фамилию")
    name = clean(body.business_name, 80)
    # Повторная регистрация с тем же номером возвращает уже созданный календарь
    await db.pool().execute(
        "INSERT INTO calendars (owner_id, slug, business_name, timezone, webhook_secret) VALUES ($1,$2,$3,$4,$5) ON CONFLICT (owner_id) DO NOTHING",
        user["id"], make_slug(name or user["last_name"]), name,
        body.timezone if schedule.valid_zone(body.timezone) else "Europe/Moscow", secrets.token_hex(24))
    return await _calendar_view(await db.pool().fetchval("SELECT id FROM calendars WHERE owner_id=$1", user["id"]))


@router.get("/calendar")
async def get_calendar(cal: OwnCalendar):
    return await _calendar_view(cal["id"])


@router.put("/calendar")
async def save_calendar(body: m.CalendarSettings, cal: OwnCalendar):
    capacity = body.capacity if body.format == "group" else 1
    if not 1 <= capacity <= 100:
        raise AppError(400, "Количество участников: от 1 до 100")
    if not schedule.valid_zone(body.timezone):
        raise AppError(400, "Выберите часовой пояс из списка")
    ordered = sorted(body.slots)
    if any(a[0] == b[0] and b[1] - a[1] < 60 for a, b in zip(ordered, ordered[1:])):
        raise AppError(400, "Занятия длятся 60 минут и не должны пересекаться")
    async with db.pool().acquire() as conn, conn.transaction():
        locked = await conn.fetchrow("SELECT * FROM calendars WHERE id=$1 FOR UPDATE", cal["id"])
        await instructors.replace_weekly(conn, locked, body.timezone, set(ordered))
        if body.assigned:
            await instructors.set_weekly(conn, cal["id"], await instructors.load(cal["id"], conn), body.assigned)
        await conn.execute("UPDATE calendars SET business_name=$2, timezone=$3, format=$4, capacity=$5 WHERE id=$1",
                           cal["id"], clean(body.business_name, 80), body.timezone, body.format, capacity)
    return await _calendar_view(cal["id"])


@router.put("/calendar/photo")
async def save_photo(request: Request, cal: OwnCalendar):
    """Тело запроса: сам файл JPG, PNG или WebP, до 1 МБ."""
    rate_limit(f"photo:{cal['id']}", 20, 600)
    return {"photo": await photos.save(cal["id"], await request.body())}


@router.delete("/calendar/photo")
async def delete_photo(cal: OwnCalendar):
    await db.pool().execute("DELETE FROM calendar_photos WHERE calendar_id=$1", cal["id"])
    return {"photo": None}


@router.get("/public/{slug}/photo")
async def photo(slug: str):
    data = await db.pool().fetchval("SELECT p.data FROM calendar_photos p JOIN calendars c ON c.id=p.calendar_id WHERE c.slug=$1", slug)
    if not data:
        raise AppError(404, "Фото нет")
    return Response(data, media_type="image/webp", headers={"Cache-Control": "public, max-age=604800"})


@router.get("/calendar/lessons")
async def lessons(cal: OwnCalendar):
    """Все занятия на ближайшие недели, включая пустые, и записавшиеся на них."""
    roster = await instructors.load(cal["id"])
    rows = await db.pool().fetch(
        """SELECT * FROM bookings WHERE calendar_id=$1 AND status='active' AND starts_at > now() - interval '1 hour'
           ORDER BY starts_at, seat""", cal["id"])
    days: dict = {day: {s.start_min: s.starts_at for s in slots} for day, slots in schedule.expand(roster.weekly, cal["timezone"])}
    people: dict = {}
    for b in rows:  # идущее сейчас занятие и записи на уже закрытые часы тоже показываем
        day, start = schedule.local(b["starts_at"], cal["timezone"])
        days.setdefault(day, {})[start] = b["starts_at"]
        people.setdefault((day, start), []).append(
            {"id": b["id"], "firstName": b["first_name"], "lastName": b["last_name"], "phone": b["phone"], "source": b["source"]})
    return {"capacity": cal["capacity"], "days": [
        {"date": day.isoformat(), "lessons": [
            {"startsAt": iso(at), "time": schedule.hhmm(start), "instructor": roster.name(day, start), "people": people.get((day, start), [])}
            for start, at in sorted(slots.items())]}
        for day, slots in sorted(days.items())]}


# ---------- ведущие ----------
async def _roster_view(cal: asyncpg.Record) -> dict:
    roster = await instructors.load(cal["id"])
    booked = await instructors.booked_counts(cal)
    today, now_min = schedule.local(datetime.now(timezone.utc), cal["timezone"])
    return {
        "today": today.isoformat(), "nowMin": now_min, "horizonDays": config.HORIZON_DAYS, "capacity": cal["capacity"],
        "instructors": [{"id": i, "name": n} for i, n in roster.names.items()],
        "weekly": [[wd, start, who] for (wd, start), who in roster.weekly.items()],
        "overrides": [[day.isoformat(), start, who] for (day, start), who in roster.overrides.items()],
        "booked": [[day.isoformat(), start, n] for (day, start), n in booked.items()],
    }


def _instructor_name(raw: str) -> str:
    name = clean(raw, 60)
    if not name:
        raise AppError(400, "Введите имя ведущего")
    return name


@router.get("/calendar/instructors")
async def get_instructors(cal: OwnCalendar):
    return await _roster_view(cal)


@router.post("/calendar/instructors")
async def add_instructor(body: m.InstructorName, cal: OwnCalendar):
    if await db.pool().fetchval("SELECT count(*) FROM instructors WHERE calendar_id=$1", cal["id"]) >= 100:
        raise AppError(400, "Ведущих может быть не больше 100")
    try:
        new_id = await db.pool().fetchval("INSERT INTO instructors (calendar_id, name) VALUES ($1,$2) RETURNING id",
                                          cal["id"], _instructor_name(body.name))
    except asyncpg.UniqueViolationError:
        raise AppError(409, "Ведущий с таким именем уже есть")
    return {"id": new_id, **await _roster_view(cal)}


# Объявлен раньше маршрутов с {instructor_id}
@router.put("/calendar/instructors/assign")
async def assign_instructors(body: m.Assignments, cal: OwnCalendar):
    await instructors.assign(cal, opens=body.open, weekly=body.weekly, dates=body.dates)
    return await _roster_view(cal)


@router.patch("/calendar/instructors/{instructor_id}")
async def rename_instructor(instructor_id: Id, body: m.InstructorName, cal: OwnCalendar):
    try:
        found = await db.pool().fetchval("UPDATE instructors SET name=$3 WHERE id=$1 AND calendar_id=$2 RETURNING id",
                                         instructor_id, cal["id"], _instructor_name(body.name))
    except asyncpg.UniqueViolationError:
        raise AppError(409, "Ведущий с таким именем уже есть")
    if not found:
        raise AppError(404, "Ведущий не найден")
    return await _roster_view(cal)


@router.delete("/calendar/instructors/{instructor_id}")
async def delete_instructor(instructor_id: Id, cal: OwnCalendar):
    if not await db.pool().fetchval("DELETE FROM instructors WHERE id=$1 AND calendar_id=$2 RETURNING id", instructor_id, cal["id"]):
        raise AppError(404, "Ведущий не найден")
    return await _roster_view(cal)


# ---------- интеграция ----------
async def _deliveries(calendar_id: int) -> list[dict]:
    rows = await db.pool().fetch("SELECT * FROM webhook_deliveries WHERE calendar_id=$1 ORDER BY created_at DESC, destination LIMIT 40", calendar_id)
    return [{"id": str(d["id"]), "event": d["event"], "destination": d["destination"], "status": d["status"], "attempts": d["attempts"],
             "code": d["response_code"], "error": d["last_error"], "at": iso(d["created_at"]), "payload": d["payload"]} for d in rows]


@router.get("/calendar/integration")
async def get_integration(cal: OwnCalendar):
    received = await db.pool().fetchval("SELECT count(*) FROM mock_crm_events WHERE slug=$1", cal["slug"])
    return {"url": cal["webhook_url"], "secret": cal["webhook_secret"], "deliveries": await _deliveries(cal["id"]), "mockReceived": received}


@router.put("/calendar/integration")
async def save_integration(body: m.Integration, cal: OwnCalendar):
    url = clean(body.url, 500)
    await db.pool().execute("UPDATE calendars SET webhook_url=$2 WHERE id=$1", cal["id"], webhooks.check_url(url) if url else None)
    return {"ok": True}


@router.post("/calendar/integration/{delivery_id}/retry")
async def retry_delivery(delivery_id: UUID, cal: OwnCalendar):
    rate_limit(f"retry:{cal['id']}", 20, 60)
    if not await db.pool().fetchval(
            """UPDATE webhook_deliveries SET status='pending', attempts=0, next_attempt_at=now()
               WHERE id=$1 AND calendar_id=$2 AND status <> 'delivered' RETURNING id""", delivery_id, cal["id"]):
        raise AppError(409, "Это событие уже доставлено")
    await webhooks.drain()
    return {"deliveries": await _deliveries(cal["id"])}


# ---------- публичный календарь ----------
@router.get("/studios")
async def studios():
    """Карусель на главной: календари с названием и открытыми часами. Без названия календарь не показываем:
    там были бы имя и фамилия человека."""
    cals = await db.pool().fetch(
        """SELECT * FROM calendars c WHERE business_name <> '' AND EXISTS (SELECT 1 FROM weekly_slots w WHERE w.calendar_id=c.id)
           ORDER BY (slug = $1) DESC, created_at DESC LIMIT 12""", config.DEMO_SLUG)
    ids = [c["id"] for c in cals]
    weekly: dict = {}
    for w in await db.pool().fetch("SELECT calendar_id, weekday, start_min FROM weekly_slots WHERE calendar_id = ANY($1)", ids):
        weekly.setdefault(w["calendar_id"], []).append((w["weekday"], w["start_min"]))
    taken = {(r["calendar_id"], r["starts_at"]): r["n"] for r in await db.pool().fetch(
        """SELECT calendar_id, starts_at, count(*)::int AS n FROM bookings
           WHERE calendar_id = ANY($1) AND status='active' AND starts_at > now() GROUP BY 1, 2""", ids)}

    pictures = await photos.versions(ids)

    def nearest(c: asyncpg.Record) -> dict | None:
        """Ближайший день со свободным местом. Если есть, берём день, где занятий хотя бы три: он нагляднее."""
        days = [(day, slots) for day, slots in schedule.expand(weekly[c["id"]], c["timezone"])
                if any(taken.get((c["id"], s.starts_at), 0) < c["capacity"] for s in slots)]
        if not days:
            return None
        day, slots = next((d for d in days if len(d[1]) > 2), days[0])
        return {"date": day.isoformat(), "slots": [
            {"startsAt": iso(s.starts_at), "time": s.time, "taken": taken.get((c["id"], s.starts_at), 0)} for s in slots]}

    return {"studios": [{"slug": c["slug"], "title": c["business_name"], "timezone": c["timezone"], "capacity": c["capacity"],
                         "photo": pictures.get(c["id"]), "day": nearest(c)} for c in cals]}


@router.get("/public/{slug}")
async def public_calendar(slug: str, token: Token):
    cal = await db.pool().fetchrow(f"{bookings.CALENDAR} WHERE c.slug=$1", slug)
    if not cal:
        raise AppError(404, "Такого календаря нет. Проверьте ссылку или попросите новую")
    user = await _session_user(token)
    taken = {r["starts_at"]: r for r in await db.pool().fetch(
        """SELECT starts_at, count(*) AS n, bool_or(client_id = $2) AS mine FROM bookings
           WHERE calendar_id=$1 AND status='active' AND starts_at > now() GROUP BY 1""", cal["id"], user["id"] if user else None)}
    roster = await instructors.load(cal["id"])

    def view(s: schedule.Slot) -> dict:
        t, who = taken.get(s.starts_at), roster.name(s.date, s.start_min)
        return {"startsAt": iso(s.starts_at), "time": s.time, "taken": t["n"] if t else 0, "mine": bool(t and t["mine"]),
                **({"instructor": who} if who else {})}

    return {"slug": cal["slug"], "title": bookings.title(cal), "photo": (await photos.versions([cal["id"]])).get(cal["id"]), "timezone": cal["timezone"], "format": cal["format"], "capacity": cal["capacity"],
            "days": [{"date": day.isoformat(), "slots": [view(s) for s in slots]} for day, slots in schedule.expand(roster.weekly, cal["timezone"])]}


@router.post("/public/{slug}/bookings")
async def create_booking(slug: str, body: m.NewBooking, user: User):
    rate_limit(f"book:{user['id']}", 30, 60)
    if clean(body.first_name) or clean(body.last_name):
        user = await _upsert_user(user["phone"], body.first_name, body.last_name)
    if not user["first_name"] or not user["last_name"]:
        raise AppError(400, "Укажите имя и фамилию", "name")
    account = _account(body.messenger)
    r = await bookings.book(slug, user, body.starts_at, account.platform if account else "web")
    spawn(webhooks.drain())
    when = schedule.human(r.booking["starts_at"], r.calendar["timezone"])
    who = f"\nВедёт {r.instructor['name']}" if r.instructor else ""
    # В мессенджер не отправляем имя и телефон клиента: они видны в кабинете
    spawn(messenger.notify(r.calendar["owner_id"], f"Новая запись: {when}\nЗанято мест: {r.taken} из {r.calendar['capacity']}", "Посмотреть записи", "admin"))
    spawn(messenger.notify(user["id"], f"Вы записаны: {bookings.title(r.calendar)}\n{when}{who}", "Мои записи", "my"))
    return {"id": r.booking["id"], "taken": r.taken}


# ---------- кабинет клиента ----------
@router.get("/my/bookings")
async def my_bookings(user: User):
    rows = await db.pool().fetch(
        f"""SELECT b.*, c.slug, c.timezone, c.business_name, u.first_name AS owner_first, u.last_name AS owner_last, i.name AS instructor
            FROM bookings b JOIN calendars c ON c.id=b.calendar_id JOIN users u ON u.id=c.owner_id {instructors.JOIN}
            WHERE b.client_id=$1 ORDER BY b.starts_at DESC LIMIT 200""", user["id"])
    now = datetime.now(timezone.utc)

    def view(b: asyncpg.Record) -> dict:
        day, start = schedule.local(b["starts_at"], b["timezone"])
        past = b["starts_at"] <= now
        # У прошедших ведущего не показываем: недельное назначение могло с тех пор измениться
        who = b["instructor"] if b["status"] == "active" and not past else None
        return {"id": b["id"], "startsAt": iso(b["starts_at"]), "date": day.isoformat(), "time": schedule.hhmm(start), "timezone": b["timezone"],
                "title": bookings.title(b), "slug": b["slug"], "status": b["status"], "past": past, **({"instructor": who} if who else {})}

    return {"bookings": [view(b) for b in rows]}


@router.delete("/my/bookings/{booking_id}")
async def cancel_booking(booking_id: Id, user: User):
    r = await bookings.cancel(booking_id, user)
    spawn(webhooks.drain())
    when = schedule.human(r.booking["starts_at"], r.calendar["timezone"])
    spawn(messenger.notify(r.calendar["owner_id"], f"Клиент отменил запись: {when}\nЗанято мест: {r.taken} из {r.calendar['capacity']}", "Посмотреть записи", "admin"))
    return {"ok": True}
