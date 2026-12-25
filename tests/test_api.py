import io
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from PIL import Image
from websockets.sync.client import connect

from app import webhooks

ALL = [[d, m] for d in range(1, 8) for m in (600, 660)]


class Admin:
    def __init__(self, server, fmt="group", capacity=3):
        self.s = server
        self.token = server.login("Вера", "Лебедева")
        self.slug = self.ok("POST", "/calendar", {"businessName": "Студия", "timezone": "Europe/Moscow"})["slug"]
        self.settings = {"businessName": "Студия", "timezone": "Europe/Moscow", "format": fmt, "capacity": capacity, "slots": ALL}
        self.ok("PUT", "/calendar", self.settings)

    def call(self, method, url, body=None):
        return self.s.call(method, url, body, self.token)

    def ok(self, method, url, body=None):
        return self.s.ok(method, url, body, self.token)

    def slot(self, i=0, day=3, token=None):
        d = self.s.ok("GET", f"/public/{self.slug}", token=token)["days"][day]
        return {**d["slots"][i], "date": d["date"]}

    def book(self, token, at):
        return self.s.call("POST", f"/public/{self.slug}/bookings", {"startsAt": at}, token)

    def teacher(self, name):
        return self.ok("POST", "/calendar/instructors", {"name": name})["id"]

    def assign(self, **draft):
        return self.call("PUT", "/calendar/instructors/assign", draft)


def test_login_rejects_bad_codes(server):
    phone = "+79111111111"
    assert server.call("POST", "/auth/code", {"phone": "12"})[0] == 400
    server.ok("POST", "/auth/code", {"phone": phone})
    for _ in range(5):
        assert server.call("POST", "/auth/verify", {"phone": phone, "code": "1234"})[0] == 400
    assert server.call("POST", "/auth/verify", {"phone": phone, "code": "0000"})[1]["code"] == "expired"
    assert server.call("GET", "/my/bookings")[0] == 401
    assert server.call("GET", "/calendar", token="nope")[0] == 401


def test_group_30_parallel_requests_for_5_places(server):
    a = Admin(server, capacity=5)
    at = a.slot()["startsAt"]
    clients = [server.login() for _ in range(30)]
    barrier = threading.Barrier(30)

    def go(token):
        barrier.wait()
        return a.book(token, at)

    with ThreadPoolExecutor(30) as pool:
        results = list(pool.map(go, clients))
    assert Counter(status for status, _ in results) == {200: 5, 409: 25}
    assert all(data["code"] == "full" for status, data in results if status == 409)
    assert a.slot()["taken"] == 5


def test_individual_and_cancel_frees_place(server):
    a = Admin(server, "individual")
    at = a.slot()["startsAt"]
    x, y = server.login(), server.login()
    status, b = a.book(x, at)
    assert status == 200
    assert a.book(x, at)[1]["code"] == "already"
    assert a.book(y, at)[1]["code"] == "full"
    assert a.slot(token=x)["mine"] is True
    assert server.call("DELETE", f"/my/bookings/{b['id']}", token=y)[0] == 404, "чужую запись отменить нельзя"
    assert server.call("DELETE", f"/my/bookings/{b['id']}", token=x)[0] == 200
    assert server.call("DELETE", f"/my/bookings/{b['id']}", token=x)[0] == 409
    assert a.book(y, at)[0] == 200


def test_closed_times(server):
    a, t = Admin(server), server.login()
    at = datetime.fromisoformat(a.slot()["startsAt"])
    for shift in (timedelta(minutes=30), timedelta(days=-14), timedelta(days=60)):
        assert a.book(t, (at + shift).isoformat())[1]["code"] == "closed"
    assert a.book(t, "x")[0] == 400


def test_client_sees_all_admins_and_admin_sees_own(server):
    a, b, t = Admin(server), Admin(server, "individual"), server.login("Пётр", "Клиентов")
    a.book(t, a.slot()["startsAt"])
    b.book(t, b.slot(1)["startsAt"])
    assert {x["slug"] for x in server.ok("GET", "/my/bookings", token=t)["bookings"]} == {a.slug, b.slug}
    lessons = [x for d in a.ok("GET", "/calendar/lessons")["days"] for x in d["lessons"]]
    assert [p["lastName"] for x in lessons for p in x["people"]] == ["Клиентов"]
    assert len(lessons) > 50, "пустые занятия тоже видны"


@pytest.mark.parametrize("bad", [
    {"slots": [[1, 600], [1, 630]]}, {"slots": [[8, 600]]}, {"slots": [[1, 615]]}, {"capacity": 0}, {"timezone": "Mars/Base"}, {"format": "x"}])
def test_bad_schedule(server, bad):
    a = Admin(server)
    assert a.call("PUT", "/calendar", {**a.settings, **bad})[0] == 400


# ---------- ведущие ----------
def test_instructor_is_optional_weekly_and_replaced_on_date(server):
    a, t = Admin(server), server.login()
    s = a.slot()
    assert "instructor" not in s, "без ведущего поля нет совсем"
    a.book(t, s["startsAt"])
    mine = lambda: server.ok("GET", "/my/bookings", token=t)["bookings"][0]
    assert "instructor" not in mine()

    anna, igor = a.teacher("Анна"), a.teacher("Игорь")
    wd = date.fromisoformat(s["date"]).isoweekday()
    assert a.assign(weekly=[[wd, 600, anna]])[0] == 200
    assert (a.slot()["instructor"], a.slot(day=10)["instructor"], mine()["instructor"]) == ("Анна",) * 3

    assert a.assign(dates=[[s["date"], 600, igor]])[0] == 200
    assert (a.slot()["instructor"], a.slot(day=10)["instructor"], mine()["instructor"]) == ("Игорь", "Анна", "Игорь")
    assert a.assign(dates=[[s["date"], 600, None]])[0] == 200
    assert "instructor" not in a.slot() and a.slot(day=10)["instructor"] == "Анна"
    # Вернули обычного ведущего: замена исчезла, а не застыла
    assert a.assign(dates=[[s["date"], 600, anna]])[1]["overrides"] == []

    a.assign(dates=[[s["date"], 600, igor]])
    a.ok("DELETE", f"/calendar/instructors/{igor}")
    assert a.slot()["instructor"] == "Анна"
    a.ok("DELETE", f"/calendar/instructors/{anna}")
    assert "instructor" not in a.slot()


def test_assign_opens_hour_and_is_atomic(server):
    a = Admin(server)
    anna = a.teacher("Анна")
    assert a.call("POST", "/calendar/instructors", {"name": " анна "})[0] == 409
    assert a.call("POST", "/calendar/instructors", {"name": " "})[0] == 400
    assert a.assign(weekly=[[1, 600, anna], [1, 900, anna]])[0] == 409, "закрытый час"
    assert all(w[2] is None for w in a.ok("GET", "/calendar/instructors")["weekly"]), "не сохранилось ничего"
    assert a.assign(open=[[1, 630]])[0] == 400, "пересечение"
    status, r = a.assign(open=[[1, 900]], weekly=[[1, 900, anna]])
    assert status == 200 and [1, 900, anna] in r["weekly"]
    for day in ("2020-01-06", "2099-01-05"):
        assert a.assign(dates=[[day, 600, anna]])[0] == 400


def test_foreign_instructor_is_rejected(server):
    a, b = Admin(server), Admin(server)
    alien = b.teacher("Чужой")
    assert a.assign(weekly=[[1, 600, alien]])[0] == 409
    assert a.call("PATCH", f"/calendar/instructors/{alien}", {"name": "Х"})[0] == 404
    assert a.call("DELETE", f"/calendar/instructors/{alien}")[0] == 404


def test_schedule_change_keeps_instructors(server):
    a, t = Admin(server), server.login()
    anna, igor = a.teacher("Анна"), a.teacher("Игорь")
    s = a.slot()
    a.book(t, s["startsAt"])
    a.assign(weekly=[[d, m, anna] for d, m in ALL], dates=[[a.slot(day=10)["date"], 660, igor]])
    a.ok("PUT", "/calendar", {**a.settings, "businessName": "Другое"})
    assert a.slot()["instructor"] == "Анна"
    # Сдвиг на полчаса: ведущий и замена переезжают, у сделанной записи ведущий остаётся
    a.ok("PUT", "/calendar", {**a.settings, "slots": [[d, m + 30] for d, m in ALL]})
    assert (a.slot()["time"], a.slot()["instructor"], a.slot(1, day=10)["instructor"]) == ("10:30", "Анна", "Игорь")
    assert server.ok("GET", "/my/bookings", token=t)["bookings"][0]["instructor"] == "Анна"
    a.ok("PUT", "/calendar", {**a.settings, "slots": [[1, 1200]]})
    day = next(d for d in a.ok("GET", "/calendar/lessons")["days"] if d["date"] == s["date"])
    kept = next(x for x in day["lessons"] if x["people"])
    assert (kept["time"], kept["instructor"]) == ("10:00", "Анна")
    # Смена пояса: записи остаются в том же моменте времени и с тем же ведущим
    a.ok("PUT", "/calendar", {**a.settings, "timezone": "Asia/Omsk"})
    assert server.ok("GET", "/my/bookings", token=t)["bookings"][0]["instructor"] == "Анна"


def test_instructor_chosen_on_schedule_screen(server):
    a, other = Admin(server), Admin(server)
    anna, alien = a.teacher("Анна"), other.teacher("Чужой")
    cal = a.ok("PUT", "/calendar", {**a.settings, "assigned": [[1, 600, anna], [2, 600, anna]]})
    assert cal["assigned"] == [[1, 600, anna], [2, 600, anna]]
    # Не упомянутые часы сохраняют ведущего, null снимает
    assert a.ok("PUT", "/calendar", {**a.settings, "assigned": [[1, 600, None]]})["assigned"] == [[2, 600, anna]]
    # Чужой ведущий или закрытый час: не сохраняется ничего
    for bad in ([1, 600, alien], [1, 1200, anna]):
        assert a.call("PUT", "/calendar", {**a.settings, "businessName": "Нет", "assigned": [bad]})[0] == 409
    assert a.ok("GET", "/calendar")["businessName"] == "Студия"


# ---------- главная и живые обновления ----------
def test_studios_on_home_page(server):
    a, hidden, closed = Admin(server, capacity=1), Admin(server), Admin(server)
    hidden.ok("PUT", "/calendar", {**hidden.settings, "businessName": ""})
    closed.ok("PUT", "/calendar", {**closed.settings, "slots": []})
    find = lambda: {s["slug"]: s for s in server.ok("GET", "/studios")["studios"]}
    assert a.slug in find() and hidden.slug not in find() and closed.slug not in find()
    day = find()[a.slug]["day"]
    assert [x["taken"] for x in day["slots"]] == [0] * len(day["slots"])
    a.book(server.login(), day["slots"][0]["startsAt"])
    assert find()[a.slug]["day"]["slots"][0]["taken"] == 1
    # День без свободных мест уступает следующему
    for x in day["slots"][1:]:
        a.book(server.login(), x["startsAt"])
    assert find()[a.slug]["day"]["date"] > day["date"]


def test_studio_photo(server):
    a = Admin(server)
    put = lambda body: server.http.put("/api/calendar/photo", content=body, headers={"authorization": f"Bearer {a.token}"})
    src = Image.new("RGB", (2400, 1000), "red")
    exif = Image.Exif()
    exif[0x010E] = "секрет из метаданных"
    raw = io.BytesIO()
    src.save(raw, "JPEG", exif=exif)
    version = put(raw.getvalue()).json()["photo"]
    assert a.ok("GET", "/calendar")["photo"] == server.ok("GET", f"/public/{a.slug}")["photo"] == version
    r = server.http.get(f"/api/public/{a.slug}/photo")
    saved = Image.open(io.BytesIO(r.content))
    assert (r.headers["content-type"], saved.format, saved.size, dict(saved.getexif())) == ("image/webp", "WEBP", (1200, 500), {})
    # Не картинка, SVG со скриптом и слишком большой файл не принимаются, прежнее фото остаётся
    assert put(b"hello").status_code == put(b"<svg onload='alert(1)'/>").status_code == 400
    assert put(b"0" * 1_000_001).status_code == 413
    assert a.ok("GET", "/calendar")["photo"] == version
    a.ok("DELETE", "/calendar/photo")
    assert server.http.get(f"/api/public/{a.slug}/photo").status_code == 404
    assert server.http.put("/api/calendar/photo", content=raw.getvalue()).status_code == 401


def test_websocket_signals_only_own_calendar(server):
    a, b = Admin(server), Admin(server)
    base = server.base.replace("http", "ws")
    with connect(f"{base}/ws/{a.slug}", proxy=None) as mine, connect(f"{base}/ws/{b.slug}", proxy=None) as other:
        time.sleep(0.3)
        a.book(server.login(), a.slot()["startsAt"])
        assert mine.recv(timeout=3) == "changed"
        with pytest.raises(TimeoutError):
            other.recv(timeout=0.5)


# ---------- вебхуки ----------
class Crm:
    """Внешняя система бизнеса, которая умеет ломаться."""

    def __init__(self):
        crm, self.status, self.seen = self, 500, []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["content-length"]))
                crm.seen.append((dict(self.headers), body))
                self.send_response(crm.status)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.http = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.http.server_port}/hook"


def test_webhook_goes_to_both_receivers_and_retries(server):
    a, t, crm = Admin(server), server.login("Пётр", "Вебхуков"), Crm()
    s = a.slot()
    a.assign(weekly=[[date.fromisoformat(s["date"]).isoweekday(), 600, a.teacher("Анна")]])
    events = lambda: [r["payload"] for r in server.sql("SELECT payload FROM mock_crm_events WHERE slug=$1 ORDER BY received_at", a.slug)]

    # Адреса CRM нет: событие получает только внутренняя система
    _, b = a.book(t, s["startsAt"])
    server.run(webhooks.drain())
    assert [(e["event"], e["client"]["lastName"], e["instructor"]["name"]) for e in events()] == [("booking.created", "Вебхуков", "Анна")]

    # Адрес указан и сломан: внутренняя система не страдает
    a.ok("PUT", "/calendar/integration", {"url": crm.url})
    server.ok("DELETE", f"/my/bookings/{b['id']}", token=t)
    server.run(webhooks.drain())
    assert [e["event"] for e in events()] == ["booking.created", "booking.cancelled"]
    by = {d["destination"]: d for d in a.ok("GET", "/calendar/integration")["deliveries"][:2]}
    assert by["internal"]["status"] == "delivered"
    ext = by["external"]
    assert (ext["event"], ext["status"], ext["code"], ext["attempts"]) == ("booking.cancelled", "pending", 500, 1)

    crm.status = 200
    after = a.ok("POST", f"/calendar/integration/{ext['id']}/retry")["deliveries"]
    assert next(d for d in after if d["id"] == ext["id"])["status"] == "delivered"
    assert len(crm.seen) == 2 and crm.seen[0][1] == crm.seen[1][1], "повтор идёт с тем же телом и id"
    headers, body = crm.seen[-1]
    ts, v1 = headers["x-mesto-signature"][2:].split(",v1=")
    assert v1 == webhooks.sign(a.ok("GET", "/calendar/integration")["secret"], ts, body)
    assert a.call("POST", f"/calendar/integration/{ext['id']}/retry")[0] == 409


def test_mock_crm_rejects_forged_signature(server):
    a = Admin(server)
    r = server.http.post(f"/mock-crm/{a.slug}", content=b"{}", headers={"x-mesto-signature": f"t={int(time.time())},v1={'0' * 64}"})
    assert r.status_code == 401


# ---------- страницы ----------
def test_pages(server):
    a = Admin(server)
    get = server.http.get
    assert "Студия: онлайн-запись" in get(f"/c/{a.slug}").text
    assert get("/c/net-takogo").status_code == 404 and get("/nope").status_code == 404
    assert "{{" not in get("/index.html").text
    assert get("/admin/instructors").status_code == get("/app.js").status_code == get("/docs").status_code == 200
    assert get("/%2e%2e/app/config.py").status_code == 404
    assert "/api/public/{slug}/bookings" in get("/api/openapi.json").json()["paths"]
    assert get("/api/nope").json()["error"]
    assert server.http.post("/api/auth/code", json={"phone": "1" * 60_000}).status_code == 413
