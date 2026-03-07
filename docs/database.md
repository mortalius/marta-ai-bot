# Database

**Files:** `src/database/engine.py`, `src/database/models.py`, `src/database/repository.py`

## Overview

PostgreSQL database with async SQLAlchemy (asyncpg driver). 9 tables, 9 async repository classes using session-per-operation pattern. Schema DDL in `src/database/schema.sql`.

Two engine factories in `src/database/engine.py`:
- `create_async_db(url)` — async engine (asyncpg) for main bot
- `create_sync_db(url)` — sync engine (psycopg2) for Flask admin dashboard

## Tables

### `users` — Telegram users with auth state

| Column | Type | Notes |
|---|---|---|
| `user_id` | BIGINT PK | Telegram user ID (BIGINT — TG IDs exceed int32) |
| `username` | VARCHAR(32) | @username (Telegram limit) |
| `first_name` | VARCHAR(255) | |
| `last_name` | VARCHAR(255) | |
| `total_messages` | INTEGER NOT NULL DEFAULT 0 | Atomic increment per message |
| `last_message_timestamp` | TIMESTAMPTZ | |
| `is_approved` | BOOLEAN NOT NULL DEFAULT false | See [authorization.md](authorization.md) |
| `is_blocked` | BOOLEAN NOT NULL DEFAULT false | |
| `timezone` | VARCHAR(50) | IANA tz, e.g. "Europe/Moscow" |
| `persona` | VARCHAR(50) NOT NULL DEFAULT 'marta' | Active persona name |
| `created_at` | TIMESTAMPTZ NOT NULL DEFAULT NOW() | |
| `updated_at` | TIMESTAMPTZ NOT NULL DEFAULT NOW() | Auto-updated by PG trigger |

Indexes: `idx_user_username(username) WHERE username IS NOT NULL`, `idx_user_last_message(last_message_timestamp DESC NULLS LAST)`

### `conversations` — Message history (ephemeral buffer)

| Column | Type | Notes |
|---|---|---|
| `id` | SERIAL PK | |
| `user_id` | BIGINT NOT NULL FK → users ON DELETE CASCADE | |
| `message_role` | VARCHAR(20) NOT NULL CHECK IN ('user','assistant') | |
| `message_content` | TEXT NOT NULL | |
| `timestamp` | TIMESTAMPTZ NOT NULL DEFAULT NOW() | |
| `created_at` | TIMESTAMPTZ NOT NULL DEFAULT NOW() | |

Indexes: `idx_conversation_user_ts_desc(user_id, timestamp DESC)`

**Lifecycle:** Ephemeral buffer — messages are deleted after Reflection processes them. The extracted narrative and episodes preserve the essential information.

### `user_memory` — Per-user long-term facts

| Column | Type | Notes |
|---|---|---|
| `user_id` | BIGINT PK FK → users ON DELETE CASCADE | |
| `memory_text` | TEXT NOT NULL DEFAULT '' | All facts as text, one per line with `- ` prefix |
| `updated_at` | TIMESTAMPTZ NOT NULL DEFAULT NOW() | Auto-updated by PG trigger |

### `events` — Calendar events

| Column | Type | Notes |
|---|---|---|
| `id` | SERIAL PK | |
| `user_id` | BIGINT NOT NULL FK → users ON DELETE CASCADE | |
| `title` | VARCHAR(255) NOT NULL | Event title |
| `description` | TEXT | Optional description |
| `start_at` | TIMESTAMPTZ NOT NULL | Event start time (UTC) |
| `end_at` | TIMESTAMPTZ | Optional event end time (UTC) |
| `all_day` | BOOLEAN NOT NULL DEFAULT false | All-day event flag |
| `location` | VARCHAR(500) | Optional location |
| `created_at` | TIMESTAMPTZ NOT NULL DEFAULT NOW() | |
| `updated_at` | TIMESTAMPTZ NOT NULL DEFAULT NOW() | Auto-updated by PG trigger |

Indexes: `idx_event_user_date(user_id, start_at)`

### `scheduled_triggers` — Scheduled proactive actions

| Column | Type | Notes |
|---|---|---|
| `id` | SERIAL PK | |
| `user_id` | BIGINT NOT NULL FK → users ON DELETE CASCADE | |
| `event_id` | INTEGER, nullable FK → events ON DELETE SET NULL | Associated calendar event |
| `name` | VARCHAR(255) NOT NULL | Human-readable trigger name |
| `action_type` | VARCHAR(50) NOT NULL CHECK IN ('send_message','agent_process') | |
| `action_payload` | TEXT NOT NULL | Message text or agent prompt |
| `cron_expression` | VARCHAR(255), nullable | 5-field cron for recurring; NULL = one-shot |
| `next_fire_at` | TIMESTAMPTZ NOT NULL | UTC |
| `fire_status` | VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK IN ('pending','firing','done') | |
| `is_active` | BOOLEAN NOT NULL DEFAULT true | |
| `last_fired_at` | TIMESTAMPTZ | |
| `last_fire_attempt_at` | TIMESTAMPTZ | Idempotency tracking for crash recovery |
| `fire_count` | INTEGER NOT NULL DEFAULT 0 | |
| `last_error` | TEXT | |
| `max_fires` | INTEGER, nullable | NULL = unlimited for recurring |
| `created_at` | TIMESTAMPTZ NOT NULL DEFAULT NOW() | |
| `updated_at` | TIMESTAMPTZ NOT NULL DEFAULT NOW() | Auto-updated by PG trigger |

Indexes: `idx_trigger_due(next_fire_at) WHERE is_active = true AND fire_status = 'pending'` (partial), `idx_trigger_user_active(user_id) WHERE is_active = true` (partial)

### `user_notes` — Per-user personal notes

| Column | Type | Notes |
|---|---|---|
| `id` | SERIAL PK | |
| `user_id` | BIGINT NOT NULL FK → users ON DELETE CASCADE | |
| `title` | CITEXT NOT NULL | Case-insensitive via CITEXT extension |
| `content` | TEXT NOT NULL DEFAULT '' | Note body |
| `labels` | JSONB NOT NULL DEFAULT '[]' | Array of label strings |
| `created_at` | TIMESTAMPTZ NOT NULL DEFAULT NOW() | |
| `updated_at` | TIMESTAMPTZ NOT NULL DEFAULT NOW() | Auto-updated by PG trigger |

Indexes: `idx_note_user_title(user_id, title)` — unique

### `agent_message_history` — Serialized pydantic-ai message history

| Column | Type | Notes |
|---|---|---|
| `user_id` | BIGINT PK FK → users ON DELETE CASCADE | One row per user |
| `messages_json` | JSONB NOT NULL DEFAULT '[]' | JSON-serialized `List[ModelMessage]` from pydantic-ai |
| `updated_at` | TIMESTAMPTZ NOT NULL DEFAULT NOW() | Auto-updated by PG trigger |

Used by `HistoryManager` to persist/restore pydantic-ai conversation state across bot restarts.

### `user_narrative` — Per-user long-term narrative memory

| Column | Type | Notes |
|---|---|---|
| `user_id` | BIGINT PK FK → users ON DELETE CASCADE | One row per user |
| `narrative_text` | TEXT NOT NULL DEFAULT '' | Free-form narrative |
| `message_count_at_update` | INTEGER NOT NULL DEFAULT 0 | Total user message count at last update |
| `updated_at` | TIMESTAMPTZ NOT NULL DEFAULT NOW() | Auto-updated by PG trigger |

### `user_episodes` — Per-user episodic memories

| Column | Type | Notes |
|---|---|---|
| `id` | SERIAL PK | |
| `user_id` | BIGINT NOT NULL FK → users ON DELETE CASCADE | |
| `event_date` | TIMESTAMPTZ NOT NULL | When the event occurred |
| `content` | TEXT NOT NULL | Description of the episode |
| `created_at` | TIMESTAMPTZ NOT NULL DEFAULT NOW() | |

Indexes: `idx_episode_user_date(user_id, event_date)`

## Auto-update Triggers

PostgreSQL triggers handle `updated_at` column updates (replaces SQLAlchemy `onupdate`):

```sql
CREATE OR REPLACE FUNCTION update_updated_at() RETURNS TRIGGER AS $$
BEGIN NEW.updated_at = NOW(); RETURN NEW; END;
$$ LANGUAGE plpgsql;
```

Applied to: `users`, `user_memory`, `events`, `scheduled_triggers`, `user_notes`, `agent_message_history`, `user_narrative`.

## DatabaseManager

```python
DatabaseManager(engine: AsyncEngine, session_factory: async_sessionmaker[AsyncSession])
  await .create_tables()    # Base.metadata.create_all (dev/testing only)
```

Schema is managed via `src/database/schema.sql` — run with `psql -f src/database/schema.sql`.

## Repositories

All repositories accept `session_factory: async_sessionmaker[AsyncSession]` in constructor. Each method opens its own session (session-per-operation). Critical methods decorated with `@db_retry` for transient errors.

### UserRepository
- `await create_user(user_id, username, first_name, last_name)`
- `await get_user(user_id)` → User | None
- `await get_or_create_user(...)` — updates name fields if changed
- `await update_user_activity(user_id)` — atomic `SET total_messages = total_messages + 1`
- `await is_user_allowed(user_id)` — see [authorization.md](authorization.md)
- `await approve_user(user_id)`, `await block_user(user_id)`, `await unblock_user(user_id)`
- `await get_all_users(status_filter)` — filter: `'approved'`, `'pending'`, `'blocked'`
- `await update_persona(user_id, persona_name)` — sets user's active persona
- `await delete_user(user_id)` — CASCADE deletes all related data

### ConversationRepository
- `await add_message(user_id, role, content)` → Conversation
- `await get_recent_messages(user_id, limit=10)` → List[Conversation]
- `await delete_user_conversations(user_id)` → int
- `await delete_messages_before(user_id, before_timestamp)` → int

### UserMemoryRepository
- `await get_memory_text(user_id)` → str
- `await set_memory_text(user_id, text)` — upsert
- `await append_to_memory(user_id, fact)` → updated text

### EventRepository
- `await create_event(user_id, title, description, start_at, end_at, all_day, location)` → Event
- `await get_user_events(user_id, from_dt, to_dt)` → List[Event] — filter by date range
- `await get_event(event_id, user_id)` → Event | None
- `await update_event(event_id, user_id, **fields)` → Event | None — update provided fields only
- `await delete_event(event_id, user_id)` → bool
- `await count_user_events(user_id)` → int
- `await cleanup_old_events(days=90)` → int — delete events older than N days

### TriggerRepository
- `await create_trigger(user_id, name, action_type, payload, next_fire_at, cron, max_fires)`
- `await get_due_triggers(now_utc)` — active + pending + past `next_fire_at`
- `await set_fire_status(trigger_id, status)`
- `await set_fire_attempt_at(trigger_id, timestamp)` — idempotency tracking
- `await get_user_triggers(user_id, active_only=True)`
- `await cancel_trigger(trigger_id, user_id)` → bool
- `await mark_fired(trigger_id, next_fire_at, error)` — updates count, deactivates if max reached
- `await update_trigger_event(trigger_id, user_id, event_id)` → bool — associate trigger with a calendar event
- `await recover_stale_firing()` — crash recovery
- `await cleanup_inactive_triggers(days=30)` — delete old inactive triggers

### NoteRepository
- `await upsert_note(user_id, title, content, labels=None)` → UserNote — if labels is None, keeps existing labels on update
- `await get_user_notes(user_id)` → List[UserNote]
- `await get_note_by_title(user_id, title)` → UserNote | None
- `await get_note_by_id(note_id, user_id)` → UserNote | None
- `await update_note_by_id(note_id, user_id, title=None, content=None, labels=None)` → UserNote | None — update only provided fields
- `await delete_note(note_id, user_id)` → bool
- `await count_user_notes(user_id)` → int
- `await get_user_labels(user_id)` → list[str] — all unique labels across user's notes, sorted
- `await add_note_label(note_id, user_id, label)` → UserNote | None — add single label; None if note not found
- `await remove_note_label(note_id, user_id, label)` → UserNote | None — remove single label; None if note not found

### NarrativeRepository
- `await get_narrative(user_id)` → UserNarrative | None
- `await get_narrative_text(user_id)` → str
- `await get_message_count_at_update(user_id)` → int
- `await save_narrative(user_id, text, message_count)` — upsert

### EpisodeRepository
- `await add_episodes(user_id, episodes)` → int
- `await get_recent_episodes(user_id, limit=20)` → list[UserEpisode]
- `await get_old_episodes(user_id, older_than)` → list[UserEpisode]
- `await delete_episodes(episode_ids)` → int

### MessageHistoryRepository
- `await get_history_json(user_id)` → str
- `await save_history_json(user_id, json_str)` — upsert
- `await clear_history(user_id)` — resets to `"[]"`

## Gotchas

- **PostgreSQL required**: SQLite is no longer supported; async repositories require asyncpg
- **Session-per-operation**: Each repository method creates its own session — no shared session state
- **`updated_at` via PG triggers**: Models do NOT use SQLAlchemy `onupdate` — the PostgreSQL trigger `update_updated_at()` is the sole mechanism
- **ON DELETE CASCADE**: All FK references cascade on user deletion; admin should use `is_blocked=true` (soft-delete) rather than `DELETE`
- **CITEXT extension**: Required for case-insensitive note titles; `src/database/schema.sql` creates it
- **JSONB for message history**: `messages_json` is JSONB, not TEXT
- **Retry decorator**: `@db_retry` retries on `TooManyConnectionsError` and `DeadlockDetectedError` (3 attempts, exponential backoff)
- **Admin uses sync engine**: Flask admin dashboard uses psycopg2 (sync) via `create_sync_db()`, not the async engine
