-- Живые обновления: любое изменение календаря посылает его slug в канал calendar.
-- Сервис вебсокетов слушает канал и сообщает открытым страницам, что пора обновиться.
CREATE FUNCTION notify_calendar() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  r jsonb := to_jsonb(COALESCE(NEW, OLD));
  s text;
BEGIN
  IF TG_TABLE_NAME = 'calendars' THEN
    s := r->>'slug';
  ELSE
    SELECT slug INTO s FROM calendars WHERE id = (r->>'calendar_id')::bigint;
  END IF;
  IF s IS NOT NULL THEN
    PERFORM pg_notify('calendar', s);   -- одинаковые сообщения одной транзакции Postgres склеивает
  END IF;
  RETURN NULL;
END $$;

CREATE TRIGGER live AFTER INSERT OR UPDATE OR DELETE ON bookings       FOR EACH ROW EXECUTE FUNCTION notify_calendar();
CREATE TRIGGER live AFTER INSERT OR UPDATE OR DELETE ON weekly_slots   FOR EACH ROW EXECUTE FUNCTION notify_calendar();
CREATE TRIGGER live AFTER INSERT OR UPDATE OR DELETE ON slot_overrides FOR EACH ROW EXECUTE FUNCTION notify_calendar();
CREATE TRIGGER live AFTER INSERT OR UPDATE OR DELETE ON instructors    FOR EACH ROW EXECUTE FUNCTION notify_calendar();
CREATE TRIGGER live AFTER UPDATE ON calendars FOR EACH ROW EXECUTE FUNCTION notify_calendar();
