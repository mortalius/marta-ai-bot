-- Migration: Add events table and event_id FK to scheduled_triggers
-- Date: 2026-03-05

CREATE TABLE events (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    title       VARCHAR(255) NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    start_at    TIMESTAMPTZ NOT NULL,
    end_at      TIMESTAMPTZ,
    all_day     BOOLEAN NOT NULL DEFAULT false,
    location    VARCHAR(500),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_event_user_date ON events(user_id, start_at);

CREATE TRIGGER trg_events_updated_at BEFORE UPDATE ON events
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();

-- FK from triggers to events (child reminders)
ALTER TABLE scheduled_triggers
    ADD COLUMN event_id INTEGER REFERENCES events(id) ON DELETE SET NULL;
