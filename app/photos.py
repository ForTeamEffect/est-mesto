"""Фото студии: проверяем, уменьшаем и пересжимаем, исходный файл и его метаданные не храним."""
import asyncio
import io
import secrets
import warnings

from PIL import Image, ImageOps

from . import db
from .util import AppError

MAX_BYTES = 1_000_000
MAX_PIXELS = 25_000_000


def _convert(raw: bytes) -> bytes:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP"))
            if image.width * image.height > MAX_PIXELS:
                raise ValueError("слишком много точек")
            image = ImageOps.exif_transpose(image)
            image.thumbnail((1200, 1200))
            flat = Image.new("RGB", image.size, "white")  # прозрачные места делаем белыми
            image = image.convert("RGBA")
            flat.paste(image, mask=image.getchannel("A"))
            out = io.BytesIO()
            flat.save(out, "WEBP", quality=80)
            return out.getvalue()
    except Exception:
        raise AppError(400, "Не удалось прочитать фото. Подойдёт JPG, PNG или WebP", "photo") from None


async def save(calendar_id: int, raw: bytes) -> str:
    if len(raw) > MAX_BYTES:
        raise AppError(413, "Фото больше 1 МБ. Выберите другое", "photo")
    data, version = await asyncio.to_thread(_convert, raw), secrets.token_hex(6)
    await db.pool().execute(
        """INSERT INTO calendar_photos (calendar_id, version, data) VALUES ($1,$2,$3)
           ON CONFLICT (calendar_id) DO UPDATE SET version=EXCLUDED.version, data=EXCLUDED.data""", calendar_id, version, data)
    return version


async def versions(calendar_ids: list[int]) -> dict[int, str]:
    rows = await db.pool().fetch("SELECT calendar_id, version FROM calendar_photos WHERE calendar_id = ANY($1)", calendar_ids)
    return {r["calendar_id"]: r["version"] for r in rows}
