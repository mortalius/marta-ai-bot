# Design: PostgreSQL Migration + Async SQLAlchemy + Schema Optimization

> Status: approved (v2)
> Created: 2026-03-01
> Updated: 2026-03-01 (v2 — incorporates 360 review feedback)

## Changelog (v1 → v2)

| # | Change | Source |
|---|--------|--------|
| 1 | ENUM types → CHECK constraints (easier ALTER) | Review: schema recommendation |
| 2 | Full migration script for all 8 tables | Review: B1 |
| 3 | Pre-migration data validation phase | Review: B2, H5 |
| 4 | Explicit UTC attach for DateTime → TIMESTAMPTZ | Review: B3 |
| 5 | `setval()` for ALL SERIAL sequences | Review: B4 |
| 6 | Rollback plan | Review: B5 |
| 7 | Per-user asyncio.Lock for concurrent tools | Review: H1 |
| 8 | Atomic post-run writes (batch transaction) | Review: H2 |
| 9 | Admin sync engine singleton (not per-request) | Review: H3 |
| 10 | DB retry/timeout configuration | Review: H4 |
| 11 | Remove `onupdate` from models (PG triggers only) | Review: H6 |
| 12 | Testing strategy | Review: H7 |
| 13 | Trigger fire idempotency tracking | Review: H8 |
| 14 | `user_notes` case-sensitivity pre-migration check | Review: schema |
| 15 | Conversations retention policy | Review: schema |
| 16 | `psycopg2` dependency for admin sync engine | Review: gap #10 |
| 17 | Downtime procedure | Review: gap #9 |
| 18 | `trigger_scheduler.py` timezone fix | Review: gap #11 |
| 19 | Migration order restructured into parallel phases | Review: migration order |

## Motivation

Три проблемы текущей архитектуры данных:

1. **Session sharing** — все репозитории в main handler path используют одну SQLAlchemy Session при `concurrent_updates(True)`. Concurrent asyncio tasks могут интерливить операции, вызывая data corruption.
2. **Event loop blocking** — sync DB calls в async tools блокируют asyncio event loop на время каждого `fsync()` / disk I/O.
3. **SQLite limitations** — отсутствие connection pooling, file-level locking, нет native JSON/array типов, нет partial indexes.

Решение: миграция на PostgreSQL + async SQLAlchemy (`AsyncSession` + `asyncpg`), с попутной оптимизацией схемы данных.

---

## Part 1: Анализ текущей схемы данных

### 1.1 Таблица `users`

**Текущая схема:**
```
user_id     INTEGER PK          — Telegram user ID
username    VARCHAR(255)         — @username
first_name  VARCHAR(255)
last_name   VARCHAR(255)
total_messages      INTEGER(0)
last_message_timestamp  DateTime
is_approved BOOLEAN(False)
is_blocked  BOOLEAN(False)
is_active   BOOLEAN(True)
agent_session_id    VARCHAR(255) — UNUSED (legacy)
timezone    VARCHAR(50)
persona     VARCHAR(50)          — default 'marta'
created_at  DateTime
updated_at  DateTime
```

**Проблемы:**
| Проблема | Детали | Серьёзность |
|----------|--------|-------------|
| `username VARCHAR(255)` — oversized | Telegram usernames max 32 chars | Low |
| `agent_session_id` — мёртвая колонка | Legacy от claude-agent-sdk, нигде не используется | Low |
| `persona VARCHAR(50)` — строка вместо enum | Всего 5 значений; нет FK constraint — можно записать мусор | Medium |
| `is_active` дублирует `is_blocked` | `block_user()` ставит оба; `is_active` нигде не проверяется отдельно от `is_blocked` кроме индекса | Low |
| `update_user_activity()` — read-then-write race | `get_user()` → modify → `commit()`. При concurrent messages от одного user, один update может потеряться | Medium |
| Индекс `idx_user_active(is_active)` малополезен | Low selectivity (почти все users active); никогда не используется как единственный фильтр | Low |

**Рекомендации для PG:**
- Удалить `agent_session_id` (dead column)
- `username` → `VARCHAR(32)` (Telegram limit)
- `update_user_activity()` → atomic `UPDATE ... SET total_messages = total_messages + 1`
- Заменить `idx_user_active` на более полезный partial index

### 1.2 Таблица `conversations` (ephemeral buffer)

**Текущая схема:**
```
id              INTEGER PK AUTO
user_id         FK → users
username        VARCHAR(255)      — денормализовано
message_role    VARCHAR(50)       — 'user' | 'assistant'
message_content TEXT
timestamp       DateTime, indexed
tokens_used     INTEGER(0)        — всегда 0 (unused)
```

**Проблемы:**
| Проблема | Детали | Серьёзность |
|----------|--------|-------------|
| `username` денормализовано | Дублирует `users.username`; пишется при каждом INSERT но никогда не читается (join по user_id) | Low |
| `tokens_used` — мёртвая колонка | Всегда 0, pydantic-ai не даёт per-message token counts | Low |
| `message_role VARCHAR(50)` без constraint | Можно записать любую строку; ожидается только 'user'\|'assistant' | Low |
| Индекс `idx_conversation_role(message_role)` бесполезен | Low selectivity (50/50 user/assistant); никогда не используется без user_id | Low |
| Нет DESC-оптимизированного индекса | `get_recent_messages()` делает `ORDER BY timestamp DESC` — существующий ASC индекс работает, но не оптимально | Medium |
| Таблица растёт без ограничения | Reflection удаляет processed messages, но если reflection отключён/сломан — безлимитный рост | Medium |

**Паттерны запросов:**
- `get_recent_messages(user_id, limit)` — **hot path** (reflection, admin, trigger). Фильтр: `user_id`, сортировка: `timestamp DESC`, лимит.
- `add_message(...)` — **hot path** (2 INSERT на каждое сообщение пользователя). Sequential, не batched.
- `delete_messages_before(user_id, cutoff)` — cold path (reflection cleanup).
- `delete_user_conversations(user_id)` — cold path (/reset, admin delete).

**Рекомендации для PG:**
- Удалить `username` (join по user_id если нужно)
- Удалить `tokens_used` (или заполнять из `result.usage()` — отдельная задача)
- `message_role` → `CHECK (message_role IN ('user', 'assistant'))` (v2: CHECK вместо ENUM)
- Заменить index `(user_id, timestamp)` на `(user_id, timestamp DESC)` для оптимального scan
- Удалить бесполезный `idx_conversation_role`
- Добавить retention policy (auto-delete > 30 days без reflection)

### 1.3 Таблица `user_memory` (semantic facts)

**Текущая схема:**
```
user_id     INTEGER PK, FK → users
memory_text TEXT ("")
updated_at  DateTime
```

**Архитектурное решение — хранение всех фактов как единый текстовый блок:**

Это осознанный trade-off:
- **Плюсы**: простота, атомарная запись/чтение, injected в system prompt целиком
- **Минусы**: нет query по отдельным фактам, append = read-all + concat + write-all, парсинг строк для count/delete

**Количественная оценка:**
- Лимит: 200 фактов (`memory_max_facts`)
- Средний факт: ~100 chars
- Max размер: ~20KB per user → при 1000 users = 20MB total
- Один `append_to_memory()` = 1 read + string concat + 1 upsert write

**Consolidation bottleneck** (`consolidation_service.py:140-143`):
```python
for fact in new_facts:
    self.memory_repo.append_to_memory(user_id, fact_text)  # N отдельных read+write!
```
10 фактов = 10 отдельных циклов read-concat-write вместо одного `set_memory_text()`.

**Рекомендации для PG:**
- Оставить single-text для MVP миграции (работает, размер управляем)
- Починить consolidation: один `set_memory_text()` вместо N `append_to_memory()`
- *Future*: нормализация в `user_memory_facts(user_id, fact_index, fact_text)` если нужны per-fact queries

### 1.4 Таблица `agent_message_history` (JSON blob)

**Текущая схема:**
```
user_id       INTEGER PK, FK → users
messages_json TEXT ("[]")
updated_at    DateTime
```

**Проблемы:**
| Проблема | Детали | Серьёзность |
|----------|--------|-------------|
| `TEXT` вместо `JSONB` | Нет валидации JSON, нет индексации содержимого, нет компрессии | Medium |
| Full read/write на каждое сообщение | `get_history_json()` → deserialize all → modify → serialize all → `save_history_json()` | Medium |
| Размер не ограничен в DB | С `history_max_messages=100` и tool calls: 100-200KB per user реалистично | Low |

**Количественная оценка:**
- 100 messages × ~1.5KB (avg with tool calls) = ~150KB per user
- 1000 users × 150KB = 150MB в одной колонке
- Каждое сообщение: полная десериализация + ресериализация 150KB JSON

**Рекомендации для PG:**
- `messages_json TEXT` → `messages_json JSONB` (compression, validation, indexing)
- GIN index на JSONB для будущих partial queries
- Без изменения application code (PostgreSQL driver handles JSONB <-> str conversion)

### 1.5 Таблица `scheduled_triggers`

**Текущая схема хорошо спроектирована.** Индексы `(is_active, next_fire_at)` и `(user_id, is_active)` оптимальны для query patterns.

**Проблемы:**
| Проблема | Детали | Серьёзность |
|----------|--------|-------------|
| `action_type VARCHAR(50)` без constraint | Ожидается 'send_message'\|'agent_process', нет проверки | Low |
| `fire_status VARCHAR(20)` без constraint | 'pending'\|'firing'\|'done' — можно записать мусор | Low |
| Индекс `(is_active, next_fire_at)` включает неактивные | 90% триггеров inactive; partial index эффективнее | Medium |
| Trigger fire not idempotent | Crash после отправки но до `mark_fired()` → повторная отправка при recovery | Medium |

**Рекомендации для PG:**
- `action_type` → `VARCHAR(50) CHECK (...)` (v2: CHECK вместо ENUM)
- `fire_status` → `VARCHAR(20) CHECK (...)` (v2: CHECK вместо ENUM)
- Partial index: `CREATE INDEX ... ON scheduled_triggers(next_fire_at) WHERE is_active = true AND fire_status = 'pending'`
- Добавить `last_fire_attempt_at TIMESTAMPTZ` для idempotency detection при recovery

### 1.6 Таблица `user_notes`

**Схема адекватна.** Unique index `(user_id, title COLLATE NOCASE)` — SQLite-специфичен.

**Рекомендации для PG:**
- Использовать `CITEXT` extension или `UNIQUE INDEX (user_id, LOWER(title))`
- Существующий fallback в `get_note_by_title()` (repository.py:682-691) с `func.lower()` уже PG-совместим
- **v2:** Pre-migration check для case-sensitivity дубликатов (см. Phase 4.0)

### 1.7 Таблицы `user_narrative` и `user_episodes`

**Narrative** — одна строка per user, обновляется при reflection. Нет проблем.

**Episodes:**
| Проблема | Детали | Серьёзность |
|----------|--------|-------------|
| `delete_episodes(episode_ids)` с `synchronize_session="fetch"` | Загружает объекты перед удалением; для bulk delete достаточно `synchronize_session=False` | Low |
| N+1 в consolidation | `_consolidate_all_users`: fetch all users → per-user `get_old_episodes()` | Medium |

**Рекомендации для PG:**
- Batch-оптимизация consolidation: один запрос `WHERE user_id IN (...) AND event_date < cutoff` с GROUP BY
- Partial index: `(user_id, event_date) WHERE event_date < NOW() - INTERVAL '90 days'` (для consolidation scan)

---

## Part 2: Scalability Assessment

### 2.1 Growth Projections

| Метрика | 10 users | 100 users | 1000 users | 10K users |
|---------|----------|-----------|------------|-----------|
| `conversations` rows | ~800 | ~8K | ~80K | ~800K |
| `conversations` size | ~400KB | ~4MB | ~40MB | ~400MB |
| `user_memory` total | ~200KB | ~2MB | ~20MB | ~200MB |
| `agent_message_history` total | ~1.5MB | ~15MB | ~150MB | ~1.5GB |
| `user_episodes` rows | ~500 | ~5K | ~50K | ~500K |
| DB write ops/sec (peak) | ~5 | ~50 | ~500 | ~5K |

*Assumptions: 80 messages between reflections, 150KB avg history, 200 facts per user.*

### 2.2 Bottlenecks by Scale

**100 users (current):**
- Нет проблем. SQLite справляется.

**1000 users:**
- `agent_message_history` at 150MB — serialize/deserialize 150KB per message starts to matter
- `conversations` at 40MB — reflection cleanup critical (if fails → unbounded growth)
- Shared session correctness bug likely to manifest
- Event loop blocking becomes noticeable (multiple concurrent users)

**10K users:**
- SQLite file locking becomes severe bottleneck
- Single-threaded writes can't handle 5K ops/sec
- `get_all_users()` in consolidation loads 10K user objects into memory
- Need proper connection pooling

### 2.3 Current Hot Path Cost

Per user message, DB operations:

```
handlers.py:    get_or_create_user()        1 read (+ conditional write)
handlers.py:    is_user_allowed()           1 read
agent_service:  _build_time_prefix()        1 read (user for timezone)
agent_service:  _build_deps()               1 read (user for timezone)  ← DUPLICATE
session_mgr:    get_message_history()       1 read (cached on hit)
[agent.run() — tool calls: 0-5 DB ops depending on tools used]
session_mgr:    save_message_history()      1 write
agent_service:  add_message() × 2           2 writes
agent_service:  update_user_activity()      1 read + 1 write
─────────────────────────────────────────────────────────
TOTAL: 6-7 reads + 4 writes = 10-11 DB ops per message
```

**Дубликаты:**
- `get_user()` вызывается 3-4 раза за одно сообщение (handlers, _build_time_prefix, _build_deps, update_activity)
- Можно сократить до 1 read с кешированием user object в request scope

### 2.4 Non-Atomic Transaction Risks

**Reflection** (`reflection_service.py:120-149`):
```
1. save_narrative()          ← commit
2. add_episodes()            ← commit
3. delete_messages_before()  ← commit
```
Если step 2 fails: narrative saved, episodes lost, messages NOT deleted (retry will re-process).
Если step 3 fails: narrative + episodes saved, messages NOT deleted (duplicate episodes on retry).

**Consolidation** (`consolidation_service.py:139-152`):
```
1. append_to_memory() × N    ← N commits
2. delete_episodes()          ← commit
```
Если step 2 fails: facts saved, episodes NOT deleted → duplicate facts on retry.

**Post-run writes** (`agent_service.py`):
```
1. add_message(user_msg)        ← commit 1
2. add_message(assistant_msg)   ← commit 2
3. update_user_activity()       ← commit 3
```
Если commit 2 fails: user message saved, assistant lost, total_messages not updated.

**Fix:** Wrap в single transaction (requires session-per-request pattern anyway).

### 2.5 Connection Pool Assessment (v2)

| Metric | Value |
|--------|-------|
| Pool config | `pool_size=10, max_overflow=20` (30 max) |
| DB time per message | ~12ms (4 ops × 3ms) |
| Peak throughput (1000 users, 1 msg/min) | 16.7 msg/sec |
| Avg connections in use | ~0.2 |
| Burst connections | 5-10 |
| **Verdict** | Pool sufficient up to ~5000 users |

### 2.6 Caching Strategy (v2)

- Redis NOT needed at 1000 users (single-process architecture)
- `HistoryManager._cache` handles expensive 150KB history reads
- User object cache (30s TTL, dict-based) eliminates 3-4 duplicate `get_user()` calls per message
- Redis becomes relevant only at horizontal scaling (multiple bot instances)

---

## Part 3: Migration Plan

### Phase 0: Prerequisites

**New dependencies:**
```
asyncpg>=0.30.0            # async PostgreSQL driver
sqlalchemy[asyncio]>=2.0   # async SQLAlchemy support (already have sqlalchemy)
psycopg2-binary>=2.9       # sync PG driver for admin Flask routes (v2)
```

Remove after migration:
```
# No SQLite-specific deps to remove (built into Python stdlib)
```

**Infrastructure:**
- PostgreSQL 16+ instance (local Docker or managed)
- `docker-compose.yml` update with `postgres` service
- Connection string (async): `postgresql+asyncpg://marta:password@localhost:5432/marta`
- Connection string (sync, admin): `postgresql+psycopg2://marta:password@localhost:5432/marta`

### Phase 1: Schema Migration (PostgreSQL DDL)

Новая схема с учётом всех рекомендаций. Изменения относительно текущей помечены `-- CHANGED` / `-- NEW` / `-- REMOVED`.

**v2 change:** ENUM types заменены на VARCHAR + CHECK constraints. ENUMs в PostgreSQL сложно изменять (`ALTER TYPE ... ADD VALUE` работает, но `REMOVE VALUE` — нет). CHECK constraints проще модифицировать: `ALTER TABLE ... DROP CONSTRAINT ... ADD CONSTRAINT`.

```sql
-- Extensions
CREATE EXTENSION IF NOT EXISTS citext;

-- v2: No ENUM types — using CHECK constraints instead (easier to ALTER)

-- ═══════════════════════════════════════════════════════════
-- users
-- ═══════════════════════════════════════════════════════════
CREATE TABLE users (
    user_id         INTEGER PRIMARY KEY,
    username        VARCHAR(32),                                -- CHANGED: 255 → 32
    first_name      VARCHAR(255),
    last_name       VARCHAR(255),
    total_messages  INTEGER NOT NULL DEFAULT 0,
    last_message_timestamp  TIMESTAMPTZ,                        -- CHANGED: DateTime → TIMESTAMPTZ
    is_approved     BOOLEAN NOT NULL DEFAULT false,
    is_blocked      BOOLEAN NOT NULL DEFAULT false,
    -- REMOVED: is_active (redundant with is_blocked)
    -- REMOVED: agent_session_id (dead column)
    timezone        VARCHAR(50),
    persona         VARCHAR(50) NOT NULL DEFAULT 'marta',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),         -- CHANGED: DateTime → TIMESTAMPTZ
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()          -- CHANGED: DateTime → TIMESTAMPTZ
);

CREATE INDEX idx_user_username ON users(username) WHERE username IS NOT NULL;
CREATE INDEX idx_user_last_message ON users(last_message_timestamp DESC NULLS LAST);
    -- CHANGED: added DESC + NULLS LAST for admin dashboard sorting
-- REMOVED: idx_user_active (low selectivity, unused)

-- ═══════════════════════════════════════════════════════════
-- conversations (ephemeral buffer)
-- ═══════════════════════════════════════════════════════════
CREATE TABLE conversations (
    id              SERIAL PRIMARY KEY,                         -- CHANGED: AUTOINCREMENT → SERIAL
    user_id         INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    -- REMOVED: username (denormalized, never queried)
    message_role    VARCHAR(20) NOT NULL                        -- CHANGED: VARCHAR(50) → VARCHAR(20) + CHECK
                    CHECK (message_role IN ('user', 'assistant')),
    message_content TEXT NOT NULL,
    timestamp       TIMESTAMPTZ NOT NULL DEFAULT NOW(),         -- CHANGED: DateTime → TIMESTAMPTZ
    -- REMOVED: tokens_used (always 0, dead column)
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()          -- NEW: explicit creation time
);

CREATE INDEX idx_conversation_user_ts_desc
    ON conversations(user_id, timestamp DESC);                  -- CHANGED: ASC → DESC for query pattern
-- REMOVED: idx_conversation_role (useless low-selectivity index)
-- REMOVED: idx_conversation_timestamp (redundant with composite)

-- ═══════════════════════════════════════════════════════════
-- user_memory (semantic facts)
-- ═══════════════════════════════════════════════════════════
CREATE TABLE user_memory (
    user_id     INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    memory_text TEXT NOT NULL DEFAULT '',
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
-- No changes to structure (single text block approach retained for MVP)

-- ═══════════════════════════════════════════════════════════
-- scheduled_triggers
-- ═══════════════════════════════════════════════════════════
CREATE TABLE scheduled_triggers (
    id              SERIAL PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    name            VARCHAR(255) NOT NULL,
    action_type     VARCHAR(50) NOT NULL                        -- CHANGED: unconstrained → CHECK
                    CHECK (action_type IN ('send_message', 'agent_process')),
    action_payload  TEXT NOT NULL,
    cron_expression VARCHAR(255),
    next_fire_at    TIMESTAMPTZ NOT NULL,                       -- CHANGED: DateTime → TIMESTAMPTZ
    fire_status     VARCHAR(20) NOT NULL DEFAULT 'pending'      -- CHANGED: unconstrained → CHECK
                    CHECK (fire_status IN ('pending', 'firing', 'done')),
    is_active       BOOLEAN NOT NULL DEFAULT true,
    last_fired_at   TIMESTAMPTZ,
    last_fire_attempt_at TIMESTAMPTZ,                           -- NEW (v2): idempotency tracking
    fire_count      INTEGER NOT NULL DEFAULT 0,
    last_error      TEXT,
    max_fires       INTEGER,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- CHANGED: partial index instead of full index (only active+pending triggers matter)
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
    title       CITEXT NOT NULL,                                -- CHANGED: VARCHAR + COLLATE NOCASE → CITEXT
    content     TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX idx_note_user_title ON user_notes(user_id, title);
    -- CHANGED: COLLATE NOCASE → CITEXT handles case-insensitivity natively

-- ═══════════════════════════════════════════════════════════
-- agent_message_history
-- ═══════════════════════════════════════════════════════════
CREATE TABLE agent_message_history (
    user_id         INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
    messages_json   JSONB NOT NULL DEFAULT '[]'::jsonb,         -- CHANGED: TEXT → JSONB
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
    event_date  TIMESTAMPTZ NOT NULL,                           -- CHANGED: DateTime → TIMESTAMPTZ
    content     TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_episode_user_date ON user_episodes(user_id, event_date);

-- ═══════════════════════════════════════════════════════════
-- updated_at auto-update trigger (PostgreSQL replacement for SQLAlchemy onupdate)
-- v2: this is the SOLE mechanism for updated_at — remove onupdate from models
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
CREATE TRIGGER trg_triggers_updated_at BEFORE UPDATE ON scheduled_triggers
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();
CREATE TRIGGER trg_notes_updated_at BEFORE UPDATE ON user_notes
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();
CREATE TRIGGER trg_msg_history_updated_at BEFORE UPDATE ON agent_message_history
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();
CREATE TRIGGER trg_narrative_updated_at BEFORE UPDATE ON user_narrative
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();

-- ═══════════════════════════════════════════════════════════
-- Conversations retention policy (v2)
-- Safety net: if reflection is disabled/broken, conversations won't grow forever
-- ═══════════════════════════════════════════════════════════
-- Option A: pg_cron (if available)
-- SELECT cron.schedule('conversations-cleanup', '0 4 * * *',
--     $$DELETE FROM conversations WHERE timestamp < NOW() - INTERVAL '30 days'$$);
--
-- Option B: Application-level (in consolidation service loop):
--   DELETE FROM conversations WHERE timestamp < NOW() - INTERVAL '30 days'
```

### Summary of Schema Changes

| Изменение | Таблица | Тип | Причина |
|-----------|---------|-----|---------|
| `VARCHAR(255)` → `VARCHAR(32)` | users.username | resize | Telegram limit |
| Remove `agent_session_id` | users | drop column | Dead column |
| Remove `is_active` | users | drop column | Redundant with `is_blocked` |
| `DateTime` → `TIMESTAMPTZ` | all tables | type change | Native PG timestamps с timezone |
| Remove `username` | conversations | drop column | Denormalized, never queried |
| Remove `tokens_used` | conversations | drop column | Always 0, dead |
| `VARCHAR(50)` → `VARCHAR(20) + CHECK` | conversations.message_role | type + constraint | v2: CHECK instead of ENUM |
| `VARCHAR(50)` → `VARCHAR(50) + CHECK` | triggers.action_type | constraint | v2: CHECK instead of ENUM |
| `VARCHAR(20)` → `VARCHAR(20) + CHECK` | triggers.fire_status | constraint | v2: CHECK instead of ENUM |
| `TEXT` → `JSONB` | agent_message_history.messages_json | type change | Compression, validation, indexing |
| `VARCHAR + COLLATE NOCASE` → `CITEXT` | user_notes.title | type change | PG-native case-insensitivity |
| Full index → Partial index | scheduled_triggers | index change | Only active triggers in index |
| ASC → DESC | conversations(user_id, timestamp) | index change | Match query ORDER BY DESC |
| Remove `idx_conversation_role` | conversations | drop index | Low selectivity, unused |
| `ON DELETE CASCADE` | all FK | constraint | Proper cascade cleanup |
| `updated_at` triggers | all tables | new triggers | Server-side auto-update (sole mechanism) |
| Add `last_fire_attempt_at` | scheduled_triggers | new column | v2: idempotency tracking |
| Retention policy | conversations | operational | v2: safety net for unbounded growth |

**ON DELETE CASCADE safety note (v2):** CASCADE корректен для user deletion. Но: admin dashboard **не должен** использовать `DELETE FROM users` — только `is_blocked=true` (soft-delete). CASCADE может быть медленным при >10K conversations per user. Retention policy (pg_cron / app-level) предотвращает такое накопление.

---

### Phase 2: Async SQLAlchemy Infrastructure

**2.1 Engine + Session Factory**

Файл: `src/database/engine.py` (новый)

```python
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

def create_async_db(database_url: str):
    """Create async engine and session factory.

    database_url: 'postgresql+asyncpg://user:pass@host:5432/dbname'
    """
    engine = create_async_engine(
        database_url,
        pool_size=10,          # base connections
        max_overflow=20,       # burst connections
        pool_timeout=30,       # wait for connection
        pool_recycle=1800,     # recycle after 30 min
        echo=False,
        # v2: query timeout — prevent hanging queries
        connect_args={"command_timeout": 10},
    )
    session_factory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,  # avoid lazy load after commit
    )
    return engine, session_factory


def create_sync_db(database_url: str):
    """Create sync engine for admin Flask routes.

    database_url: 'postgresql+psycopg2://user:pass@host:5432/dbname'

    v2: singleton — created once in create_app(), stored in app.config.
    NOT per-request (was a bug in v1 admin routes).
    """
    engine = create_engine(
        database_url,
        pool_size=3,            # admin has low concurrency
        max_overflow=5,
        pool_timeout=10,
        pool_recycle=1800,
        echo=False,
    )
    session_factory = sessionmaker(bind=engine)
    return engine, session_factory
```

**2.2 Repository Migration (sync → async)**

Каждый метод репозитория становится `async def` с `await` на query operations:

```python
# Before (sync):
class UserRepository(BaseRepository):
    def get_user(self, user_id: int) -> Optional[User]:
        return self.session.query(User).filter(User.user_id == user_id).first()

# After (async):
class UserRepository:
    def __init__(self, session_factory):
        self._session_factory = session_factory

    async def get_user(self, user_id: int) -> Optional[User]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(User).where(User.user_id == user_id)
            )
            return result.scalar_one_or_none()
```

**Ключевые изменения паттерна:**
1. Session-per-operation (не shared session)
2. `session.query(Model)` → `select(Model)` + `session.execute()` (SQLAlchemy 2.0 style)
3. Каждый метод получает session из factory, не хранит state
4. **v2:** Remove `onupdate=datetime.utcnow` from all model columns — rely on PG triggers only

**2.3 Session Scope Strategy**

Три уровня:
- **Tools/handlers**: session-per-operation (каждый repo call — своя session). Простейший паттерн, no state sharing.
- **Transactions** (reflection, consolidation): explicit `async with session_factory() as session: ... await session.commit()` с передачей session через несколько операций.
- **Post-run batch** (v2): `add_messages() + update_user_activity()` в одной транзакции (см. Phase 3.2, H2 fix).

**2.4 Error Handling Strategy (v2)**

```python
# Base retry decorator for transient DB errors
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
from asyncpg.exceptions import TooManyConnectionsError, DeadlockDetectedError

db_retry = retry(
    retry=retry_if_exception_type((TooManyConnectionsError, DeadlockDetectedError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.5, min=0.5, max=5),
)

# Applied to critical repo methods:
@db_retry
async def get_user(self, user_id: int) -> Optional[User]:
    ...
```

Scope: retry only transient errors. Permanent errors (integrity violation, invalid data) — raise immediately.

**2.5 Per-User Concurrent Tool Locks (v2)**

pydantic-ai может выполнять tool calls параллельно (`asyncio.gather`). Два concurrent calls для одного user (e.g., `get_memory()` + `remember_fact()`) с session-per-operation → race на read/write.

```python
# src/tools/locks.py (new)
import asyncio

_user_locks: dict[int, asyncio.Lock] = {}

def get_user_lock(user_id: int) -> asyncio.Lock:
    """Get or create a per-user lock for serializing memory-mutating operations."""
    if user_id not in _user_locks:
        _user_locks[user_id] = asyncio.Lock()
    return _user_locks[user_id]

# Usage in mcp_tools.py:
@agent.tool
async def remember_fact(ctx: RunContext[BotDeps], fact: str) -> str:
    async with get_user_lock(ctx.deps.user_id):
        await ctx.deps.memory_repo.append_to_memory(ctx.deps.user_id, fact)
        return "Remembered."
```

Apply to: `remember_fact`, `replace_memory`, `forget_fact`, `consolidate_memory`.

### Phase 3: Code Migration (по модулям)

**3.1 Порядок миграции (v2 — restructured for parallelism):**

```
Phase A (sequential — foundation):
  1. database/engine.py        — NEW: async + sync engines, session factories
  2. database/models.py        — UPDATE: drop columns, CHECK constraints, JSONB, remove onupdate
  3. database/repository.py    — REWRITE: sync → async, session-per-op, retry decorator
  4. tools/locks.py            — NEW: per-user asyncio.Lock (v2)

Phase B (parallel — consumers of async repo):
  ├── ai/deps.py + tools/mcp_tools.py  — session_factory injection, await repo calls, user locks
  ├── services/session_manager.py + services/agent_service.py — async, user caching, batch writes
  ├── bot/handlers.py + bot/commands.py — async repo calls
  ├── services/trigger_scheduler.py — async, timezone fix, idempotency tracking
  ├── services/reflection_service.py + services/consolidation_service.py — async + transactions
  └── admin/routes.py + admin/app.py — sync PG engine singleton (independent)

Phase C (sequential — integration):
  main.py                      — SIMPLIFY: one async engine, sync engine for admin
  scripts/migrate_sqlite_to_pg.py — data migration
  docker-compose.yml + config.py — infrastructure

Phase D (post-migration):
  alembic/                     — Alembic init (baseline)
  docs/                        — Documentation update
```

**3.2 Optimizations during migration:**

**Fix duplicate user reads in hot path:**
```python
# agent_service.py — before:
def _build_time_prefix(self, user_id):
    user = self.user_repo.get_user(user_id)  # read 1
    ...

def _build_deps(self, user_id, ...):
    user = self.user_repo.get_user(user_id)  # read 2 (duplicate!)
    ...

# After: load once, pass through
async def process_message(self, user_id, ...):
    user = await self.user_repo.get_user(user_id)  # single read
    time_prefix = self._build_time_prefix(user)     # pass user object
    deps = self._build_deps(user, ...)              # pass user object
```

**Fix non-atomic reflection:**
```python
# reflection_service.py — after:
async def run_reflection(self, user_id):
    async with self.session_factory() as session:
        # All in one transaction:
        await self._save_narrative(session, user_id, data.narrative, msg_count)
        await self._add_episodes(session, user_id, data.episodes)
        await self._cleanup_messages(session, user_id, cutoff)
        await session.commit()  # atomic
```

**Fix consolidation N appends:**
```python
# consolidation_service.py — after:
async def _consolidate_user(self, user_id, old_episodes):
    ...
    if new_facts:
        existing = await self.memory_repo.get_memory_text(user_id)
        combined = existing + "\n".join(f"- {f}" for f in new_facts)
        await self.memory_repo.set_memory_text(user_id, combined)  # ONE write
    await self.episode_repo.delete_episodes(episode_ids)
```

**Fix atomic update_user_activity:**
```python
# repository.py — after:
async def update_user_activity(self, user_id: int):
    async with self._session_factory() as session:
        await session.execute(
            update(User)
            .where(User.user_id == user_id)
            .values(
                total_messages=User.total_messages + 1,
                last_message_timestamp=func.now(),
            )
        )
        await session.commit()
```

**Fix non-atomic post-run writes (v2, H2):**
```python
# agent_service.py — after:
async def _save_post_run(self, user_id: int, user_text: str, response: str):
    async with self.session_factory() as session:
        # Batch: 2 conversation inserts + 1 user activity update — all in one transaction
        session.add(Conversation(user_id=user_id, message_role="user", message_content=user_text))
        session.add(Conversation(user_id=user_id, message_role="assistant", message_content=response))
        await session.execute(
            update(User)
            .where(User.user_id == user_id)
            .values(
                total_messages=User.total_messages + 1,
                last_message_timestamp=func.now(),
            )
        )
        await session.commit()  # atomic
```

**Fix trigger_scheduler.py timezone (v2, B3/gap #11):**
```python
# trigger_scheduler.py — before:
next_fire = next_fire.replace(tzinfo=None)  # BREAKS with TIMESTAMPTZ!

# After: keep timezone-aware throughout
from datetime import timezone as tz
next_fire = next_fire.replace(tzinfo=tz.utc)  # or ensure already tz-aware
```

**Fix trigger fire idempotency (v2, H8):**
```python
# trigger_scheduler.py — after:
async def _fire_trigger(self, trigger):
    # Set attempt timestamp BEFORE external call
    await self.trigger_repo.set_fire_attempt_at(trigger.id, datetime.now(tz.utc))
    await self.trigger_repo.set_fire_status(trigger.id, "firing")

    # External call (Telegram API)
    await self._execute_action(trigger)

    # Mark complete
    await self.trigger_repo.mark_fired(trigger.id)

# On recovery: check last_fire_attempt_at — if recent, trigger was likely sent
```

**Fix admin engine singleton (v2, H3):**
```python
# admin/app.py — after:
def create_app(sync_session_factory):
    app = Flask(__name__)
    app.config["DB_SESSION_FACTORY"] = sync_session_factory  # singleton, NOT per-request
    ...

# admin/routes.py — after:
def _get_session():
    return current_app.config["DB_SESSION_FACTORY"]()  # use singleton factory
```

**Remove onupdate from models (v2, H6):**
```python
# models.py — before:
updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

# After: PG trigger handles updated_at, no Python-side callback
updated_at = Column(TIMESTAMPTZ, server_default=func.now())  # no onupdate
```

---

### Phase 4: Data Migration (SQLite → PostgreSQL)

**4.0 Pre-Migration Validation (v2)**

Run BEFORE any data migration to catch data that would crash on insert:

```python
"""Pre-migration data validation."""
import sqlite3
import json
import sys

def validate(db_path: str) -> bool:
    sqlite = sqlite3.connect(db_path)
    errors = []

    # V1: CHECK constraint violations (would fail CHECK constraints)
    for query, desc in [
        ("SELECT DISTINCT message_role FROM conversations "
         "WHERE message_role NOT IN ('user','assistant')",
         "conversations.message_role invalid values"),
        ("SELECT DISTINCT action_type FROM scheduled_triggers "
         "WHERE action_type NOT IN ('send_message','agent_process')",
         "triggers.action_type invalid values"),
        ("SELECT DISTINCT fire_status FROM scheduled_triggers "
         "WHERE fire_status NOT IN ('pending','firing','done')",
         "triggers.fire_status invalid values"),
    ]:
        rows = sqlite.execute(query).fetchall()
        if rows:
            errors.append(f"{desc}: {[r[0] for r in rows]}")

    # V2: Malformed JSON in agent_message_history (would fail JSONB cast)
    for row in sqlite.execute(
        "SELECT user_id, messages_json FROM agent_message_history"
    ):
        try:
            json.loads(row[1])
        except (json.JSONDecodeError, TypeError):
            errors.append(f"agent_message_history: corrupt JSON for user_id={row[0]}")

    # V3: Case-sensitivity duplicates in user_notes (would fail CITEXT UNIQUE)
    dupes = sqlite.execute(
        "SELECT user_id, LOWER(title), COUNT(*) FROM user_notes "
        "GROUP BY 1, 2 HAVING COUNT(*) > 1"
    ).fetchall()
    if dupes:
        errors.append(f"user_notes: case-insensitive duplicates: {dupes}")

    # V4: Empty/null timestamps (would fail NOT NULL TIMESTAMPTZ)
    for table, col in [
        ("conversations", "timestamp"),
        ("scheduled_triggers", "next_fire_at"),
        ("scheduled_triggers", "created_at"),
    ]:
        count = sqlite.execute(
            f"SELECT COUNT(*) FROM {table} WHERE {col} IS NULL OR {col} = ''"
        ).fetchone()[0]
        if count:
            errors.append(f"{table}.{col}: {count} null/empty values")

    sqlite.close()

    if errors:
        print("VALIDATION FAILED:")
        for e in errors:
            print(f"  - {e}")
        return False

    print("Validation passed.")
    return True

if __name__ == "__main__":
    sys.exit(0 if validate("data/bot_database.db") else 1)
```

**4.1 Migration script (`scripts/migrate_sqlite_to_pg.py`) — COMPLETE (v2):**

```python
"""One-time data migration from SQLite to PostgreSQL.

v2: complete implementation for all 8 tables with edge case handling.
"""
import sqlite3
import asyncpg
import asyncio
import json
from datetime import datetime, timezone

# ─── Helpers ───────────────────────────────────────────────

def parse_ts(ts_str: str | None) -> datetime | None:
    """Parse SQLite timestamp string to timezone-aware datetime.

    v2 fix (B3): explicitly attach UTC timezone to prevent silent corruption
    when PG server timezone != UTC.
    """
    if not ts_str:
        return None
    dt = datetime.fromisoformat(ts_str)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


async def migrate(sqlite_path: str = "data/bot_database.db",
                  pg_dsn: str = "postgresql://marta:password@localhost/marta"):
    sqlite = sqlite3.connect(sqlite_path)
    sqlite.row_factory = sqlite3.Row
    pg = await asyncpg.connect(pg_dsn)

    try:
        # ─── 1. users (drop agent_session_id, is_active) ──────
        print("Migrating users...")
        rows = sqlite.execute(
            "SELECT user_id, username, first_name, last_name, "
            "total_messages, last_message_timestamp, is_approved, "
            "is_blocked, timezone, persona, created_at, updated_at "
            "FROM users"
        ).fetchall()
        for r in rows:
            await pg.execute(
                "INSERT INTO users (user_id, username, first_name, last_name, "
                "total_messages, last_message_timestamp, is_approved, is_blocked, "
                "timezone, persona, created_at, updated_at) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)",
                r["user_id"], r["username"], r["first_name"], r["last_name"],
                r["total_messages"] or 0, parse_ts(r["last_message_timestamp"]),
                bool(r["is_approved"]), bool(r["is_blocked"]),
                r["timezone"], r["persona"] or "marta",
                parse_ts(r["created_at"]), parse_ts(r["updated_at"]),
            )
        print(f"  {len(rows)} users migrated")

        # ─── 2. conversations (drop username, tokens_used) ────
        print("Migrating conversations...")
        rows = sqlite.execute(
            "SELECT id, user_id, message_role, message_content, timestamp "
            "FROM conversations"
        ).fetchall()
        for r in rows:
            ts = parse_ts(r["timestamp"])
            await pg.execute(
                "INSERT INTO conversations (id, user_id, message_role, "
                "message_content, timestamp, created_at) "
                "VALUES ($1,$2,$3,$4,$5,$5)",
                r["id"], r["user_id"], r["message_role"],
                r["message_content"], ts,
            )
        # v2 fix (B4): reset sequence
        await pg.execute(
            "SELECT setval('conversations_id_seq', "
            "(SELECT COALESCE(MAX(id),0) FROM conversations))"
        )
        print(f"  {len(rows)} conversations migrated")

        # ─── 3. user_memory ───────────────────────────────────
        print("Migrating user_memory...")
        rows = sqlite.execute(
            "SELECT user_id, memory_text, updated_at FROM user_memory"
        ).fetchall()
        for r in rows:
            await pg.execute(
                "INSERT INTO user_memory (user_id, memory_text, updated_at) "
                "VALUES ($1,$2,$3)",
                r["user_id"], r["memory_text"] or "",
                parse_ts(r["updated_at"]),
            )
        print(f"  {len(rows)} user_memory rows migrated")

        # ─── 4. scheduled_triggers (CHECK constraint values) ──
        print("Migrating scheduled_triggers...")
        rows = sqlite.execute(
            "SELECT id, user_id, name, action_type, action_payload, "
            "cron_expression, next_fire_at, fire_status, is_active, "
            "last_fired_at, fire_count, last_error, max_fires, "
            "created_at, updated_at FROM scheduled_triggers"
        ).fetchall()
        for r in rows:
            await pg.execute(
                "INSERT INTO scheduled_triggers (id, user_id, name, action_type, "
                "action_payload, cron_expression, next_fire_at, fire_status, "
                "is_active, last_fired_at, last_fire_attempt_at, fire_count, "
                "last_error, max_fires, created_at, updated_at) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,NULL,$11,$12,$13,$14,$15)",
                r["id"], r["user_id"], r["name"], r["action_type"],
                r["action_payload"], r["cron_expression"],
                parse_ts(r["next_fire_at"]), r["fire_status"],
                bool(r["is_active"]), parse_ts(r["last_fired_at"]),
                r["fire_count"] or 0, r["last_error"], r["max_fires"],
                parse_ts(r["created_at"]), parse_ts(r["updated_at"]),
            )
        # v2 fix (B4): reset sequence
        await pg.execute(
            "SELECT setval('scheduled_triggers_id_seq', "
            "(SELECT COALESCE(MAX(id),0) FROM scheduled_triggers))"
        )
        print(f"  {len(rows)} triggers migrated")

        # ─── 5. user_notes (CITEXT) ──────────────────────────
        print("Migrating user_notes...")
        rows = sqlite.execute(
            "SELECT id, user_id, title, content, created_at, updated_at "
            "FROM user_notes"
        ).fetchall()
        for r in rows:
            await pg.execute(
                "INSERT INTO user_notes (id, user_id, title, content, "
                "created_at, updated_at) VALUES ($1,$2,$3,$4,$5,$6)",
                r["id"], r["user_id"], r["title"], r["content"] or "",
                parse_ts(r["created_at"]), parse_ts(r["updated_at"]),
            )
        # v2 fix (B4): reset sequence
        await pg.execute(
            "SELECT setval('user_notes_id_seq', "
            "(SELECT COALESCE(MAX(id),0) FROM user_notes))"
        )
        print(f"  {len(rows)} notes migrated")

        # ─── 6. agent_message_history (TEXT → JSONB) ──────────
        print("Migrating agent_message_history...")
        rows = sqlite.execute(
            "SELECT user_id, messages_json, updated_at "
            "FROM agent_message_history"
        ).fetchall()
        for r in rows:
            # v2 fix (H5): validate JSON before JSONB cast
            raw = r["messages_json"] or "[]"
            try:
                json.loads(raw)  # validate
            except json.JSONDecodeError:
                print(f"  WARNING: corrupt JSON for user_id={r['user_id']}, using []")
                raw = "[]"
            await pg.execute(
                "INSERT INTO agent_message_history (user_id, messages_json, updated_at) "
                "VALUES ($1, $2::jsonb, $3)",
                r["user_id"], raw, parse_ts(r["updated_at"]),
            )
        print(f"  {len(rows)} message histories migrated")

        # ─── 7. user_narrative ────────────────────────────────
        print("Migrating user_narrative...")
        rows = sqlite.execute(
            "SELECT user_id, narrative_text, message_count_at_update, updated_at "
            "FROM user_narrative"
        ).fetchall()
        for r in rows:
            await pg.execute(
                "INSERT INTO user_narrative (user_id, narrative_text, "
                "message_count_at_update, updated_at) VALUES ($1,$2,$3,$4)",
                r["user_id"], r["narrative_text"] or "",
                r["message_count_at_update"] or 0,
                parse_ts(r["updated_at"]),
            )
        print(f"  {len(rows)} narratives migrated")

        # ─── 8. user_episodes ─────────────────────────────────
        print("Migrating user_episodes...")
        rows = sqlite.execute(
            "SELECT id, user_id, event_date, content, created_at "
            "FROM user_episodes"
        ).fetchall()
        for r in rows:
            await pg.execute(
                "INSERT INTO user_episodes (id, user_id, event_date, content, "
                "created_at) VALUES ($1,$2,$3,$4,$5)",
                r["id"], r["user_id"], parse_ts(r["event_date"]),
                r["content"], parse_ts(r["created_at"]),
            )
        # v2 fix (B4): reset sequence
        await pg.execute(
            "SELECT setval('user_episodes_id_seq', "
            "(SELECT COALESCE(MAX(id),0) FROM user_episodes))"
        )
        print(f"  {len(rows)} episodes migrated")

        # ─── 9. Validate row counts ──────────────────────────
        print("\nValidating row counts...")
        all_ok = True
        for table in ['users', 'conversations', 'user_memory', 'scheduled_triggers',
                      'user_notes', 'agent_message_history', 'user_narrative', 'user_episodes']:
            sqlite_count = sqlite.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            pg_count = await pg.fetchval(f"SELECT COUNT(*) FROM {table}")
            status = "OK" if sqlite_count == pg_count else "MISMATCH"
            if status == "MISMATCH":
                all_ok = False
            print(f"  {table}: SQLite={sqlite_count} PG={pg_count} [{status}]")

        # ─── 10. Post-migration integrity checks (v2) ────────
        print("\nRunning integrity checks...")

        # FK integrity
        orphans = await pg.fetchval(
            "SELECT COUNT(*) FROM conversations c "
            "LEFT JOIN users u ON c.user_id = u.user_id "
            "WHERE u.user_id IS NULL"
        )
        print(f"  Orphan conversations: {orphans}")

        # JSONB validity (should be 0 — we validated on insert)
        invalid_json = await pg.fetchval(
            "SELECT COUNT(*) FROM agent_message_history "
            "WHERE messages_json IS NULL"
        )
        print(f"  Null JSONB rows: {invalid_json}")

        # Sequence check — ensure next INSERT won't conflict
        for seq, table in [
            ('conversations_id_seq', 'conversations'),
            ('scheduled_triggers_id_seq', 'scheduled_triggers'),
            ('user_notes_id_seq', 'user_notes'),
            ('user_episodes_id_seq', 'user_episodes'),
        ]:
            seq_val = await pg.fetchval(f"SELECT last_value FROM {seq}")
            max_id = await pg.fetchval(f"SELECT COALESCE(MAX(id),0) FROM {table}")
            status = "OK" if seq_val >= max_id else "MISMATCH"
            print(f"  {seq}: seq={seq_val} max_id={max_id} [{status}]")

        if all_ok:
            print("\nMigration completed successfully.")
        else:
            print("\nMigration completed with WARNINGS — review mismatches above.")

    finally:
        sqlite.close()
        await pg.close()


if __name__ == "__main__":
    asyncio.run(migrate())
```

**4.2 Mapping for dropped/changed columns:**

| SQLite column | PostgreSQL | Migration |
|---------------|-----------|-----------|
| `users.agent_session_id` | DROPPED | Skip |
| `users.is_active` | DROPPED | Skip (derive from `is_blocked`) |
| `conversations.username` | DROPPED | Skip |
| `conversations.tokens_used` | DROPPED | Skip |
| `conversations.message_role` (text) | VARCHAR(20) + CHECK | Direct insert (values already valid after pre-validation) |
| `triggers.action_type` (text) | VARCHAR(50) + CHECK | Direct insert (values already valid after pre-validation) |
| `triggers.fire_status` (text) | VARCHAR(20) + CHECK | Direct insert (values already valid after pre-validation) |
| `agent_message_history.messages_json` (text) | JSONB | Cast `::jsonb` (validated on insert) |
| `user_notes.title` (varchar) | CITEXT | Implicit cast (duplicates caught in pre-validation) |
| All DateTime columns | TIMESTAMPTZ | `parse_ts()` — explicit UTC attach |

**4.3 Rollback Plan (v2)**

```
BEFORE MIGRATION:
  1. Stop the bot: systemctl stop marta-bot
  2. Create SQLite backup: cp data/bot_database.db data/bot_database.db.backup.$(date +%s)
  3. Record current DATABASE_URL

ROLLBACK TRIGGERS:
  - Pre-validation fails (invalid data in SQLite)
  - Row count mismatch after migration
  - Integrity check failures
  - Application smoke test fails on PG

ROLLBACK PROCEDURE (pre-cutover):
  1. DROP DATABASE marta;
  2. CREATE DATABASE marta;
  3. Fix the issue
  4. Retry migration from SQLite backup

ROLLBACK PROCEDURE (post-cutover, app already running on PG):
  1. Stop the bot
  2. Revert DATABASE_URL to sqlite:///data/bot_database.db.backup.*
  3. Revert code to pre-migration branch (git checkout)
  4. Start the bot on SQLite
  5. Investigate PG issue
  Note: messages sent after cutover will be lost in rollback
```

**4.4 Downtime Procedure (v2)**

Estimated downtime: 5-15 minutes (depending on data volume).

```
Step 1: Announce maintenance (Telegram broadcast to active users)
Step 2: Stop the bot (systemctl stop marta-bot)
Step 3: Backup SQLite (cp data/bot_database.db ...)
Step 4: Run pre-validation (python scripts/validate_pre_migration.py)
Step 5: Run DDL on PG (psql -f scripts/schema.sql)
Step 6: Run data migration (python scripts/migrate_sqlite_to_pg.py)
Step 7: Deploy new code (git pull + restart)
Step 8: Smoke test (send test message, check admin dashboard)
Step 9: Monitor logs for 10 minutes
Step 10: Announce maintenance complete
```

### Phase 5: Infrastructure

**5.1 Docker Compose addition:**

```yaml
services:
  postgres:
    image: postgres:16-alpine
    environment:
      POSTGRES_DB: marta
      POSTGRES_USER: marta
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
    volumes:
      - pgdata:/var/lib/postgresql/data
    ports:
      - "5432:5432"
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U marta"]
      interval: 5s
      timeout: 5s
      retries: 5

volumes:
  pgdata:
```

**5.2 Config update (`config.py`):**

```python
# Before:
database_url: str = "sqlite:///data/bot_database.db"

# After:
database_url: str = "postgresql+asyncpg://marta:password@localhost:5432/marta"
# v2: admin sync URL derived automatically
admin_database_url: str = "postgresql+psycopg2://marta:password@localhost:5432/marta"
```

**5.3 Admin dashboard (v2):**

**Decision: Option A** — Keep Flask sync, but fix engine singleton.

```python
# admin/app.py — create sync engine ONCE, not per-request
from src.database.engine import create_sync_db

def create_app(config):
    app = Flask(__name__)
    _, sync_session_factory = create_sync_db(config.admin_database_url)
    app.config["DB_SESSION_FACTORY"] = sync_session_factory
    ...
```

**5.4 Testing Strategy (v2)**

**Dependencies:**
```
pytest>=8.0
pytest-asyncio>=0.23
testcontainers[postgres]>=4.0    # or manual Docker PG for tests
```

**Test plan:**
1. **Unit tests**: repository methods (async) against test PG instance
2. **Fixtures**: transaction rollback per test (no cleanup needed)
3. **Migration dry-run**: run on copy of prod SQLite before real migration
4. **Smoke tests**: each of 8 repository classes — CRUD happy path
5. **Integration**: agent_service.process_message end-to-end against test PG

**Fixture pattern:**
```python
@pytest_asyncio.fixture
async def session(async_engine):
    async with async_engine.connect() as conn:
        trans = await conn.begin()
        async_session = AsyncSession(bind=conn)
        yield async_session
        await trans.rollback()  # auto-cleanup
```

### Phase 6: Cleanup

**6.1 Remove after migration:**
- `DatabaseManager.run_migrations()` — replace with Alembic or initial DDL
- Separate scheduler session hack in `main.py:124-132` — no longer needed (session-per-op)
- `_get_db_session()` in admin routes — use shared sync session factory (v2: already fixed)
- `BaseRepository.commit()` / `rollback()` / `refresh()` — handled by async context manager
- `onupdate=datetime.utcnow` from all model columns — PG triggers handle this (v2)
- `trigger_scheduler.py:263` `replace(tzinfo=None)` — use tz-aware datetimes (v2)

**6.2 Add Alembic:**
- Init Alembic for future schema changes
- First migration = current PG schema (baseline)
- No more ad-hoc `run_migrations()`

---

## Summary: Changelist

| # | Change | Files | Effort | Priority |
|---|--------|-------|--------|----------|
| 1 | Async + sync engine factories | `database/engine.py` (new) | S | P0 |
| 2 | Schema changes (models.py) — drop columns, CHECK, JSONB, remove onupdate | `database/models.py` | M | P0 |
| 3 | Async repository rewrite + retry decorator | `database/repository.py` | L | P0 |
| 4 | Per-user async locks | `tools/locks.py` (new) | S | P0 |
| 5 | BotDeps: session_factory injection | `ai/deps.py` | S | P0 |
| 6 | Tools: await repo calls + user locks | `tools/mcp_tools.py` | M | P0 |
| 7 | HistoryManager async | `services/session_manager.py` | M | P0 |
| 8 | AgentService: async + user caching + atomic post-run batch | `services/agent_service.py` | M | P0 |
| 9 | Handlers: async repo calls | `bot/handlers.py` | S | P0 |
| 10 | Commands: async repo calls | `bot/commands.py` | S | P0 |
| 11 | main.py: single async engine, sync engine for admin | `main.py` | M | P0 |
| 12 | TriggerScheduler: async, timezone fix, idempotency | `services/trigger_scheduler.py` | M | P1 |
| 13 | Reflection: async + transaction wrap | `services/reflection_service.py` | M | P1 |
| 14 | Consolidation: async + batch fix + transaction wrap | `services/consolidation_service.py` | M | P1 |
| 15 | Admin: sync PG engine singleton | `admin/routes.py`, `admin/app.py` | S | P1 |
| 16 | Pre-migration validation script | `scripts/validate_pre_migration.py` (new) | S | P0 |
| 17 | Data migration script (all 8 tables) | `scripts/migrate_sqlite_to_pg.py` (new) | M | P0 |
| 18 | Docker compose + config (both URLs) | `docker-compose.yml`, `config.py` | S | P0 |
| 19 | Alembic init | `alembic/` (new) | S | P2 |
| 20 | Tests (pytest-asyncio, fixtures, smoke) | `tests/` (new) | M | P1 |
| 21 | Documentation update | `docs/database.md`, `docs/config.md`, `CLAUDE.md` | M | P1 |

**Total: 21 tasks** (was 18 in v1 — added: locks, pre-validation, tests).

---

## Known Limitations (v2)

| # | Limitation | Mitigation | Future Fix |
|---|-----------|------------|------------|
| 1 | Trigger fire not fully idempotent | `last_fire_attempt_at` for detection | Proper idempotency key per fire event |
| 2 | JSONB full read/write per message | OK at 1000 users (~8% CPU) | Append-only message table at 10K |
| 3 | Consolidation N+1 queries | Acceptable at 1000 users (~2s) | Batch query at 10K |
| 4 | No soft-delete for users | Admin uses `is_blocked`, not DELETE | Soft-delete flag if needed |
| 5 | Single-process architecture | In-process cache sufficient at 1000 | Redis + multiple instances at 10K |

---

## Risk Matrix (v2 — all blockers resolved)

| ID | Risk | Severity | Status (v2) |
|----|------|----------|-------------|
| ~~B1~~ | Incomplete migration script | ~~BLOCKER~~ | **RESOLVED** — full script for all 8 tables |
| ~~B2~~ | CHECK constraint on invalid data | ~~BLOCKER~~ | **RESOLVED** — pre-validation queries |
| ~~B3~~ | Timestamp timezone corruption | ~~BLOCKER~~ | **RESOLVED** — explicit UTC in `parse_ts()` |
| ~~B4~~ | SERIAL sequence conflicts | ~~BLOCKER~~ | **RESOLVED** — `setval()` for all 4 SERIAL tables |
| ~~B5~~ | No rollback plan | ~~BLOCKER~~ | **RESOLVED** — Phase 4.3 rollback procedure |
| H1 | Concurrent tool race | HIGH | **MITIGATED** — per-user asyncio.Lock |
| H2 | Non-atomic post-run writes | HIGH | **MITIGATED** — single transaction batch |
| H3 | Admin engine-per-request | HIGH | **MITIGATED** — singleton in create_app |
| H4 | No retry/timeout | HIGH | **MITIGATED** — tenacity + command_timeout |
| ~~H5~~ | Malformed JSONB migration | ~~HIGH~~ | **RESOLVED** — validate on insert + fallback |
| H6 | onupdate incompatibility | MEDIUM | **MITIGATED** — remove from models |
| H7 | No testing strategy | HIGH | **MITIGATED** — Phase 5.4 test plan |
| H8 | Trigger fire idempotency | MEDIUM | **MITIGATED** — `last_fire_attempt_at` tracking |
