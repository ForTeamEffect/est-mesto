"""Тексты бота, команды и кнопка меню Telegram. Запуск: python -m scripts.setup_bots"""
import asyncio

from app import config, messenger
from app.messenger import max_api, tg


async def main() -> None:
    if config.TG_TOKEN:
        me = await tg("getMe")
        await tg("deleteWebhook")
        await tg("setChatMenuButton", {"menu_button": {"type": "web_app", "text": "Открыть", "web_app": {"url": config.PUBLIC_URL + "/"}}})
        await tg("setMyCommands", {"commands": [{"command": "start", "description": "Записи и календарь"}]})
        await tg("setMyDescription", {"description": "Запись на занятия и приёмы. Клиенты выбирают время по ссылке, владельцы открывают часы и видят, кто придёт."})
        await tg("setMyShortDescription", {"short_description": "Онлайн-запись по одной ссылке"})
        print(f"Telegram @{me['username']}: кнопка меню и тексты настроены, main mini app: {me.get('has_main_web_app')}")
    if config.MAX_TOKEN:
        print(f"MAX {(await max_api('GET', '/me')).get('username')}: токен работает")
    await messenger.close()


asyncio.run(main())
