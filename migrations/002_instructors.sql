-- Ведущие. Поле у занятия необязательное: NULL значит «не указан», клиент строку не видит.
CREATE TABLE instructors (
  id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  calendar_id BIGINT NOT NULL REFERENCES calendars(id) ON DELETE CASCADE,
  name        TEXT NOT NULL,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX instructors_name ON instructors (calendar_id, lower(name));

-- Кто ведёт этот час каждую неделю
ALTER TABLE weekly_slots ADD COLUMN instructor_id BIGINT REFERENCES instructors(id) ON DELETE SET NULL;

-- Замена на конкретную дату (местное время календаря). instructor_id NULL: в этот день без ведущего.
-- Удалили ведущего: его замены исчезают, и снова действует недельное назначение.
CREATE TABLE slot_overrides (
  calendar_id   BIGINT   NOT NULL REFERENCES calendars(id) ON DELETE CASCADE,
  date          DATE     NOT NULL,
  start_min     SMALLINT NOT NULL CHECK (start_min BETWEEN 0 AND 1439),
  instructor_id BIGINT   REFERENCES instructors(id) ON DELETE CASCADE,
  PRIMARY KEY (calendar_id, date, start_min)
);

-- Одно событие уходит двум получателям независимо: внутренней системе и CRM бизнеса
ALTER TABLE webhook_deliveries ADD COLUMN destination TEXT NOT NULL DEFAULT 'internal'
  CHECK (destination IN ('internal', 'external'));
UPDATE webhook_deliveries w SET destination = 'external'
  FROM calendars c WHERE c.id = w.calendar_id AND c.webhook_url IS NOT NULL;
