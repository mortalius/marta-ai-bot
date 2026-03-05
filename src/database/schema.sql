-- Marta AI Bot — PostgreSQL Schema
-- Run with: psql -U marta -d marta -f src/database/schema.sql

-- Extensions
CREATE EXTENSION IF NOT EXISTS citext;

-- ═══════════════════════════════════════════════════════════
-- users
-- ═══════════════════════════════════════════════════════════
CREATE TABLE users (
    user_id         INTEGER PRIMARY KEY,
    username        VARCHAR(32),
    first_name      VARCHAR(255),
    last_name       VARCHAR(255),
    total_messages  INTEGER NOT NULL DEFAULT 0,
    last_message_timestamp  TIMESTAMPTZ,
    is_approved     BOOLEAN NOT NULL DEFAULT false,
    is_blocked      BOOLEAN NOT NULL DEFAULT false,
    timezone        VARCHAR(50),
    persona         VARCHAR(50) NOT NULL DEFAULT 'marta',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_user_username ON users(username) WHERE username IS NOT NULL;
CREATE INDEX idx_user_last_message ON users(last_message_timestamp DESC NULLS LAST);

-- ═══════════════════════════════════════════════════════════
-- conversations (ephemeral buffer)
-- ═══════════════════════════════════════════════════════════
CREATE TABLE conversations (
    id              SERIAL PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    message_role    VARCHAR(20) NOT NULL
                    CHECK (message_role IN ('user', 'assistant')),
    message_content TEXT NOT NULL,
    timestamp       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_conversation_user_ts_desc
    ON conversations(user_id, timestamp DESC);

-- ═══════════════════════════════════════════════════════════
-- user_memory (semantic facts)
-- ═══════════════════════════════════════════════════════════
CREATE TABLE user_memory (
    user_id     INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    memory_text TEXT NOT NULL DEFAULT '',
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ═══════════════════════════════════════════════════════════
-- events
-- ═══════════════════════════════════════════════════════════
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

-- ═══════════════════════════════════════════════════════════
-- scheduled_triggers
-- ═══════════════════════════════════════════════════════════
CREATE TABLE scheduled_triggers (
    id              SERIAL PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    name            VARCHAR(255) NOT NULL,
    action_type     VARCHAR(50) NOT NULL
                    CHECK (action_type IN ('send_message', 'agent_process')),
    action_payload  TEXT NOT NULL,
    cron_expression VARCHAR(255),
    next_fire_at    TIMESTAMPTZ NOT NULL,
    fire_status     VARCHAR(20) NOT NULL DEFAULT 'pending'
                    CHECK (fire_status IN ('pending', 'firing', 'done')),
    is_active       BOOLEAN NOT NULL DEFAULT true,
    last_fired_at   TIMESTAMPTZ,
    last_fire_attempt_at TIMESTAMPTZ,
    fire_count      INTEGER NOT NULL DEFAULT 0,
    last_error      TEXT,
    max_fires       INTEGER,
    event_id        INTEGER REFERENCES events(id) ON DELETE SET NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_trigger_due
    ON scheduled_triggers(next_fire_at)
    WHERE is_active = true AND fire_status = 'pending';
CREATE INDEX idx_trigger_user_active
    ON scheduled_triggers(user_id)
    WHERE is_active = true;

-- ═══════════════════════════════════════════════════════════
-- user_notes
-- ═══════════════════════════════════════════════════════════
CREATE TABLE user_notes (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    title       CITEXT NOT NULL,
    content     TEXT NOT NULL DEFAULT '',
    labels      JSONB NOT NULL DEFAULT '[]',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX idx_note_user_title ON user_notes(user_id, title);

-- ═══════════════════════════════════════════════════════════
-- agent_message_history
-- ═══════════════════════════════════════════════════════════
CREATE TABLE agent_message_history (
    user_id         INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    messages_json   JSONB NOT NULL DEFAULT '[]'::jsonb,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ═══════════════════════════════════════════════════════════
-- user_narrative
-- ═══════════════════════════════════════════════════════════
CREATE TABLE user_narrative (
    user_id                 INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    narrative_text          TEXT NOT NULL DEFAULT '',
    message_count_at_update INTEGER NOT NULL DEFAULT 0,
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ═══════════════════════════════════════════════════════════
-- user_episodes
-- ═══════════════════════════════════════════════════════════
CREATE TABLE user_episodes (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    event_date  TIMESTAMPTZ NOT NULL,
    content     TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_episode_user_date ON user_episodes(user_id, event_date);

-- ═══════════════════════════════════════════════════════════
-- updated_at auto-update trigger (PostgreSQL replacement for SQLAlchemy onupdate)
-- ═══════════════════════════════════════════════════════════
CREATE OR REPLACE FUNCTION update_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_users_updated_at BEFORE UPDATE ON users
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();
CREATE TRIGGER trg_user_memory_updated_at BEFORE UPDATE ON user_memory
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();
CREATE TRIGGER trg_events_updated_at BEFORE UPDATE ON events
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();
CREATE TRIGGER trg_triggers_updated_at BEFORE UPDATE ON scheduled_triggers
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();
CREATE TRIGGER trg_notes_updated_at BEFORE UPDATE ON user_notes
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();
CREATE TRIGGER trg_msg_history_updated_at BEFORE UPDATE ON agent_message_history
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();
CREATE TRIGGER trg_narrative_updated_at BEFORE UPDATE ON user_narrative
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();
