"""Сквозной автотест в браузере с записью видео: владелец и три клиента на одном экране.

Нужны запущенный сервис, тестовая база и ffmpeg:
    pip install playwright && playwright install chromium
    python -m tests.e2e_video            # → docs/autotest.mp4
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
BASE = os.getenv("E2E_URL", "http://localhost:3200")
PORT = urlsplit(BASE).port or 80
OUT = ROOT / "docs" / "autotest.mp4"
W, H = 1808, 900
RUN = str(int(time.time()))[-6:]  # номера не повторяются от запуска к запуску
# У каждого окна своё имя хоста, поэтому вход у каждого свой
FRAMES = {"owner": "localhost", "c1": "a.localhost", "c2": "b.localhost", "c3": "c.localhost"}

PAGE = f"""<!doctype html><meta charset=utf-8><style>
*{{box-sizing:border-box;margin:0}} body{{width:{W}px;height:{H}px;background:#cddfdf;font:16px system-ui;color:#0e3b40;overflow:hidden;position:relative}}
#cap{{height:74px;background:#0e3b40;color:#fff;padding:0 24px;display:flex;align-items:center;justify-content:space-between;font-size:23px;font-weight:600}}
#ok{{color:#ffcb2e;font-size:18px}} .w{{position:absolute;top:112px;height:772px;background:#fff;overflow:hidden;border-radius:8px}}
.l{{position:absolute;top:84px;font-weight:600}} iframe{{border:0;width:100%;height:100%}}
#term{{display:none;position:absolute;inset:74px 0 0;background:#0e3b40;color:#e4eeee;padding:20px 28px;font:17px/1.5 ui-monospace,Menlo,monospace;white-space:pre-wrap;overflow:hidden}}
</style><div id=cap><span id=t></span><span id=ok></span></div>
<div class=l style="left:16px">Владелец</div><div class=w style="left:16px;width:640px"><iframe name=owner></iframe></div>
""" + "".join(f"""<div class=l style="left:{672 + i * 376}px">Клиент {i + 1}</div><div class=w style="left:{672 + i * 376}px;width:360px">
<iframe name=c{i + 1}></iframe></div>""" for i in range(3)) + "<div id=term></div>"


class Film:
    def __init__(self, page):
        self.page, self.passed = page, 0
        page.set_content(PAGE)

    def say(self, text, pause=1.3):
        self.page.evaluate("t => { document.getElementById('t').textContent = t }", text)
        self.page.wait_for_timeout(pause * 1000)

    def ok(self, pause=1.2):
        """Вызывается только после прошедшей проверки."""
        self.passed += 1
        self.page.evaluate("n => { document.getElementById('ok').textContent = `✓ проверок пройдено: ${n}` }", self.passed)
        self.page.wait_for_timeout(pause * 1000)

    def open(self, name, path):
        self.page.evaluate("([n, u]) => { document.getElementsByName(n)[0].src = u }", [name, f"http://{FRAMES[name]}:{PORT}{path}"])
        return self.page.frame_locator(f"iframe[name={name}]")

    def term(self, text):
        self.page.evaluate("t => { const e = document.getElementById('term'); e.style.display = 'block'; e.textContent = t; e.scrollTop = 1e6 }", text)


def sign_in(frame, first, last, phone):
    frame.get_by_label("Имя", exact=True).press_sequentially(first, delay=40)
    frame.get_by_label("Фамилия", exact=True).press_sequentially(last, delay=40)
    frame.get_by_label("Телефон").press_sequentially(phone, delay=25)


def enter_code(frame):
    frame.get_by_role("button", name="Получить код").click()
    frame.locator(".code input").press_sequentially("0000", delay=140)


def scenario(film: Film):
    page = film.page
    film.say("1. Владелец регистрируется, код 0000", 0.3)
    owner = film.open("owner", "/start")
    sign_in(owner, "Вера", "Лебедева", f"9010{RUN}")
    owner.get_by_label("Название бизнеса, если есть").press_sequentially("Студия танца", delay=40)
    enter_code(owner)
    expect(owner.get_by_text("Когда вы принимаете")).to_be_visible()
    film.ok()

    film.say("2. Группа на 2 места, рабочие часы")
    owner.get_by_role("button", name="Группа").click()
    owner.locator("#cap").fill("2")
    owner.get_by_role("button", name="Выходные").click()
    owner.get_by_role("button", name="Будни 10–19").click()
    film.say("3. Удержание дня открывает выбор ведущего")
    for i, day in enumerate(("понедельник", "вторник", "среда", "четверг", "пятница")):
        head = owner.get_by_role("button", name=f"Переключить весь день: {day}")
        head.scroll_into_view_if_needed()
        box = head.bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        page.wait_for_timeout(600)
        page.mouse.up()
        dialog = owner.locator("dialog")
        expect(dialog).to_be_visible()
        if i == 0:
            dialog.get_by_label("Новый ведущий").press_sequentially("Анна Ким", delay=50)
            page.wait_for_timeout(500)
            dialog.get_by_role("button", name="Добавить и назначить").click()
        else:
            dialog.get_by_role("button", name="Анна Ким").click()
        expect(dialog).to_have_count(0)
    film.ok()
    owner.get_by_role("button", name="Сохранить и получить ссылку").click()
    link = owner.locator(".share dd a").first
    expect(link).to_be_visible()
    path = urlsplit(link.get_attribute("href")).path

    film.say("4. Клиенты открывают ссылку и видят места и ведущего", 0.3)
    clients = [film.open(f"c{i}", path) for i in (1, 2, 3)]
    slots = [c.locator(".slot").first for c in clients]
    for s in slots:
        expect(s).to_contain_text("2 места")
        expect(s).to_contain_text("Ведёт Анна Ким")
    film.ok()

    for i, (name, left) in enumerate((("Ольга", "1 место"), ("Павел", "мест нет"))):
        film.say(f"{5 + i}. Записывается клиент {i + 1}, у остальных места меняются сами", 0.5)
        slots[i].locator("button").first.click()
        sign_in(clients[i], name, "Тестова" if i == 0 else "Тестов", f"902{i}{RUN}")
        enter_code(clients[i])
        expect(clients[i].get_by_text("Готово, вы записаны")).to_be_visible()
        expect(slots[2]).to_contain_text(left)
        expect(owner.locator(".people li")).to_have_count(i + 1)
        film.ok()

    film.say("7. Третий клиент записаться не может")
    expect(slots[2].locator("button").first).to_be_disabled()
    film.ok()

    film.say("8. Клиент 1 отменяет запись, место освобождается", 0.5)
    mine = clients[0]
    mine.locator(".done").get_by_role("link", name="Мои записи").click()
    mine.get_by_role("button", name="Отменить", exact=True).click()
    page.wait_for_timeout(500)
    mine.get_by_role("button", name="Да, отменить").click()
    expect(slots[2]).to_contain_text("1 место")
    expect(owner.locator(".people li")).to_have_count(1)
    film.ok()

    film.say("9. Каждая запись и отмена ушла вебхуком", 0.3)
    owner.get_by_role("link", name="Интеграция").click()
    expect(owner.get_by_text("доставлено")).to_have_count(3)
    owner.locator("details.hook", has_text="Отмена записи").locator("summary").click()
    owner.locator("details.hook", has_text="Отмена записи").locator("pre").scroll_into_view_if_needed()
    film.ok(2)


def race(film: Film):
    film.say("10. 30 одновременных запросов на 5 мест", 0.3)
    film.term("Входят 30 клиентов…")
    with httpx.Client(base_url=BASE, trust_env=False, timeout=30, limits=httpx.Limits(max_connections=40)) as http:
        def login(n):
            phone = f"+7903{n:02}{RUN[1:]}"
            http.post("/api/auth/code", json={"phone": phone}).raise_for_status()
            r = http.post("/api/auth/verify", json={"phone": phone, "code": "0000", "firstName": "Гость", "lastName": str(n)})
            return {"authorization": f"Bearer {r.raise_for_status().json()['token']}"}

        owner = login(0)
        slug = http.post("/api/calendar", json={}, headers=owner).json()["slug"]
        http.put("/api/calendar", headers=owner, json={"timezone": "Europe/Moscow", "format": "group", "capacity": 5,
                                                       "slots": [[d, 600] for d in range(1, 8)]}).raise_for_status()
        at = next(s for d in http.get(f"/api/public/{slug}").json()["days"] for s in d["slots"])["startsAt"]
        tokens = [login(n) for n in range(1, 31)]
        with ThreadPoolExecutor(30) as pool:
            codes = Counter(pool.map(lambda t: http.post(f"/api/public/{slug}/bookings", json={"startsAt": at}, headers=t).status_code, tokens))
    film.term(f"30 одновременных запросов на 5 мест\n\nзаписаны (200):          {codes[200]}\nотказ, мест нет (409):   {codes[409]}")
    assert codes == {200: 5, 409: 25}, codes
    film.ok(2.5)


def unit(film: Film):
    film.say("11. Автотесты API и логики: python -m pytest -v", 0.3)
    run = subprocess.Popen([sys.executable, "-m", "pytest", "-v", "--color=no", "-p", "no:cacheprovider"], cwd=ROOT, stdout=subprocess.PIPE, text=True)
    lines = []
    for line in run.stdout:
        if "::" in line or " passed" in line or " failed" in line:
            # pytest печатает кириллицу в названиях как \\uXXXX
            lines.append(re.sub(r"\\u([0-9a-f]{4})", lambda x: chr(int(x[1], 16)), line.rstrip()))
            film.term("\n".join(lines[-29:]))
            film.page.wait_for_timeout(60)
    assert run.wait() == 0, "pytest не прошёл"
    film.ok(3)


def main():
    assert shutil.which("ffmpeg"), "Нужен ffmpeg"
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
        browser = p.chromium.launch(channel=os.getenv("E2E_CHANNEL") or None)
        context = browser.new_context(viewport={"width": W, "height": H}, locale="ru-RU", timezone_id="Europe/Moscow",
                                      record_video_dir=tmp, record_video_size={"width": W, "height": H})
        context.set_default_timeout(10_000)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        film = Film(page)
        scenario(film)
        race(film)
        unit(film)
        assert not errors, errors
        context.close()
        browser.close()
        OUT.parent.mkdir(exist_ok=True)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", page.video.path(), "-c:v", "libx264", "-crf", "26", "-preset", "slow",
                        "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", str(OUT)], check=True)
    print(f"Проверок пройдено: {film.passed}. Видео: {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
