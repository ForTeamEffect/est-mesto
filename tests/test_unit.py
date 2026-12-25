import asyncio
import hashlib
import hmac
import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

import pytest

from app import config, initdata
from app.schedule import expand
from app.util import AppError, make_slug, normalize_phone
from app.webhooks import _post_external, check_url, is_public


@pytest.mark.parametrize("raw", ["+7 (900) 123-45-67", "89001234567", "9001234567"])
def test_phone(raw):
    assert normalize_phone(raw) == "+79001234567"


@pytest.mark.parametrize("raw", ["", "123", "+7900123456", None])
def test_bad_phone(raw):
    assert normalize_phone(raw) is None


def test_slug_is_latin_and_unique():
    assert re.fullmatch(r"studiya-bossa-[a-z0-9]{6}", make_slug("Студия «Босса»"))
    assert make_slug("A") != make_slug("A")


def test_week_expands_in_calendar_timezone_and_hides_past():
    now = datetime(2026, 12, 25, 9, 30, tzinfo=timezone.utc)  # пятница, 12:30 в Москве
    weekly = [(5, 720), (5, 780)]
    days = expand(weekly, "Europe/Moscow", now=now, days=8)
    assert [(s.time, s.starts_at.hour) for s in days[0][1]] == [("13:00", 10)]
    assert len(days[7][1]) == 2
    assert expand(weekly, "Asia/Vladivostok", now=now, days=8)[0][1] == []


def test_dst_keeps_local_time_and_skips_missing_hour():
    now = datetime(2027, 3, 26, tzinfo=timezone.utc)  # 28 марта в Берлине 02:00 → 03:00
    days = expand([(d, m) for d in range(1, 8) for m in (120, 600)], "Europe/Berlin", now=now, days=5)
    assert all(slots[-1].time == "10:00" for _, slots in days)
    assert days[0][1][-1].starts_at.hour != days[4][1][-1].starts_at.hour
    assert [s.time for s in days[2][1]] == ["10:00"]


def test_init_data_signature():
    def make(token, at):
        p = {"auth_date": str(at), "user": json.dumps({"id": 7, "first_name": "Аня"}, ensure_ascii=False)}
        key = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        digest = hmac.new(key, "\n".join(f"{k}={p[k]}" for k in sorted(p)).encode(), hashlib.sha256).hexdigest()
        return urlencode({**p, "hash": digest})

    now = int(time.time())
    assert initdata.verify(make("T", now), "T")["user"]["id"] == 7
    assert initdata.verify(make("T", now), "X") is None
    assert initdata.verify(make("T", now).replace("+7%2C", "+8%2C"), "T") is None
    assert initdata.verify(make("T", now - 900_000), "T") is None
    assert initdata.verify("", "T") is None


@pytest.mark.parametrize("url", [
    "http://example.com", "https://127.0.0.1/x", "https://10.1.2.3", "https://[::1]/", "https://169.254.169.254/", "ftp://a",
    "мусор", "https://0x7f000001/", "https://2130706433/", "https://127.1/", "https://[::ffff:10.0.0.1]/", "https://u:p@example.com/", "https://a:x/"])
def test_webhook_url_rejected(url, monkeypatch):
    monkeypatch.setattr(config, "ALLOW_PRIVATE_WEBHOOKS", False)
    with pytest.raises(AppError):
        check_url(url)


def test_webhook_url_allowed(monkeypatch):
    monkeypatch.setattr(config, "ALLOW_PRIVATE_WEBHOOKS", False)
    assert check_url("https://crm.example.ru/hook") == "https://crm.example.ru/hook"
    assert is_public("8.8.8.8") and not is_public("::ffff:127.0.0.1") and not is_public("64:ff9b::7f00:1")


def test_webhook_name_resolving_inside_is_blocked(monkeypatch):
    """Имя выглядит обычным, но ведёт внутрь: отказ до соединения."""
    monkeypatch.setattr(config, "ALLOW_PRIVATE_WEBHOOKS", False)
    with pytest.raises(AppError, match="внутреннюю сеть"):
        asyncio.run(_post_external("https://localhost/hook", b"{}", {}))
