# Database

**Files:** `src/database/models.py`, `src/database/repository.py`

## Overview

SQLAlchemy ORM with 8 tables and 8 repository classes. Default engine: SQLite (`data/bot_database.db`). Repository pattern abstracts all DB operations.

## Tables

### `users` — Telegram users with auth state

| Column | Type | Notes |
|---|---|---|
| `user_id` | Integer PK | Telegram user ID |
| `username` | String(255), indexed | @username |
| `first_name` | String(255) | |
| `last_name` | String(255) | |
| `total_messages` | Integer (0) | Incremented per message |
| `last_message_timestamp` | DateTime | |
| `is_approved` | Boolean (False) | See [authorization.md](authorization.md) |
| `is_blocked` | Boolean (False) | |
| `is_active` | Boolean (True) | Set False when blocked |
| `agent_session_id` | String(255) | Legacy (unused since pydantic-ai migration) |
| `timezone` | String(50) | IANA tz, e.g. "Europe/Moscow" |
| `persona` | String(50), NOT NULL ("marta") | Active persona name |
| `created_at` | DateTime | auto |
| `updated_at` | DateTime | auto on update |

Indexes: `idx_user_active(is_active)`, `idx_user_last_message(last_message_timestamp)`

### `conversations` — Message history (ephemeral buffer)

| Column | Type | Notes |
|---|---|---|
| `id` | Integer PK auto | |
| `user_id` | FK → users | |
| `username` | String(255) | Denormalized |
| `message_role` | String(50) | `'user'` or `'assistant'` |
| `message_content` | Text | |
| `timestamp` | DateTime, indexed | |
| `tokens_used` | Integer (0) | Currently always 0; field exists for future use |

Indexes: `(user_id, timestamp)`, `message_role`, `timestamp`

**Lifecycle:** Ephemeral buffer — messages are deleted after Reflection processes them. The extracted narrative and episodes preserve the essential information. Only messages since the last Reflection exist at any given time.

### `user_memory` — Per-user long-term facts

| Column | Type | Notes |
|---|---|---|
| `user_id` | Integer PK, FK → users | |
| `memory_text` | Text ("") | All facts as text, one per line with `- ` prefix |
| `updated_at` | DateTime | auto on update |

### `scheduled_triggers` — Scheduled proactive actions

| Column | Type | Notes |
|---|---|---|
| `id` | Integer PK auto | |
| `user_id` | FK → users | |
| `name` | String(255) | Human-readable trigger name |
| `action_type` | String(50) | `"send_message"` or `"agent_process"` |
| `action_payload` | Text | Message text or agent prompt |
| `cron_expression` | String(255), nullable | 5-field cron for recurring; NULL = one-shot |
| `next_fire_at` | DateTime, indexed | UTC |
| `fire_status` | String(20) | `"pending"`, `"firing"`, `"done"` |
| `is_active` | Boolean (True) | |
| `last_fired_at` | DateTime | |
| `fire_count` | Integer (0) | |
| `last_error` | Text | |
| `max_fires` | Integer, nullable | NULL = unlimited for recurring |
| `created_at` | DateTime | auto |
| `updated_at` | DateTime | auto on update |

Indexes: `(is_active, next_fire_at)`, `(user_id, is_active)`

### `user_notes` — Per-user personal notes

| Column | Type | Notes |
|---|---|---|
| `id` | Integer PK auto | |
| `user_id` | FK → users, indexed | |
| `title` | String(255) | Note title |
| `content` | Text ("") | Note body |
| `created_at` | DateTime | auto |
| `updated_at` | DateTime | auto on update |

Indexes: `idx_note_user_title(user_id, title)` — unique, COLLATE NOCASE

Relationship: `User.notes` with `cascade="all, delete-orphan"` — deleting a user removes all their notes.

### `agent_message_history` — Serialized pydantic-ai message history

| Column | Type | Notes |
|---|---|---|
| `user_id` | Integer PK, FK → users | One row per user |
| `messages_json` | Text ("[]") | JSON-serialized `List[ModelMessage]` from pydantic-ai |
| `updated_at` | DateTime | auto on update |

Relationship: `User.agent_history`

Used by `HistoryManager` to persist/restore pydantic-ai conversation state across bot restarts. The JSON is serialized via `pydantic_ai.messages.ModelMessagesTypeAdapter`.

### `user_narrative` — Per-user long-term narrative memory

| Column | Type | Notes |
|---|---|---|
| `user_id` | Integer PK, FK → users | One row per user |
| `narrative_text` | Text | Free-form narrative summarizing the user's history |
| `message_count_at_update` | Integer | Total user message count at time of last update |
| `updated_at` | DateTime | auto on update |

### `user_episodes` — Per-user episodic memories

| Column | Type | Notes |
|---|---|---|
| `id` | Integer PK auto | |
| `user_id` | FK → users | |
| `event_date` | DateTime | When the event occurred (user-reported or inferred) |
| `content` | Text | Description of the episode |
| `created_at` | DateTime | auto |

Indexes: `(user_id, event_date)`

## DatabaseManager

```python
DatabaseManager(database_url: str)
  .create_tables()       # Base.metadata.create_all()
  .run_migrations()      # Ad-hoc ALTER TABLE for SQLite
  .get_session() → Session
```

### Migrations

No Alembic. Migrations are ad-hoc SQL in `run_migrations()`:
1. `ALTER TABLE users ADD COLUMN timezone` — silently catches if exists
2. `CREATE TABLE IF NOT EXISTS scheduled_triggers` + indexes
3. `CREATE TABLE IF NOT EXISTS user_notes` + unique index with COLLATE NOCASE
4. `ALTER TABLE users ADD COLUMN persona` (default `'marta'`) — silently catches if exists
5. `CREATE TABLE IF NOT EXISTS agent_message_history` — pydantic-ai message history
6. `CREATE TABLE IF NOT EXISTS user_narrative` — per-user narrative memory
7. `CREATE TABLE IF NOT EXISTS user_episodes` + index on `(user_id, event_date)`

## Repositories

### BaseRepository
- `commit()` — with rollback on error
- `rollback()`
- `refresh(instance)`

### UserRepository
- `create_user(user_id, username, first_name, last_name)`
- `get_user(user_id)` → User | None
- `get_or_create_user(...)` — updates name fields if changed
- `update_user_activity(user_id)` — increments `total_messages`, updates timestamp
- `is_user_allowed(user_id, allowed_user_ids)` — see [authorization.md](authorization.md)
- `approve_user(user_id)`, `block_user(user_id)`, `unblock_user(user_id)`
- `get_all_users(status_filter)` — filter: `'approved'`, `'pending'`, `'blocked'`
- `update_persona(user_id, persona_name)` — sets user's active persona
- `delete_user(user_id)` — cascades to conversations

### ConversationRepository
- `add_message(user_id, username, role, content, tokens_used)` → Conversation
- `get_recent_messages(user_id, limit=10)` → List[Conversation] (newest first)
- `delete_user_conversations(user_id)` → int — delete all conversations for a user (used by full reset)
- `delete_messages_before(user_id, before_timestamp)` → int — delete conversations older than cutoff (used by Reflection cleanup)

### UserMemoryRepository
- `get_memory_text(user_id)` → str
- `set_memory_text(user_id, text)` — upsert
- `append_to_memory(user_id, fact)` → updated text (prepends `- `)

### TriggerRepository
- `create_trigger(user_id, name, action_type, payload, next_fire_at, cron, max_fires)`
- `get_due_triggers(now_utc)` — active + pending + past `next_fire_at`
- `set_fire_status(trigger, status)`
- `get_user_triggers(user_id, active_only=True)`
- `cancel_trigger(trigger_id, user_id)` → bool
- `mark_fired(trigger, next_fire_at, error)` — updates count, deactivates if max reached
- `recover_stale_firing()` — crash recovery: reset `"firing"` → `"pending"`
- `cleanup_inactive(days=30)` — delete old inactive triggers

### NoteRepository
- `upsert_note(user_id, title, content)` → UserNote — create or update by title
- `get_user_notes(user_id)` → List[UserNote] — ordered by updated_at desc
- `get_note_by_title(user_id, title)` → UserNote | None — exact match first, then case-insensitive substring fallback
- `get_note_by_id(note_id, user_id)` → UserNote | None — scoped to user
- `delete_note(note_id, user_id)` → bool
- `count_user_notes(user_id)` → int

### NarrativeRepository
- `get_narrative(user_id)` → UserNarrative | None
- `get_narrative_text(user_id)` → str — returns empty string if no narrative exists
- `get_message_count_at_update(user_id)` → int — returns 0 if no narrative exists
- `save_narrative(user_id, text, message_count)` — upsert

### EpisodeRepository
- `add_episodes(user_id, episodes)` → int — batch add, each dict has `{event_date, content}`; returns count
- `get_recent_episodes(user_id, limit=20)` → list[UserEpisode] — most recent, returned in chronological order
- `get_old_episodes(user_id, older_than)` → list[UserEpisode] — for consolidation
- `delete_episodes(episode_ids)` → int — batch delete after consolidation

### MessageHistoryRepository
- `get_history_json(user_id)` → str — returns serialized JSON (defaults to `"[]"`)
- `save_history_json(user_id, json_str)` — upsert serialized message history
- `clear_history(user_id)` — resets to `"[]"` (used by `/reset` command)

## Gotchas

- **Database path**: Defaults to `data/bot_database.db` — ensure `data/` directory exists
- **No Alembic**: Migrations are manual SQL; new columns must be added to `run_migrations()`
- **Two sessions in main process**: The main bot uses one session for message handlers, and the TriggerScheduler uses a separate session to avoid SQLite lock contention
- **Admin uses separate sessions**: Each admin route creates its own session via `_get_db_session()`
- **`tokens_used` always 0**: pydantic-ai does not populate per-message token counts; field exists for future use
- **`agent_session_id` unused**: Legacy column from claude-agent-sdk migration; kept for schema compatibility but no longer read/written by application code
