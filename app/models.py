"""Тела запросов. FastAPI проверяет их до входа в обработчик и строит по ним документацию."""
from datetime import date
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

Weekday = Annotated[int, Field(ge=1, le=7)]
StartMin = Annotated[int, Field(ge=0, le=1380, multiple_of=30)]
InstructorId = Annotated[int, Field(ge=1, le=2**53)] | None


class Body(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class Messenger(Body):
    platform: Literal["telegram", "max"]
    init_data: str = ""


class CodeRequest(Body):
    phone: str


class Verify(Body):
    phone: str
    code: str
    first_name: str = ""
    last_name: str = ""
    messenger: Messenger | None = None


class MessengerLogin(Messenger):
    contact: str | None = None
    first_name: str = ""
    last_name: str = ""


class Logout(Body):
    messenger: Messenger | None = None


class NewCalendar(Body):
    business_name: str = ""
    timezone: str = "Europe/Moscow"


class CalendarSettings(Body):
    business_name: str = ""
    timezone: str
    format: Literal["individual", "group"]
    capacity: int = 1
    slots: list[tuple[Weekday, StartMin]] = Field(max_length=168)
    # Ведущие, выбранные на этом же экране. Остальные часы сохраняют своих
    assigned: list[tuple[Weekday, StartMin, InstructorId]] = Field(default=[], max_length=168)


class InstructorName(Body):
    name: str


class Assignments(Body):
    """Черновик экрана «Ведущие». null вместо ведущего значит «без ведущего»."""
    open: list[tuple[Weekday, StartMin]] = Field(default=[], max_length=168)
    weekly: list[tuple[Weekday, StartMin, InstructorId]] = Field(default=[], max_length=168)
    dates: list[tuple[date, Annotated[int, Field(ge=0, le=1439)], InstructorId]] = Field(default=[], max_length=1000)


class Integration(Body):
    url: str = ""


class NewBooking(Body):
    starts_at: AwareDatetime
    first_name: str = ""
    last_name: str = ""
    messenger: Messenger | None = None
