"""Недельный шаблон → конкретные занятия в часовом поясе календаря."""
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, available_timezones

from . import config

LESSON = timedelta(minutes=60)
_MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
_DAYS = "пн вт ср чт пт сб вс".split()
_ZONES = {z for z in available_timezones() if "/" in z} | {"UTC"}


@dataclass(frozen=True)
class Slot:
    date: date
    start_min: int  # минуты от полуночи по местному времени
    starts_at: datetime  # UTC

    @property
    def time(self) -> str:
        return hhmm(self.start_min)


def hhmm(minutes: int) -> str:
    return f"{minutes // 60:02}:{minutes % 60:02}"


def valid_zone(name: str | None) -> bool:
    return name in _ZONES


def to_utc(day: date, start_min: int, tz: str) -> datetime | None:
    """None, если такого местного времени нет: в эту ночь переводят часы."""
    naive = datetime.combine(day, time(start_min // 60, start_min % 60))
    zone = ZoneInfo(tz)
    at = naive.replace(tzinfo=zone).astimezone(timezone.utc)
    return at if at.astimezone(zone).replace(tzinfo=None) == naive else None


def local(at: datetime, tz: str) -> tuple[date, int]:
    t = at.astimezone(ZoneInfo(tz))
    return t.date(), t.hour * 60 + t.minute


def expand(weekly: Iterable[tuple[int, int]], tz: str, *, now: datetime | None = None,
           days: int | None = None) -> list[tuple[date, list[Slot]]]:
    """Все будущие занятия по дням. weekly: пары (день недели 1–7, минуты от полуночи)."""
    now = now or datetime.now(timezone.utc)
    weekly = sorted(weekly)
    today = now.astimezone(ZoneInfo(tz)).date()
    out = []
    for i in range(days or config.HORIZON_DAYS):
        day = today + timedelta(days=i)
        slots = [Slot(day, m, at) for wd, m in weekly
                 if wd == day.isoweekday() and (at := to_utc(day, m, tz)) and at > now]
        out.append((day, slots))
    return out


def is_open(weekly: Iterable[tuple[int, int]], tz: str, at: datetime) -> bool:
    return any(s.starts_at == at for _, slots in expand(weekly, tz) for s in slots)


def human(at: datetime, tz: str) -> str:
    t = at.astimezone(ZoneInfo(tz))
    return f"{_DAYS[t.weekday()]}, {t.day} {_MONTHS[t.month - 1]}, {t:%H:%M}"
