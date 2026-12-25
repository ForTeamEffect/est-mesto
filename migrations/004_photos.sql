-- Фото студии. Отдельная таблица, чтобы картинка не читалась вместе с каждым календарём.
CREATE TABLE calendar_photos (
  calendar_id BIGINT PRIMARY KEY REFERENCES calendars(id) ON DELETE CASCADE,
  version     TEXT  NOT NULL,   -- часть адреса: новое фото сразу обходит кеш браузера
  data        BYTEA NOT NULL    -- WebP, пересжат сервером
);
