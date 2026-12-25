-- Один человек = один номер телефона. Он может и вести свой календарь, и записываться к другим.
CREATE TABLE users (
  id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  phone       TEXT NOT NULL UNIQUE,
  first_name  TEXT NOT NULL DEFAULT '',
  last_name   TEXT NOT NULL DEFAULT '',
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE auth_codes (
  phone       TEXT PRIMARY KEY,
  code_hash   TEXT NOT NULL,
  attempts    INT  NOT NULL DEFAULT 0,
  expires_at  TIMESTAMPTZ NOT NULL
);

CREATE TABLE sessions (
  token_hash  TEXT PRIMARY KEY,
  user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at  TIMESTAMPTZ NOT NULL
);

-- Привязка аккаунта мессенджера: вход без кода в мини-приложении и уведомления от бота
CREATE TABLE messenger_links (
  platform    TEXT NOT NULL CHECK (platform IN ('telegram', 'max')),
  external_id TEXT NOT NULL,
  user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (platform, external_id)
);
CREATE INDEX ON messenger_links (user_id);

CREATE TABLE calendars (
  id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  owner_id       BIGINT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
  slug           TEXT NOT NULL UNIQUE,
  business_name  TEXT NOT NULL DEFAULT '',
  timezone       TEXT NOT NULL DEFAULT 'Europe/Moscow',
  format         TEXT NOT NULL DEFAULT 'individual' CHECK (format IN ('individual', 'group')),
  capacity       INT  NOT NULL DEFAULT 1 CHECK (capacity BETWEEN 1 AND 100),
  webhook_url    TEXT,               -- NULL: встроенная имитация внешней системы
  webhook_secret TEXT NOT NULL,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (format = 'group' OR capacity = 1)
);

-- Недельный шаблон: каждая строка — час, открытый для записи
CREATE TABLE weekly_slots (
  calendar_id BIGINT   NOT NULL REFERENCES calendars(id) ON DELETE CASCADE,
  weekday     SMALLINT NOT NULL CHECK (weekday BETWEEN 1 AND 7),       -- 1 = понедельник
  start_min   SMALLINT NOT NULL CHECK (start_min BETWEEN 0 AND 1380),  -- минуты от полуночи
  PRIMARY KEY (calendar_id, weekday, start_min)
);

CREATE TABLE bookings (
  id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  calendar_id  BIGINT NOT NULL REFERENCES calendars(id) ON DELETE CASCADE,
  client_id    BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  starts_at    TIMESTAMPTZ NOT NULL,
  seat         INT  NOT NULL CHECK (seat >= 1),
  status       TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'cancelled')),
  first_name   TEXT NOT NULL,        -- снимок на момент записи
  last_name    TEXT NOT NULL,
  phone        TEXT NOT NULL,
  source       TEXT NOT NULL DEFAULT 'web',
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
  cancelled_at TIMESTAMPTZ
);
-- Вторая линия защиты от перебора: одно место нельзя занять дважды даже в обход блокировки
CREATE UNIQUE INDEX bookings_seat   ON bookings (calendar_id, starts_at, seat)      WHERE status = 'active';
CREATE UNIQUE INDEX bookings_client ON bookings (calendar_id, starts_at, client_id) WHERE status = 'active';
CREATE INDEX bookings_by_client ON bookings (client_id, starts_at);

-- Очередь вебхуков: строка пишется в одной транзакции с записью, отправляется отдельно
CREATE TABLE webhook_deliveries (
  id              UUID PRIMARY KEY,
  calendar_id     BIGINT NOT NULL REFERENCES calendars(id) ON DELETE CASCADE,
  event           TEXT NOT NULL,
  payload         JSONB NOT NULL,
  status          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'delivered', 'failed')),
  attempts        INT  NOT NULL DEFAULT 0,
  response_code   INT,
  last_error      TEXT,
  next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  delivered_at    TIMESTAMPTZ
);
CREATE INDEX webhook_due ON webhook_deliveries (next_attempt_at) WHERE status = 'pending';
CREATE INDEX ON webhook_deliveries (calendar_id, created_at DESC);

-- Имитация внешней системы: что она приняла
CREATE TABLE mock_crm_events (
  delivery_id UUID PRIMARY KEY,
  slug        TEXT NOT NULL,
  event       TEXT NOT NULL,
  payload     JSONB NOT NULL,
  received_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
