"""Запуск: python -m app"""
import uvicorn

from . import config

# Один процесс: бот и очередь вебхуков живут внутри него, лимиты частоты хранятся в памяти
uvicorn.run("app.main:app", host=config.HOST, port=config.PORT, log_level="warning", proxy_headers=True)
