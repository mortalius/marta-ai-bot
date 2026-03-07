# Calendar System (Events, Reminders, Tasks)

**Files:** `src/database/models.py` (Event, ScheduledTrigger), `src/database/repository.py` (EventRepository, TriggerRepository), `src/tools/mcp_tools.py` (calendar tools), `src/utils/config.py` (trigger config)

## Overview

The calendar system lets the bot manage three types of time-based entities: **events** (calendar entries), **reminders** (one-shot or recurring message deliveries), and **tasks** (scheduled agent actions). The agent creates these via tools; a background scheduler fires reminders and tasks when due.

## Terminology

- **Event** — a calendar entry with a title, start/end time, and optional description/location. Stored in the `events` table. Not automatically fired — purely informational.
- **Trigger** — any scheduled action (generic term)
- **Reminder** — trigger subtype: delivers a fixed message as-is at fire time. No LLM call, cheap. DB `action_type = "send_message"`
- **Task** — trigger subtype: wakes up the agent with an instruction. Full LLM call with tool access. DB `action_type = "agent_process"`

## Architecture

```
User asks "Remind me at 9am"
  → Agent calls create_reminder tool
    → TriggerRepository.create_trigger() — stores in DB
      → Scheduler polls get_due_triggers() every N seconds
        → Fire: reminder (direct text) or task (wake agent)

User asks "Add meeting to calendar"
  → Agent calls create_event tool
    → EventRepository.create_event() — stores in DB
      → Visible in webapp Calendar tab and via list_events tool
```

## Events

Events are calendar entries without automatic firing. They store structured time data (start/end, all-day flag, location) and can optionally be linked to a reminder or task via `scheduled_triggers.event_id`.

## Trigger Types

### Reminder (`send_message`)
Sends exact message text at fire time. No LLM call, cheap. **Preferred for simple reminders, notifications, greetings.**

### Task (`agent_process`)
Wakes up the agent to think and respond using the instruction as prompt. Uses the **main agent** with **full conversation history** — the trigger runs as a continuation of the user's conversation. The agent sees all previous messages (including results of earlier trigger runs), enabling it to avoid repeating information. History is saved back after each run. Uses tools (web search, etc.), costs money. **Use when agent needs to actively do something** (e.g., "search for news on AI", "check weather and tell me").

## Agent Tools

### create_event
```
Args: title, start_at_iso, end_at_iso="", all_day=False, location="", description=""
```
Creates a calendar event. Returns event ID.

### list_events
```
Args: days_ahead: int = 7, days_behind: int = 0
```
Lists user's calendar events — upcoming and optionally past (max 90 days each direction).

### update_event
```
Args: event_id: int, title="", start_at_iso="", end_at_iso="", location="", description=""
```
Updates an existing event. Only provided fields are updated.

### delete_event
```
Args: event_id: int
```
Deletes a calendar event by ID.

### create_reminder
```
Args: name, message, fire_at_iso, cron_expression="", event_id=0
```
Creates a reminder (`action_type = "send_message"`). Optional `event_id` links to a calendar event.

### create_task
```
Args: name, instruction, fire_at_iso, cron_expression
```
Creates a task trigger (`action_type = "agent_process"`).

### Common validations (create_reminder and create_task):
- `fire_at_iso` — UTC ISO 8601 datetime. Agent must convert user's local time to UTC.
- `cron_expression` — 5-field cron. Validated via `croniter`. Minimum interval enforced.
- Per-user limit: `config.trigger_max_per_user` (default 20)
- Cron minimum interval: `config.trigger_min_cron_interval_minutes` (default 5)

### list_schedule
No args. Returns all active reminders and tasks for the user with ID, name, type, next fire time, cron, fire count.

### cancel_reminder
```
Args: trigger_id: int
```
Deactivates a reminder or task. Only works for triggers belonging to the calling user.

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
- `update_trigger_event(trigger_id, user_id, event_id)` — link trigger to a calendar event
- `recover_stale_firing()` — crash recovery: reset `"firing"` → `"pending"` on startup
- `cleanup_inactive_triggers(days=30)` — delete old inactive triggers

## Timezone

Triggers and events use UTC internally. The agent must convert user's local time to UTC before creating events or reminders. The `set_timezone` tool stores user's IANA timezone (e.g., "Europe/Moscow") in the `users.timezone` column.

If user's timezone is unknown, the agent should ask and use `set_timezone` before creating calendar items.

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

The scheduler shares the same PostgreSQL database via a shared `session_factory`. All repositories use the session-per-operation pattern.

### Class

```python
TriggerScheduler(config, bot, agent, trigger_repo, user_repo, memory_repo, conversation_repo,
                 note_repo=None, history_repo=None, history_manager=None,
                 narrative_repo=None, episode_repo=None, session_factory=None)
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

`_compute_next_fire(trigger)` → delegates to shared `_compute_next_fire_from_cron()`:
- If no `cron_expression` → `None` (one-shot, deactivates)
- If user has timezone → compute next fire in user's local time via `croniter`, convert to UTC
- If no timezone → compute in UTC

**Creation flow:**
- One-shot: `fire_at_iso` (UTC) required, `cron_expression` empty
- Recurring: `cron_expression` required, `fire_at_iso` ignored — `next_fire_at` computed from cron via `_compute_next_fire_from_cron()`

## Gotchas

- **`next_fire_at` is UTC**: Stored as TIMESTAMPTZ in UTC. Agent converts `fire_at_iso` to UTC.
- **Cron is in user's LOCAL timezone**: `cron_expression` hours are interpreted in the user's timezone (not UTC). `_compute_next_fire` and `_validate_and_create_trigger` both use user timezone for croniter. Do NOT convert cron hours to UTC.
- **Cron interval enforcement**: Cron expressions with intervals < `TRIGGER_MIN_CRON_INTERVAL_MINUTES` are rejected
- **Crash recovery**: `recover_stale_firing()` resets triggers stuck in `"firing"` status after process crash
- **Per-user limit**: Creating triggers beyond `TRIGGER_MAX_PER_USER` returns error to agent
- **Reminder vs Task**: Agent should prefer `create_reminder` for simple text (cheaper) and `create_task` only when tools/thinking are needed
- **Session-per-op**: Scheduler repositories use the same session factory as the main handler; each method creates its own session
- **Sequential processing**: Triggers fire one at a time within a cycle. If a trigger takes >30s, the next cycle starts late.
- **Shared history**: `agent_process` uses the main `HistoryManager` — trigger messages are saved back and become part of the conversation. This enables context continuity but means trigger output appears in user's history.
- **User blocked bot**: `Forbidden` exception deactivates the trigger (no retry)
- **Send failure retries**: If message delivery fails (network error, Telegram API issue), the action method raises `RuntimeError` which propagates to `_check_and_fire`. The error is recorded via `mark_fired(error=...)`. For recurring triggers this computes `next_fire_at` — the trigger gets another chance on the next cron cycle. For one-shot triggers, `mark_fired` deactivates them (no `next_fire_at`). Action methods never mutate `trigger.is_active` directly.
