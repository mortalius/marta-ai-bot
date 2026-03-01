# 360 Review: PostgreSQL Migration Design Doc

> Status: complete
> Date: 2026-03-01
> Reviewed: `docs/designdocs/design_postgresql_migration.md`
> Focus: scalability to 1000+ users

---

## Executive Summary

Design doc качественный — точный анализ текущих проблем, правильный выбор async SQLAlchemy + asyncpg, грамотная schema оптимизация. Однако 360-review выявил **5 блокеров** (без которых миграция рискованна), **8 высокоприоритетных проблем** и **12 рекомендаций по улучшению**.

### Verdict: APPROVE WITH REQUIRED CHANGES

Архитектурный подход верный. Миграция необходима (shared session bug — data corruption risk today). Нужно закрыть блокеры до начала имплементации.

---

## BLOCKERS (must fix before implementation)

### B1. Migration script incomplete — 6 из 8 таблиц не реализованы
**Source:** risk-analyst, R6

Phase 4 migration script содержит код только для `users` и `conversations`. Остальные 6 таблиц — комментарий `# ...`. Каждая имеет уникальные edge cases: ENUM cast, JSONB validation, SERIAL sequence reset, DateTime→TIMESTAMPTZ с timezone.

**Action:** Дописать полный migration script для всех 8 таблиц с обработкой edge cases.

### B2. ENUM cast на невалидных данных → migration crash
**Source:** risk-analyst, R1

Колонки `message_role`, `action_type`, `fire_status` хранятся как unconstrained strings. Если в SQLite есть хоть одна строка с невалидным значением (пустая строка, legacy, corrupted write), INSERT в PostgreSQL ENUM упадёт.

**Action:** Добавить pre-migration validation queries:
```sql
SELECT DISTINCT message_role FROM conversations WHERE message_role NOT IN ('user','assistant');
SELECT DISTINCT action_type FROM scheduled_triggers WHERE action_type NOT IN ('send_message','agent_process');
SELECT DISTINCT fire_status FROM scheduled_triggers WHERE fire_status NOT IN ('pending','firing','done');
```

### B3. DateTime → TIMESTAMPTZ без explicit timezone → silent data corruption
**Source:** risk-analyst, R3

Все текущие timestamps — naive UTC (`datetime.utcnow()`). Migration script передаёт raw SQLite text в asyncpg. Если server timezone не UTC, все timestamps сдвигаются. Плюс `trigger_scheduler.py:263` делает `replace(tzinfo=None)` — после миграции сломается.

**Action:** Explicit UTC attach при парсинге:
```python
from datetime import timezone
dt = datetime.fromisoformat(ts_str).replace(tzinfo=timezone.utc)
```

### B4. SERIAL sequences не сброшены → PK conflicts
**Source:** risk-analyst, R4

Script сбрасывает только `conversations_id_seq`. Таблицы `scheduled_triggers`, `user_notes`, `user_episodes` тоже используют SERIAL — после импорта первый INSERT даст `id=1` → PRIMARY KEY conflict.

**Action:** `setval()` для ВСЕХ таблиц с SERIAL:
```sql
SELECT setval('scheduled_triggers_id_seq', (SELECT COALESCE(MAX(id),0) FROM scheduled_triggers));
SELECT setval('user_notes_id_seq', (SELECT COALESCE(MAX(id),0) FROM user_notes));
SELECT setval('user_episodes_id_seq', (SELECT COALESCE(MAX(id),0) FROM user_episodes));
```

### B5. Нет rollback плана
**Source:** risk-analyst, R5

Design doc не содержит rollback strategy. При неудаче на любом этапе — нет документированной процедуры восстановления.

**Action:** Добавить в design doc:
- Phase 0: SQLite backup before any migration
- Rollback triggers (ENUM error, count mismatch, integrity check fail)
- Rollback procedure (drop PG database, retry from backup)
- Post-cutover rollback (revert DATABASE_URL to SQLite backup)

---

## HIGH PRIORITY ISSUES

### H1. Concurrent tool calls — race condition на memory operations
**Source:** arch-reviewer, #7

pydantic-ai может выполнять tool calls параллельно (`asyncio.gather`). Два concurrent calls для одного user (e.g., `get_memory()` + `remember_fact()`) с session-per-operation открывают отдельные sessions → race на read/write memory.

**Recommendation:** Per-user `asyncio.Lock` для memory-mutating tools (~10 строк кода):
```python
_user_locks: dict[int, asyncio.Lock] = {}
def get_user_lock(user_id: int) -> asyncio.Lock:
    if user_id not in _user_locks:
        _user_locks[user_id] = asyncio.Lock()
    return _user_locks[user_id]
```

### H2. Post-run writes в agent_service не атомарны
**Source:** arch-reviewer, #3B

```python
add_message(user_msg)        # commit 1
add_message(assistant_msg)   # commit 2
update_user_activity()       # commit 3
```
Если commit 2 упадёт — user message сохранён, assistant потерян, total_messages не обновлён.

**Recommendation:** Wrap в одну транзакцию. Batch INSERT conversations + atomic UPDATE user activity.

### H3. Admin routes создают новый engine на каждый request
**Source:** arch-reviewer, #5C

`admin/routes.py:_get_db_session()` вызывает `create_engine()` на каждый запрос → нет connection pooling, leaks connections, исчерпает `max_connections`.

**Recommendation:** Создать sync engine один раз в `create_app()`, хранить в `app.config`.

### H4. Нет retry/timeout для DB operations
**Source:** arch-reviewer, #4

Никакой обработки: connection failure, query timeout, deadlock. В production под нагрузкой это приведёт к необработанным ошибкам.

**Recommendation:**
- `command_timeout=10` на engine
- retry с exponential backoff для transient errors (`TooManyConnectionsError`, `DeadlockDetectedError`)
- Circuit breaker для полного DB outage

### H5. JSONB validation pre-migration
**Source:** risk-analyst, R2

Если `messages_json` содержит malformed JSON (truncated write при crash), cast в JSONB упадёт.

**Recommendation:** Pre-migration check:
```python
for row in sqlite.execute("SELECT user_id, messages_json FROM agent_message_history"):
    try: json.loads(row[1])
    except: print(f"CORRUPT: user_id={row[0]}")
```

### H6. `onupdate=datetime.utcnow` incompatible с async pattern
**Source:** risk-analyst, R8

SQLAlchemy `onupdate` — Python-side callback. С session-per-operation и PG server triggers (`update_updated_at()`) — двойное поведение. Нужно удалить `onupdate` из моделей, полагаясь только на PG trigger.

### H7. No testing strategy
**Source:** arch-reviewer, #8; risk-analyst, R10

Нет упоминания integration tests, staging environment, pytest-asyncio setup.

**Minimum viable plan:**
1. `pytest-asyncio` + test PG instance (Docker)
2. Transaction rollback fixtures для изоляции тестов
3. Migration dry-run на копии prod SQLite
4. Smoke tests для всех 8 repository methods

### H8. Trigger fire sequence — idempotency risk
**Source:** arch-reviewer, #3A

`set_fire_status("firing")` → Telegram API call → `mark_fired()`. Crash после отправки сообщения но до `mark_fired()` → recovery отправит сообщение повторно. Нет idempotency tracking.

**Recommendation:** Документировать как known limitation. Добавить `last_fire_attempt_at` для detection of already-sent messages при recovery.

---

## SCALABILITY ANALYSIS (1000 users)

### Connection Pool: ADEQUATE

| Metric | Value |
|--------|-------|
| Pool config | `pool_size=10, max_overflow=20` (30 max) |
| DB time per message | ~12ms (4 ops × 3ms) |
| Peak throughput (1000 users, 1 msg/min) | 16.7 msg/sec |
| Avg connections in use | ~0.2 |
| Burst connections | 5-10 |
| **Verdict** | Pool sufficient up to ~5000 users |

### Write Throughput: NO BOTTLENECK

| Operation | Rate at 1000 users | PG capacity |
|-----------|-------------------|-------------|
| Conversation INSERTs | 33/sec | 10K-50K/sec |
| History JSONB writes | 16.7/sec × 150KB = 2.5MB/sec | 100-500MB/sec |
| Trigger polls | 1/sec | trivial |
| **Verdict** | 1-2 orders of magnitude headroom |

### JSONB Serialization: OK at 1000, bottleneck at 10K

| Scale | CPU cost (ser/de) | Status |
|-------|-------------------|--------|
| 1000 users | ~8% of one core | OK |
| 10K users | ~80% of one core | Bottleneck |
| **Future fix** | Append-only message table instead of blob | Not needed for 1000 |

### Consolidation: NEEDS BATCH FIX at 10K

| Scale | Current pattern | Fix |
|-------|----------------|-----|
| 1000 users | 1000 sequential `get_old_episodes()` = 2s | Acceptable |
| 10K users | 10K sequential queries = 20s+ | Single batch query |

### Caching: IN-PROCESS SUFFICIENT

- Redis NOT needed at 1000 users (single-process architecture)
- HistoryManager._cache handles expensive 150KB history reads
- User object cache (30s TTL, dict-based) eliminates 3-4 duplicate `get_user()` calls per message
- Redis becomes relevant only at horizontal scaling (multiple bot instances)

---

## SCHEMA RECOMMENDATIONS

### ENUM vs CHECK — Recommend CHECK constraints

ENUMs в PostgreSQL сложно изменять (`ALTER TYPE ... ADD VALUE` — нет `REMOVE VALUE`). Для small enums с вероятностью изменений рекомендуем CHECK constraints:

```sql
-- Instead of ENUM:
message_role VARCHAR(20) NOT NULL CHECK (message_role IN ('user', 'assistant'))
action_type VARCHAR(50) NOT NULL CHECK (action_type IN ('send_message', 'agent_process'))
fire_status VARCHAR(20) NOT NULL DEFAULT 'pending' CHECK (fire_status IN ('pending', 'firing', 'done'))
```

Это упрощает: добавление нового значения = один `ALTER TABLE ... DROP CONSTRAINT ... ADD CONSTRAINT`, без миграции типа.

### ON DELETE CASCADE — verify safety

CASCADE на `users → conversations/memory/triggers/notes/episodes/history` корректен — удаление user должно удалять все данные. Но:

- Нет soft-delete. `DELETE FROM users` удаляет необратимо. Admin dashboard должен использовать `is_blocked=true`, не DELETE.
- CASCADE может быть неожиданно медленным при удалении user с 10K+ conversations. Добавить `ON DELETE CASCADE` + retention policy (pg_cron) для cleanup.

### Missing: conversations retention policy

Если reflection отключён или сломан — conversations растёт бесконечно. Нужен server-side safety net:

```sql
-- pg_cron job (or application-level fallback):
DELETE FROM conversations WHERE timestamp < NOW() - INTERVAL '30 days';
```

### Missing: `user_notes` case-sensitivity edge case

Если в SQLite есть заметки "Shopping" и "shopping" для одного user — CITEXT UNIQUE index отвергнет дубликат при import. Pre-migration check:

```sql
SELECT user_id, LOWER(title), COUNT(*) FROM user_notes GROUP BY 1, 2 HAVING COUNT(*) > 1;
```

---

## MIGRATION ORDER — CORRECTED

Design doc предлагает 18 шагов sequential. Ряд шагов можно параллелить:

```
Phase A (sequential — foundation):
  1. database/engine.py (async engine + factory)
  2. database/models.py (schema changes)
  3. database/repository.py (async rewrite) ← LARGEST TASK

Phase B (parallel — consumers of async repo):
  ├── 4. ai/deps.py + 5. tools/mcp_tools.py
  ├── 6. session_manager.py + 7. agent_service.py
  ├── 8. handlers.py + 9. commands.py
  ├── 11. trigger_scheduler.py
  ├── 12. reflection_service.py + 13. consolidation_service.py
  └── 14. admin/routes.py (independent, sync engine)

Phase C (sequential — integration):
  10. main.py (wiring)
  15. Migration script
  16. Docker + config

Phase D (post-migration):
  17. Alembic init
  18. Documentation
```

---

## DESIGN DOC GAPS — ADDITIONS NEEDED

| # | Gap | Section to add |
|---|-----|---------------|
| 1 | Rollback strategy | Phase 4.3 |
| 2 | Pre-migration data validation queries | Phase 4.0 |
| 3 | Post-migration integrity checks (beyond row counts) | Phase 4.4 |
| 4 | Testing strategy (pytest-asyncio, fixtures) | Phase 5.3 |
| 5 | Error handling (retry, timeout, circuit breaker) | Phase 2.3 |
| 6 | Per-user async locks for concurrent tools | Phase 2.4 |
| 7 | Admin engine-per-request fix | Phase 5.3 note |
| 8 | ENUM → CHECK constraint recommendation | Phase 1 schema DDL |
| 9 | Downtime procedure (exact steps) | Phase 4.5 |
| 10 | `psycopg2` dependency for admin sync engine | Phase 0 |
| 11 | `trigger_scheduler.py:263` timezone fix | Phase 3.2 |
| 12 | Idempotency handling for trigger fire sequence | Phase 3 note |

---

## FINAL RISK MATRIX (consolidated)

| ID | Risk | Likelihood | Impact | Severity | Status |
|----|------|-----------|--------|----------|--------|
| B1 | Incomplete migration script | Certain | High | **BLOCKER** | Must fix |
| B2 | ENUM cast on invalid data | Medium | High | **BLOCKER** | Pre-validation needed |
| B3 | Timestamp timezone corruption | Medium | High | **BLOCKER** | Explicit UTC attach |
| B4 | SERIAL sequence conflicts | Certain | High | **BLOCKER** | setval() all tables |
| B5 | No rollback plan | N/A | High | **BLOCKER** | Document rollback |
| H1 | Concurrent tool race on memory | Low | High | HIGH | Per-user lock |
| H2 | Non-atomic post-run writes | Medium | Medium | HIGH | Transaction wrap |
| H3 | Admin engine-per-request | High | Medium | HIGH | Fix in create_app |
| H4 | No retry/timeout | Medium | High | HIGH | Add tenacity |
| H5 | Malformed JSONB migration | Low | High | HIGH | Pre-check |
| H6 | onupdate incompatibility | High | Low | MEDIUM | Remove from models |
| H7 | No testing strategy | N/A | High | HIGH | Add test plan |
| H8 | Trigger fire idempotency | Low | Medium | MEDIUM | Document + track |

---

*Generated by 4-agent team: schema-analyst, perf-engineer, risk-analyst, arch-reviewer*
