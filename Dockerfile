# Один образ для двух сервисов: main (API, боты, вебхуки) и websockets
FROM python:3.13-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY migrations migrations
COPY scripts scripts
COPY public public
USER nobody
CMD ["python", "-m", "app"]
