# Scheduled Triggers

**Files:** `src/database/models.py` (ScheduledTrigger), `src/database/repository.py` (TriggerRepository), `src/tools/mcp_tools.py` (trigger tools), `src/utils/config.py` (trigger config)

## Overview

Scheduled triggers allow the bot to proactively send messages or perform actions at specified times. The agent creates triggers via MCP tools, and a scheduler fires them when due.

## Architecture

```
User asks "Remind me at 9am"
  → Agent calls create_trigger MCP tool
    → TriggerRepository.create_trigger() — stores in DB
      → Scheduler polls get_due_triggers() every N seconds
        → Fire: send_message (direct text) or agent_process (wake agent)
```

## Action Types

### `send_message`
Sends exact `action_payload` text at fire time. No LLM call, cheap. **Preferred for simple reminders.**

### `agent_process`
Wakes up the agent to think and respond using `action_payload` as prompt. Uses the **main agent** with **full conversation history** — the trigger runs as a continuation of the user's conversation. The agent sees all previous messages (including results of earlier trigger runs), enabling it to avoid repeating information. History is saved back after each run. Uses tools (web search, etc.), costs money. **Use when agent needs to actively do something** (e.g., "search for news on AI", "check weather and tell me").

## MCP Tools

### create_trigger
```
Args: name, action_type, action_payload, fire_at_iso, cron_expression
```

Validations:
- `action_type` must be `"send_message"` or `"agent_process"`
- `fire_at_iso` — UTC ISO 8601 datetime. Agent must convert user's local time to UTC.
- `cron_expression` — 5-field cron. Validated via `croniter`. Minimum interval enforced.
- Per-user limit: `config.trigger_max_per_user` (default 20)
- Cron minimum interval: `config.trigger_min_cron_interval_minutes` (default 30)

### list_triggers
No args. Returns all active triggers for the user with ID, name, type, next fire time, cron, fire count.

### cancel_trigger
```
Args: trigger_id: int
```
Deactivates trigger. Only works for triggers belonging to the calling user.

## Trigger Lifecycle

### One-shot (no cron)
1. Created with `fire_status="pending"`, `max_fires=1`
2. Scheduler picks up → sets `fire_status="firing"`
3. Action executed → `mark_fired()` → `is_active=False`

### Recurring (with cron)
1. Created with `cron_expression`, `max_fires=None` (unlimited)
2. Scheduler fires → `mark_fired(next_fire_at=computed)` → `fire_status` reset to `"pending"`
3. Repeats until cancelled or `max_fires` reached

## TriggerRepository

Key methods:
- `create_trigger(...)` — insert new trigger
- `get_due_triggers(now_utc)` — `is_active AND fire_status='pending' AND next_fire_at <= now`
- `set_fire_status(trigger, status)` — `"pending"`, `"firing"`, `"done"`
- `mark_fired(trigger, next_fire_at, error)` — update count, compute next fire, deactivate if done
- `recover_stale_firing()` — crash recovery: reset `"firing"` → `"pending"` on startup
- `cleanup_inactive(days=30)` — delete old inactive triggers

## Timezone

Triggers use UTC internally. The agent must convert user's local time to UTC before calling `create_trigger`. The `set_timezone` tool stores user's IANA timezone (e.g., "Europe/Moscow") in the `users.timezone` column.

If user's timezone is unknown, the agent should ask and use `set_timezone` before creating triggers.

## Configuration

| Setting | Default | Description |
|---|---|---|
| `TRIGGER_SCHEDULER_ENABLED` | `true` | Enable/disable scheduler |
| `TRIGGER_SCHEDULER_INTERVAL_SECONDS` | `30` | Poll interval |
| `TRIGGER_AGENT_MAX_TURNS` | `10` | Max turns for `agent_process` triggers |
| `TRIGGER_AGENT_MAX_BUDGET_USD` | `0.10` | Max cost per trigger fire |
| `TRIGGER_MAX_PER_USER` | `20` | Max active triggers per user |
| `TRIGGER_MIN_CRON_INTERVAL_MINUTES` | `5` | Min interval between cron fires |
| `TRIGGER_DAILY_BUDGET_USD` | `2.0` | Daily budget for all trigger fires |
| `TRIGGER_HISTORY_MESSAGES` | `30` | Recent messages loaded as context for `agent_process` |

## TriggerScheduler

**File:** `src/services/trigger_scheduler.py`

Background asyncio task that runs alongside Telegram polling in the same event loop. Checks for due triggers every N seconds (default 30) and executes them.

### Architecture

```
asyncio event loop
  ├── Telegram Polling (existing)
  └── TriggerScheduler (background task)
        every 30s → check DB → fire due triggers
```

The scheduler uses a **separate DB session** from the main handler to avoid SQLite lock contention. Both sessions point to the same SQLite file — SQLite serializes writes at the file level.

### Class

```python
TriggerScheduler(config, bot, agent, trigger_repo, user_repo, memory_repo, conversation_repo, note_repo, history_repo, history_manager)
```

### Lifecycle

- `start()` — recover stale triggers, cleanup old inactive, launch `_run_loop()` as `asyncio.Task`
- `stop()` — cancel the task gracefully
- Heartbeat logged every 100 cycles

### Firing Flow

1. `_check_and_fire()` — query `get_due_triggers(now_utc)`
2. For each due trigger: `_fire_trigger(trigger)`
   - Set `fire_status = "firing"` (crash protection)
   - Check user still allowed
   - Dispatch to `_fire_send_message()` or `_fire_agent_process()`
   - Compute next fire time (for recurring)
   - `mark_fired()` with next_fire_at

### `send_message` Firing

1. `send_formatted_message(bot, user_id, payload)` — uses shared utility from `src/utils/telegram.py`
2. Log to `conversations` table as `[Trigger: name] payload`
3. If user blocked bot → deactivate trigger

### `agent_process` Firing

1. Load user + memory from DB
2. Build system prompt via `build_system_prompt()` with trigger context injected (tells agent it's a proactive trigger, not a user message)
3. Load **full conversation history** via the shared `HistoryManager` — same history as regular messages, including results of previous trigger runs
4. Run `agent.run()` with `BotDeps` (including `history_manager`) and limited turns (`TRIGGER_AGENT_MAX_TURNS`)
5. Inject current time prefix (`[Current time: ...]`) + trigger's `action_payload` as the query
6. **Save updated history back** via `HistoryManager` — trigger messages become part of the conversation, enabling context continuity between runs
7. Collect response text → send to user via `send_formatted_message()`
8. Log to `conversations` table

The shared history enables triggers to maintain conversation context across runs. For example, a recurring "news every 30 min" trigger will see its own previous responses and avoid repeating the same news. The `HistoryManager` handles windowing (keeps last N messages) automatically. Falls back to read-only history if `history_manager` is not available.

### Crash Recovery

On startup, `recover_stale_firing()` finds triggers stuck in `"firing"` state (bot crashed mid-processing), logs a warning, and resets them to `"pending"`. They fire on the next scheduler cycle.

### Next Fire Computation

`_compute_next_fire(trigger)`:
- If no `cron_expression` → `None` (one-shot, deactivates)
- If user has timezone → compute next fire in user's local time via `croniter`, convert to UTC
- If no timezone → compute in UTC

## DB Session Isolation

The scheduler gets its own `DatabaseManager.get_session()` with its own set of repositories (`TriggerRepository`, `UserRepository`, `UserMemoryRepository`, `ConversationRepository`). This is wired in `main.py`:

```python
self._scheduler_session = self.db_manager.get_session()
scheduler_trigger_repo = TriggerRepository(self._scheduler_session)
# ... separate repos for user, memory, conversation
```

## Gotchas

- **All times UTC**: `next_fire_at` and `last_fired_at` are UTC. Agent must handle timezone conversion.
- **Cron interval enforcement**: Cron expressions with intervals < `TRIGGER_MIN_CRON_INTERVAL_MINUTES` are rejected
- **Crash recovery**: `recover_stale_firing()` resets triggers stuck in `"firing"` status after process crash
- **Per-user limit**: Creating triggers beyond `TRIGGER_MAX_PER_USER` returns error to agent
- **`send_message` vs `agent_process`**: Agent should prefer `send_message` for simple text reminders (cheaper)
- **Separate DB session**: Scheduler uses its own SQLAlchemy session to avoid contention with message handlers
- **Sequential processing**: Triggers fire one at a time within a cycle. If a trigger takes >30s, the next cycle starts late.
- **Shared history**: `agent_process` uses the main `HistoryManager` — trigger messages are saved back and become part of the conversation. This enables context continuity but means trigger output appears in user's history.
- **User blocked bot**: `Forbidden` exception deactivates the trigger (no retry)
