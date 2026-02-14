# Design Doc: Proactive Trigger System

> **Status**: Draft
> **Date**: 2026-02-14
> **Related spec**: None

---

## 1. Problem Statement

Marta is currently **purely reactive** — she only responds when a user sends a Telegram message. The entire message flow (`handlers.py:66` → `message_buffer` → `agent_service.process_message()` → `_send_response_with_images()`) is initiated exclusively by incoming `Update` objects from Telegram polling.

This means Marta **cannot**:
- Send reminders ("напомни в 18:00 купить молоко")
- Deliver scheduled briefings (daily morning weather + tasks)
- Follow up on conversations ("как прошла встреча?")
- Execute background tasks on a schedule (periodic web checks, etc.)

Users expect a personal assistant to be **proactive** — to reach out at the right time without being asked. Without this capability, Marta is fundamentally limited compared to even a simple phone alarm.

This is the first step toward a broader trigger system. Starting with time-based triggers lays the foundation for future event-based (webhooks), condition-based (price monitors), and internal-state triggers (user inactivity checks).

---

## 2. Current Architecture Analysis

### Relevant Flow (as-is)

```
asyncio.run(main())                               ← single event loop
  └─ TelegramAIBot.initialize()
       ├─ DatabaseManager → session
       │   └─ UserRepo, ConversationRepo, MemoryRepo
       ├─ SessionManager(config, user_repo, memory_repo)
       ├─ AgentService(config, session_manager, conversation_repo, user_repo)
       ├─ Application.builder().token().build()
       ├─ CommandHandler + MessageHandler registered
       └─ application.start() → start_polling()
            └─ shutdown_event.wait()              ← blocks here

  Message path (only way to send to user):
  Telegram Update → handle_message() → MessageBuffer → process_buffered()
    → agent_service.process_message()
      → session_manager.get_or_create_client() → client.query() → receive_response()
    → _send_response_with_images()
      → update.message.reply_text()               ← requires Update object
```

**Critical finding**: All message sending uses `update.message.reply_text()` which requires an incoming Update. However, `application.bot.send_message(chat_id=user_id, text=...)` can send proactively from **any** async context in the event loop — this is the key enabler.

### Key Files Involved

| File | Role | Relevance |
|------|------|-----------|
| `src/main.py` | Entry point, DI wiring, lifecycle | Add TriggerRepository, TriggerScheduler, `/triggers` command |
| `src/database/models.py` | SQLAlchemy ORM (3 tables) | Add `ScheduledTrigger` model, `timezone` to `User` |
| `src/database/repository.py` | Repository pattern (3 repos) | Add `TriggerRepository`, migration call |
| `src/tools/mcp_tools.py` | MCP tools factory (closure) | Add 4 trigger tools, update factory signature |
| `src/services/session_manager.py` | Per-user `ClaudeSDKClient` | Pass `trigger_repo`, add tools to `allowed_tools`, inject timezone |
| `src/services/agent_service.py` | Message orchestrator | **No changes** — triggers bypass this entirely |
| `src/ai/prompts.py` | System prompt constant | Add trigger tool instructions |
| `src/bot/commands.py` | Bot commands | Add `/triggers`, update `/help` |
| `src/utils/config.py` | Config dataclass | Add 7 scheduler/limit config fields |
| `src/utils/formatter.py` | Markdown → Telegram HTML | Used by `src/utils/telegram.py` (no changes) |
| `src/utils/telegram.py` | Shared message sending | **NEW** — `send_formatted_message()` extracted from handlers.py |
| `src/bot/handlers.py` | Message handlers | Reused as reference for send pattern |

### Relevant Code Patterns

**MCP tool closure pattern** — tools capture `user_id` from factory scope:

```python
# From src/tools/mcp_tools.py:11-16
def create_bot_mcp_server(
    user_id: int,
    memory_repo: Any,
    tavily_api_key: Optional[str] = None,
    web_fetch_max_length: int = 5000,
):
```

**Tool registration in `allowed_tools`**:

```python
# From src/services/session_manager.py:103-113
allowed_tools = [
    "mcp__telegram-bot-tools__remember_fact",
    "mcp__telegram-bot-tools__get_memory",
    # ...
]
if self.config.tavily_api_key:
    allowed_tools.append("mcp__telegram-bot-tools__web_search")
```

**System prompt assembly** with dynamic parts:

```python
# From src/services/session_manager.py:40-76
def _build_system_prompt(self, user_id, username, first_name):
    parts = [CONVERSATION_SYSTEM_PROMPT]
    parts.append(f"\nCurrent Date and Time (UTC): {now}")
    # ... user info, memory facts ...
    return "\n".join(parts)
```

**ConversationRepository.add_message()** signature:

```python
# From src/database/repository.py:318-325
def add_message(self, user_id, username, message_role, message_content, tokens_used=0):
```

**Response formatting + sending** (reusable pattern from handlers.py):

```python
# From src/bot/handlers.py:297-322
async def _send_response_with_images(self, response_text, update, context):
    cleaned_text, images = extract_image_markers(response_text)
    if cleaned_text.strip():
        formatted = markdown_to_telegram_html(cleaned_text)
        for chunk in split_html_message(formatted):
            try:
                await update.message.reply_text(chunk, parse_mode="HTML")
            except (BadRequest, Exception):
                # fallback to plain text
```

**Migration pattern** from existing `migrations/005_insights_to_memory.py`:

```python
# From migrations/005_insights_to_memory.py:7-28
def migrate(database_url: str):
    engine = create_engine(database_url)
    with engine.connect() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS ..."))
        conn.commit()
    # ALTER TABLE with try/except for idempotency
    with engine.connect() as conn:
        try:
            conn.execute(text("ALTER TABLE users ADD COLUMN ..."))
            conn.commit()
        except Exception:
            pass
```

---

## 3. Proposed Solution

### Approach

Introduce a **background asyncio task** (`TriggerScheduler`) that runs alongside Telegram polling in the same event loop. Every 30 seconds it queries the DB for due triggers and executes them. Triggers support two action types:

- **`send_message`**: directly sends pre-composed text to the user via `bot.send_message()` — cheap, instant, no LLM call
- **`agent_process`**: creates an **ephemeral** `ClaudeSDKClient` session with limited turns/budget, feeds it the trigger prompt + user memory, lets the agent decide what to do (use tools, compose a contextual message, or do nothing)

Triggers are created by the agent during normal conversation via MCP tools (`create_trigger`, `list_triggers`, `cancel_trigger`). Recurrence uses standard cron expressions parsed by the `croniter` library. Timezone is stored per-user and the agent converts local times to UTC when creating triggers.

### Concept Diagram

```
┌─────────────────────────────────────────────────────┐
│                 asyncio event loop                  │
│                                                     │
│  ┌──────────────┐       ┌──────────────────────┐    │
│  │  Telegram     │       │  TriggerScheduler    │    │
│  │  Polling      │       │  (background task)   │    │
│  │              │       │                      │    │
│  │  Update ──┐  │       │  every 30s:          │    │
│  │           │  │       │    check DB ──┐      │    │
│  │           ▼  │       │              ▼      │    │
│  │  handle_msg  │       │  due triggers?      │    │
│  │     │        │       │    ├─ send_message   │    │
│  │     ▼        │       │    │   → bot.send()  │    │
│  │  agent svc   │       │    └─ agent_process  │    │
│  │     │        │       │        → ephemeral   │    │
│  │     ▼        │       │          SDK client  │    │
│  │  reply_text  │       │        → bot.send()  │    │
│  └──────────────┘       └──────────────────────┘    │
│                                                     │
│  ┌──────────────────────────────────────────────┐   │
│  │        Shared: Bot object                    │   │
│  │    Separate DB sessions per component        │   │
│  └──────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────┘

MCP Tools (during conversation):
  User: "напомни в 18:00 купить молоко"
    → Agent calls create_trigger(name="Купить молоко",
        action_type="send_message",
        fire_at_iso="2026-02-14T15:00:00",  ← UTC
        action_payload="Напоминаю — ты хотел купить молоко!")
    → Stored in scheduled_triggers table
    → TriggerScheduler picks it up at 15:00 UTC → sends message
```

### Alternatives Considered

| Approach | Pros | Cons | Verdict |
|----------|------|------|---------|
| asyncio background task (chosen) | Simple, no new deps, shares event loop | Must not block loop | **Selected** — minimal complexity, fits existing architecture |
| APScheduler library | Feature-rich, job persistence, timezone support built-in | Heavy dependency, own event loop management | Rejected — overkill for MVP, `croniter` + `asyncio.sleep` achieves same result |
| Separate worker process | Full isolation, can't block bot | IPC complexity, double DB sessions, deployment overhead | Rejected — unnecessary for expected trigger volume |

### Key Design Decisions

- **Ephemeral sessions for agent_process**: Create a new `ClaudeSDKClient` per trigger fire (NOT reuse the user's main session). Prevents race conditions when user is chatting simultaneously. Limited to 5 turns / $0.10 budget per fire.
- **Cron for recurrence**: Standard 5-field cron expressions (`croniter` library). The LLM naturally converts "каждый будний день в 9" → `0 9 * * 1-5`. More expressive than simple "daily/weekly" enums.
- **Always store UTC**: `next_fire_at` is always UTC in DB. Timezone conversion happens at creation (agent converts) and at recurrence computation (scheduler uses user's timezone with `croniter`).
- **Trigger tools always available**: Unlike `web_search` (conditional on API key), trigger tools are always registered — scheduling is a core capability.

---

## 4. Implementation Plan

### Step 1: Database Model + Migration

**File(s)**: `src/database/models.py` (MODIFY), `migrations/006_add_triggers_and_timezone.py` (NEW)

Add `timezone` column to `User` and create `ScheduledTrigger` model.

```python
# Add to src/database/models.py — User class, after agent_session_id (line 41):
    timezone = Column(String(50), nullable=True)  # IANA tz, e.g. "Europe/Moscow"


# Add new model after UserMemory class:
class ScheduledTrigger(Base):
    """Scheduled trigger for proactive bot actions."""
    __tablename__ = "scheduled_triggers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    action_type = Column(String(50), nullable=False)  # "send_message" | "agent_process"
    action_payload = Column(Text, nullable=False)
    cron_expression = Column(String(255), nullable=True)  # NULL = one-shot
    next_fire_at = Column(DateTime, nullable=False, index=True)  # UTC
    fire_status = Column(String(20), default="pending", nullable=False)  # "pending" | "firing" | "done"
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    last_fired_at = Column(DateTime, nullable=True)
    fire_count = Column(Integer, default=0, nullable=False)
    last_error = Column(Text, nullable=True)
    max_fires = Column(Integer, nullable=True)  # NULL = unlimited (recurring)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    user = relationship("User", backref="triggers")

    __table_args__ = (
        Index("idx_trigger_active_fire", "is_active", "next_fire_at"),
        Index("idx_trigger_user_active", "user_id", "is_active"),
    )
```

Migration following existing pattern (`migrations/005_insights_to_memory.py`):

```python
# migrations/006_add_triggers_and_timezone.py
"""Migration 006: Add scheduled_triggers table and timezone to users."""
from sqlalchemy import create_engine, text

def migrate(database_url: str):
    engine = create_engine(database_url)

    with engine.connect() as conn:
        try:
            conn.execute(text("ALTER TABLE users ADD COLUMN timezone VARCHAR(50)"))
            conn.commit()
        except Exception:
            pass  # Column already exists

    with engine.connect() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS scheduled_triggers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(user_id),
                name VARCHAR(255) NOT NULL,
                action_type VARCHAR(50) NOT NULL,
                action_payload TEXT NOT NULL,
                cron_expression VARCHAR(255),
                next_fire_at DATETIME NOT NULL,
                fire_status VARCHAR(20) NOT NULL DEFAULT 'pending',
                is_active BOOLEAN NOT NULL DEFAULT 1,
                last_fired_at DATETIME,
                fire_count INTEGER NOT NULL DEFAULT 0,
                last_error TEXT,
                max_fires INTEGER,
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_trigger_active_fire ON scheduled_triggers(is_active, next_fire_at)"
        ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_trigger_user_active ON scheduled_triggers(user_id, is_active)"
        ))
        conn.commit()

if __name__ == "__main__":
    import sys
    db_url = sys.argv[1] if len(sys.argv) > 1 else "sqlite:///data/bot_database.db"
    migrate(db_url)
```

### Step 2: TriggerRepository

**File(s)**: `src/database/repository.py` (MODIFY)

Add `TriggerRepository` following existing `BaseRepository` pattern, and call migration from `run_migrations()`.

```python
# Add import at top of repository.py (line 15):
from .models import Base, User, Conversation, UserMemory, ScheduledTrigger

# Replace run_migrations() no-op (line 45-47):
def run_migrations(self):
    """Run ad-hoc schema migrations for SQLite."""
    from sqlalchemy import text
    try:
        with self.engine.connect() as conn:
            try:
                conn.execute(text("ALTER TABLE users ADD COLUMN timezone VARCHAR(50)"))
                conn.commit()
            except Exception:
                pass
        with self.engine.connect() as conn:
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS scheduled_triggers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(user_id),
                    name VARCHAR(255) NOT NULL,
                    action_type VARCHAR(50) NOT NULL,
                    action_payload TEXT NOT NULL,
                    cron_expression VARCHAR(255),
                    next_fire_at DATETIME NOT NULL,
                    fire_status VARCHAR(20) NOT NULL DEFAULT 'pending',
                    is_active BOOLEAN NOT NULL DEFAULT 1,
                    last_fired_at DATETIME,
                    fire_count INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    max_fires INTEGER,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """))
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS idx_trigger_active_fire ON scheduled_triggers(is_active, next_fire_at)"
            ))
            conn.execute(text(
                "CREATE INDEX IF NOT EXISTS idx_trigger_user_active ON scheduled_triggers(user_id, is_active)"
            ))
            conn.commit()
        logger.info("Migrations applied successfully")
    except Exception as e:
        logger.error(f"Migration error: {e}")

# Add new class after UserMemoryRepository:
class TriggerRepository(BaseRepository):
    """Repository for ScheduledTrigger operations."""

    def create_trigger(
        self, user_id: int, name: str, action_type: str,
        action_payload: str, next_fire_at: datetime,
        cron_expression: Optional[str] = None, max_fires: Optional[int] = None,
    ) -> ScheduledTrigger:
        trigger = ScheduledTrigger(
            user_id=user_id, name=name, action_type=action_type,
            action_payload=action_payload, next_fire_at=next_fire_at,
            cron_expression=cron_expression, is_active=True,
            max_fires=max_fires if cron_expression else 1,
        )
        self.session.add(trigger)
        self.commit()
        return trigger

    def get_due_triggers(self, now_utc: datetime) -> List[ScheduledTrigger]:
        return (
            self.session.query(ScheduledTrigger)
            .filter(
                ScheduledTrigger.is_active == True,
                ScheduledTrigger.next_fire_at <= now_utc,
                ScheduledTrigger.fire_status == "pending",
            )
            .order_by(ScheduledTrigger.next_fire_at).all()
        )

    def set_fire_status(self, trigger: ScheduledTrigger, status: str) -> None:
        """Set fire_status to 'pending', 'firing', or 'done'."""
        trigger.fire_status = status
        self.commit()

    def get_user_triggers(self, user_id: int, active_only: bool = True) -> List[ScheduledTrigger]:
        query = self.session.query(ScheduledTrigger).filter(ScheduledTrigger.user_id == user_id)
        if active_only:
            query = query.filter(ScheduledTrigger.is_active == True)
        return query.order_by(ScheduledTrigger.next_fire_at).all()

    def cancel_trigger(self, trigger_id: int, user_id: int) -> bool:
        trigger = (
            self.session.query(ScheduledTrigger)
            .filter(ScheduledTrigger.id == trigger_id, ScheduledTrigger.user_id == user_id,
                    ScheduledTrigger.is_active == True)
            .first()
        )
        if not trigger:
            return False
        trigger.is_active = False
        self.commit()
        return True

    def mark_fired(self, trigger: ScheduledTrigger, next_fire_at: Optional[datetime] = None,
                   error: Optional[str] = None) -> None:
        trigger.fire_count += 1
        trigger.last_fired_at = datetime.utcnow()
        trigger.last_error = error
        trigger.fire_status = "done"
        if error:
            self.commit()
            return
        if trigger.max_fires and trigger.fire_count >= trigger.max_fires:
            trigger.is_active = False
        elif next_fire_at:
            trigger.next_fire_at = next_fire_at
            trigger.fire_status = "pending"  # Reset for next cycle
        else:
            trigger.is_active = False
        self.commit()

    def recover_stale_firing(self) -> int:
        """On startup, find triggers stuck in 'firing' status (crash recovery).
        Logs warning and resets them to 'pending' or skips based on age."""
        stale = (
            self.session.query(ScheduledTrigger)
            .filter(ScheduledTrigger.fire_status == "firing", ScheduledTrigger.is_active == True)
            .all()
        )
        for trigger in stale:
            logger.warning(f"Trigger #{trigger.id} '{trigger.name}' stuck in 'firing' (crash recovery), resetting to 'pending'")
            trigger.fire_status = "pending"
        if stale:
            self.commit()
        return len(stale)

    def cleanup_inactive(self, days: int = 30) -> int:
        """Remove inactive triggers older than `days`."""
        from datetime import timedelta
        cutoff = datetime.utcnow() - timedelta(days=days)
        count = (
            self.session.query(ScheduledTrigger)
            .filter(ScheduledTrigger.is_active == False, ScheduledTrigger.updated_at < cutoff)
            .delete()
        )
        self.commit()
        return count
```

### Step 3: Config Fields

**File(s)**: `src/utils/config.py` (MODIFY)

```python
# Add after agent SDK settings block (after line 52):
    # Trigger scheduler settings
    trigger_scheduler_enabled: bool = True
    trigger_scheduler_interval_seconds: int = 30
    trigger_agent_max_turns: int = 5
    trigger_agent_max_budget_usd: float = 0.10
    trigger_max_per_user: int = 20
    trigger_min_cron_interval_minutes: int = 30
    trigger_daily_budget_usd: float = 2.0

# Add to from_env() return block (after line 107):
    trigger_scheduler_enabled=os.getenv("TRIGGER_SCHEDULER_ENABLED", "true").lower() in ("true", "1", "yes"),
    trigger_scheduler_interval_seconds=int(os.getenv("TRIGGER_SCHEDULER_INTERVAL_SECONDS", "30")),
    trigger_agent_max_turns=int(os.getenv("TRIGGER_AGENT_MAX_TURNS", "5")),
    trigger_agent_max_budget_usd=float(os.getenv("TRIGGER_AGENT_MAX_BUDGET_USD", "0.10")),
    trigger_max_per_user=int(os.getenv("TRIGGER_MAX_PER_USER", "20")),
    trigger_min_cron_interval_minutes=int(os.getenv("TRIGGER_MIN_CRON_INTERVAL_MINUTES", "30")),
    trigger_daily_budget_usd=float(os.getenv("TRIGGER_DAILY_BUDGET_USD", "2.0")),
```

### Step 4: Dependencies

**File(s)**: `requirements.txt` (MODIFY)

```
# Add after Database section:
# Scheduling
croniter>=2.0.0
pytz>=2024.1
```

### Step 5: MCP Tools

**File(s)**: `src/tools/mcp_tools.py` (MODIFY)

Update factory signature and add 4 new tools inside the closure.

```python
# Update function signature (line 11-16):
def create_bot_mcp_server(
    user_id: int,
    memory_repo: Any,
    trigger_repo: Any = None,
    user_repo: Any = None,
    config: Any = None,
    user_timezone: Optional[str] = None,
    tavily_api_key: Optional[str] = None,
    web_fetch_max_length: int = 5000,
):

# Add after tools_list = [...] (after line 106), before conditional tools:
    if trigger_repo is not None:
        @tool(
            "create_trigger",
            "Create a scheduled trigger to send a message or perform an action at a specific time. "
            "Use when user asks to be reminded, to receive scheduled updates, or to do something later.\n"
            "- action_type 'send_message': sends exact text at fire time (no LLM call, cheap) — PREFER THIS for simple reminders\n"
            "- action_type 'agent_process': wakes up the agent to think and respond (uses tools, costly) — only when agent needs to check something\n"
            "- fire_at_iso: UTC datetime in ISO 8601 format. CONVERT user's local time to UTC!\n"
            "- cron_expression: 5-field cron for recurring (e.g. '0 9 * * 1-5' = weekdays 9am)\n"
            "If user's timezone is not set, ask them first and use set_timezone.",
            {"name": str, "action_type": str, "action_payload": str,
             "fire_at_iso": str, "cron_expression": str},
        )
        async def create_trigger(args: dict[str, Any]) -> dict[str, Any]:
            from datetime import datetime as dt, timezone as tz
            name = args.get("name", "").strip()
            action_type = args.get("action_type", "").strip()
            payload = args.get("action_payload", "").strip()
            fire_at_iso = args.get("fire_at_iso", "").strip()
            cron_expr = args.get("cron_expression", "").strip() or None

            if action_type not in ("send_message", "agent_process"):
                return {"content": [{"type": "text", "text": "action_type must be 'send_message' or 'agent_process'"}], "is_error": True}
            if not name or not payload:
                return {"content": [{"type": "text", "text": "name and action_payload are required"}], "is_error": True}

            # Enforce per-user trigger limit
            existing = trigger_repo.get_user_triggers(user_id, active_only=True)
            if len(existing) >= config.trigger_max_per_user:
                return {"content": [{"type": "text", "text":
                    f"Trigger limit reached ({config.trigger_max_per_user} active triggers). "
                    "Cancel some existing triggers first."}], "is_error": True}

            try:
                fire_at = dt.fromisoformat(fire_at_iso.replace("Z", "+00:00"))
                if fire_at.tzinfo:
                    fire_at = fire_at.astimezone(tz.utc).replace(tzinfo=None)
            except (ValueError, AttributeError):
                return {"content": [{"type": "text", "text": f"Invalid fire_at_iso: {fire_at_iso}"}], "is_error": True}

            if cron_expr:
                try:
                    from croniter import croniter
                    cron = croniter(cron_expr)
                    # Validate minimum interval between fires
                    t1 = cron.get_next(dt)
                    t2 = cron.get_next(dt)
                    interval_minutes = (t2 - t1).total_seconds() / 60
                    if interval_minutes < config.trigger_min_cron_interval_minutes:
                        return {"content": [{"type": "text", "text":
                            f"Cron interval too short ({interval_minutes:.0f}m). "
                            f"Minimum is {config.trigger_min_cron_interval_minutes}m."}], "is_error": True}
                except (ValueError, KeyError) as e:
                    return {"content": [{"type": "text", "text": f"Invalid cron: {e}"}], "is_error": True}

            trigger = trigger_repo.create_trigger(
                user_id=user_id, name=name, action_type=action_type,
                action_payload=payload, next_fire_at=fire_at, cron_expression=cron_expr,
            )
            return {"content": [{"type": "text", "text":
                f"Trigger #{trigger.id} created: '{name}'\n"
                f"Type: {action_type}\n"
                f"Next fire: {fire_at.strftime('%Y-%m-%d %H:%M')} UTC\n"
                f"Recurring: {'yes (' + cron_expr + ')' if cron_expr else 'no (one-shot)'}"
            }]}
        tools_list.append(create_trigger)

        @tool("list_triggers", "List user's active scheduled triggers.", {})
        async def list_triggers(args: dict[str, Any]) -> dict[str, Any]:
            triggers = trigger_repo.get_user_triggers(user_id, active_only=True)
            if not triggers:
                return {"content": [{"type": "text", "text": "No active triggers."}]}
            lines = []
            for t in triggers:
                rec = f"cron: {t.cron_expression}" if t.cron_expression else "one-shot"
                fired = f", fired {t.fire_count}x" if t.fire_count > 0 else ""
                lines.append(f"#{t.id} '{t.name}' [{t.action_type}] — next: {t.next_fire_at.strftime('%Y-%m-%d %H:%M')} UTC ({rec}{fired})")
            return {"content": [{"type": "text", "text": "\n".join(lines)}]}
        tools_list.append(list_triggers)

        @tool("cancel_trigger", "Cancel a scheduled trigger by its ID.", {"trigger_id": int})
        async def cancel_trigger(args: dict[str, Any]) -> dict[str, Any]:
            tid = args.get("trigger_id")
            if not tid:
                return {"content": [{"type": "text", "text": "trigger_id is required"}], "is_error": True}
            if trigger_repo.cancel_trigger(tid, user_id):
                return {"content": [{"type": "text", "text": f"Trigger #{tid} cancelled."}]}
            return {"content": [{"type": "text", "text": f"Trigger #{tid} not found or already inactive."}], "is_error": True}
        tools_list.append(cancel_trigger)

    if user_repo is not None:
        @tool(
            "set_timezone",
            "Set user's timezone. Use IANA names (e.g. 'Europe/Moscow', 'America/New_York'). "
            "Ask the user before creating triggers if timezone is unknown.",
            {"timezone": str},
        )
        async def set_timezone(args: dict[str, Any]) -> dict[str, Any]:
            import pytz
            tz_str = args.get("timezone", "").strip()
            if not tz_str:
                return {"content": [{"type": "text", "text": "timezone is required"}], "is_error": True}
            try:
                pytz.timezone(tz_str)
            except pytz.exceptions.UnknownTimeZoneError:
                return {"content": [{"type": "text", "text": f"Unknown timezone: {tz_str}"}], "is_error": True}
            user = user_repo.get_user(user_id)
            if user:
                user.timezone = tz_str
                user_repo.commit()
            return {"content": [{"type": "text", "text": f"Timezone set to {tz_str}."}]}
        tools_list.append(set_timezone)
```

### Step 6: Session Manager Updates

**File(s)**: `src/services/session_manager.py` (MODIFY)

```python
# Update __init__ (line 23-28) — add trigger_repo param:
def __init__(self, config, user_repo, memory_repo, trigger_repo=None):
    # ... existing ...
    self.trigger_repo = trigger_repo

# Update create_bot_mcp_server call (line 94-99):
mcp_server = create_bot_mcp_server(
    user_id=user_id,
    memory_repo=self.memory_repo,
    trigger_repo=self.trigger_repo,
    user_repo=self.user_repo,
    config=self.config,
    user_timezone=user.timezone if user else None,
    tavily_api_key=self.config.tavily_api_key,
    web_fetch_max_length=self.config.web_fetch_max_length,
)

# Update allowed_tools list (line 103-113) — add 4 new entries:
allowed_tools = [
    # ... existing 7 tools ...
    "mcp__telegram-bot-tools__create_trigger",
    "mcp__telegram-bot-tools__list_triggers",
    "mcp__telegram-bot-tools__cancel_trigger",
    "mcp__telegram-bot-tools__set_timezone",
]

# Update _build_system_prompt() (line 59, after user info block):
# Add timezone info
user = self.user_repo.get_user(user_id)
if user and user.timezone:
    import pytz
    user_tz = pytz.timezone(user.timezone)
    now_local = datetime.now(user_tz).strftime("%Y-%m-%d %H:%M:%S")
    parts.append(f"\nUser Timezone: {user.timezone}")
    parts.append(f"User Local Time: {now_local}")
else:
    parts.append("\nUser Timezone: not set (ask user if they want to create scheduled triggers)")
```

### Step 7: System Prompt Update

**File(s)**: `src/ai/prompts.py` (MODIFY)

```python
# Append to CONVERSATION_SYSTEM_PROMPT (after line 50, before closing triple-quote):

Scheduled Triggers:
- create_trigger — schedule a future action (reminder, briefing, follow-up)
  - 'send_message': sends exact text at the specified time (no AI processing, fast and free)
  - 'agent_process': wakes you up to think and act (uses tools, generates contextual response)
- list_triggers — show user's active triggers
- cancel_trigger — cancel by ID
- set_timezone — set user's timezone (IANA format like 'Europe/Moscow')
- ALWAYS convert user's local time to UTC using their timezone before creating triggers
- If timezone is not set and user asks for a trigger, ask them for their city/timezone first
- Common cron patterns: daily at 9am = '0 9 * * *', weekdays at 9am = '0 9 * * 1-5', every Monday 10am = '0 10 * * 1'
- For simple reminders, prefer 'send_message'. Use 'agent_process' when the agent needs to check something (weather, web, memory) before responding.
```

### Step 7.5: Extract Shared Utilities

**Why**: The scheduler and the message handler both need to format+send messages, build system prompts, and reference MCP tool names. Extracting these prevents code duplication and keeps changes synchronized.

**File(s)**: `src/utils/telegram.py` (NEW), `src/ai/prompts.py` (MODIFY), `src/tools/mcp_tools.py` (MODIFY)

```python
# src/utils/telegram.py (NEW) — extracted from handlers.py _send_response_with_images()
"""Shared Telegram message sending utilities."""

from telegram import Bot
from telegram.error import BadRequest, Forbidden
from ..utils.formatter import markdown_to_telegram_html, split_html_message, extract_image_markers
from ..utils.logger import get_logger

logger = get_logger(__name__)


async def send_formatted_message(bot: Bot, chat_id: int, text: str) -> bool:
    """Format markdown text and send to user via bot.send_message().
    Returns False if user has blocked the bot (Forbidden)."""
    cleaned, images = extract_image_markers(text)
    if cleaned.strip():
        formatted = markdown_to_telegram_html(cleaned)
        for chunk in split_html_message(formatted):
            try:
                await bot.send_message(chat_id=chat_id, text=chunk, parse_mode="HTML")
            except Forbidden:
                logger.warning(f"User {chat_id} blocked bot")
                return False
            except (BadRequest, Exception):
                try:
                    for plain in split_html_message(cleaned):
                        await bot.send_message(chat_id=chat_id, text=plain)
                except Forbidden:
                    return False
                break
    for img in images:
        try:
            await bot.send_photo(chat_id=chat_id, photo=img.url, caption=img.caption)
        except Exception:
            try:
                import httpx
                async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
                    resp = await client.get(img.url)
                    resp.raise_for_status()
                    await bot.send_photo(chat_id=chat_id, photo=resp.content, caption=img.caption)
            except Exception:
                await bot.send_message(chat_id=chat_id,
                    text=f'<a href="{img.url}">{img.caption or "Image"}</a>', parse_mode="HTML")
    return True
```

```python
# Add to src/ai/prompts.py — shared system prompt builder:
def build_system_prompt(user, memory_text: str, extra_context: str = None) -> str:
    """Build full system prompt with user context and memory.
    Used by both session_manager (interactive) and trigger_scheduler (proactive)."""
    from datetime import datetime, timezone
    parts = [CONVERSATION_SYSTEM_PROMPT]
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    parts.append(f"\nCurrent Date and Time (UTC): {now}")
    if user:
        if user.username:
            parts.append(f"\nUser: @{user.username}")
        if user.first_name:
            parts.append(f"Name: {user.first_name}")
        if hasattr(user, "timezone") and user.timezone:
            import pytz
            user_tz = pytz.timezone(user.timezone)
            now_local = datetime.now(user_tz).strftime("%Y-%m-%d %H:%M:%S")
            parts.append(f"\nUser Timezone: {user.timezone}")
            parts.append(f"User Local Time: {now_local}")
        else:
            parts.append("\nUser Timezone: not set (ask user if they want to create scheduled triggers)")
    if memory_text:
        parts.append(f"\nKnown facts about this user:\n{memory_text}\n"
                     "Use these facts naturally to personalize your response.")
    if extra_context:
        parts.append(extra_context)
    return "\n".join(parts)
```

```python
# Add to src/tools/mcp_tools.py (top-level constant):
MCP_TOOL_NAMES = [
    "mcp__telegram-bot-tools__remember_fact",
    "mcp__telegram-bot-tools__get_memory",
    "mcp__telegram-bot-tools__replace_memory",
    "mcp__telegram-bot-tools__get_weather",
    "mcp__telegram-bot-tools__web_fetch",
    "mcp__telegram-bot-tools__search_images",
    "mcp__telegram-bot-tools__youtube_transcript",
    "mcp__telegram-bot-tools__create_trigger",
    "mcp__telegram-bot-tools__list_triggers",
    "mcp__telegram-bot-tools__cancel_trigger",
    "mcp__telegram-bot-tools__set_timezone",
]
# Used by session_manager.py and trigger_scheduler.py to build allowed_tools list
```

Both `session_manager.py` and `trigger_scheduler.py` should import `MCP_TOOL_NAMES` from `mcp_tools.py` instead of duplicating the list. Similarly, both should use `build_system_prompt()` from `prompts.py` and `send_formatted_message()` from `telegram.py`.

### Step 8: TriggerScheduler Service

**File(s)**: `src/services/trigger_scheduler.py` (NEW)

```python
"""Background scheduler for proactive triggers."""

import asyncio
from datetime import datetime, timezone
from typing import Optional

from telegram import Bot
from telegram.error import Forbidden

from ..database.models import ScheduledTrigger
from ..database.repository import TriggerRepository, UserRepository, UserMemoryRepository, ConversationRepository
from ..utils.config import Config
from ..utils.logger import get_logger

logger = get_logger(__name__)


class TriggerScheduler:
    """Background scheduler that checks for due triggers and executes them."""

    def __init__(self, config: Config, bot: Bot, trigger_repo: TriggerRepository,
                 user_repo: UserRepository, memory_repo: UserMemoryRepository,
                 conversation_repo: ConversationRepository):
        self.config = config
        self.bot = bot
        self.trigger_repo = trigger_repo
        self.user_repo = user_repo
        self.memory_repo = memory_repo
        self.conversation_repo = conversation_repo
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._cycle_count = 0
        self._last_check_at: Optional[datetime] = None

    async def start(self) -> None:
        # Recover triggers stuck in 'firing' from a previous crash
        recovered = self.trigger_repo.recover_stale_firing()
        if recovered:
            logger.warning(f"Recovered {recovered} trigger(s) stuck in 'firing' state")
        # Cleanup old inactive triggers
        cleaned = self.trigger_repo.cleanup_inactive(days=30)
        if cleaned:
            logger.info(f"Cleaned up {cleaned} inactive trigger(s) older than 30 days")
        self._running = True
        self._task = asyncio.create_task(self._run_loop())
        logger.info("TriggerScheduler started (interval=%ds)", self.config.trigger_scheduler_interval_seconds)

    async def stop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("TriggerScheduler stopped")

    async def _run_loop(self) -> None:
        while self._running:
            try:
                await self._check_and_fire()
                self._cycle_count += 1
                self._last_check_at = datetime.utcnow()
                if self._cycle_count % 100 == 0:
                    logger.info(f"TriggerScheduler heartbeat: cycle={self._cycle_count}, last_check={self._last_check_at}")
            except Exception as e:
                logger.error(f"Scheduler loop error: {e}", exc_info=True)
            await asyncio.sleep(self.config.trigger_scheduler_interval_seconds)

    async def _check_and_fire(self) -> None:
        now_utc = datetime.utcnow()
        due = self.trigger_repo.get_due_triggers(now_utc)
        if not due:
            return
        logger.info(f"Found {len(due)} due trigger(s)")
        for trigger in due:
            try:
                await self._fire_trigger(trigger)
            except Exception as e:
                logger.error(f"Trigger #{trigger.id} failed: {e}", exc_info=True)
                self.trigger_repo.mark_fired(trigger, error=str(e))

    async def _fire_trigger(self, trigger: ScheduledTrigger) -> None:
        logger.info(f"Firing trigger #{trigger.id} '{trigger.name}' [{trigger.action_type}] for user {trigger.user_id}")

        # Set fire_status to 'firing' BEFORE processing (crash protection)
        self.trigger_repo.set_fire_status(trigger, "firing")

        if not self.user_repo.is_user_allowed(trigger.user_id, self.config.allowed_user_ids):
            logger.warning(f"User {trigger.user_id} no longer allowed, deactivating trigger #{trigger.id}")
            trigger.is_active = False
            trigger.fire_status = "done"
            self.trigger_repo.commit()
            return

        if trigger.action_type == "send_message":
            await self._fire_send_message(trigger)
        elif trigger.action_type == "agent_process":
            await self._fire_agent_process(trigger)
        else:
            self.trigger_repo.mark_fired(trigger, error=f"Unknown action_type: {trigger.action_type}")
            return

        next_fire = self._compute_next_fire(trigger)
        self.trigger_repo.mark_fired(trigger, next_fire_at=next_fire)

    async def _send_to_user(self, user_id: int, text: str) -> bool:
        """Format and send text to user. Returns False if user blocked bot.
        Uses shared send_formatted_message() from src/utils/telegram.py."""
        from ..utils.telegram import send_formatted_message
        return await send_formatted_message(self.bot, user_id, text)

    async def _fire_send_message(self, trigger: ScheduledTrigger) -> None:
        ok = await self._send_to_user(trigger.user_id, trigger.action_payload)
        if not ok:
            trigger.is_active = False
            self.trigger_repo.commit()
            return
        user = self.user_repo.get_user(trigger.user_id)
        self.conversation_repo.add_message(
            user_id=trigger.user_id, username=user.username if user else None,
            message_role="assistant",
            message_content=f"[Trigger: {trigger.name}] {trigger.action_payload}",
        )

    async def _fire_agent_process(self, trigger: ScheduledTrigger) -> None:
        from claude_agent_sdk import ClaudeSDKClient, ClaudeAgentOptions, AssistantMessage, ResultMessage, TextBlock
        from ..tools.mcp_tools import create_bot_mcp_server, MCP_TOOL_NAMES
        from ..ai.prompts import build_system_prompt

        user = self.user_repo.get_user(trigger.user_id)
        if not user:
            return

        memory_text = self.memory_repo.get_memory_text(trigger.user_id)
        trigger_context = (
            f"\nYou are being activated by a scheduled trigger: '{trigger.name}'.\n"
            "This is a proactive message — the user did NOT message you.\n"
            "Act on the instruction naturally and concisely.\n"
            "Do NOT mention that this is a scheduled trigger."
        )
        system_prompt = build_system_prompt(user, memory_text, extra_context=trigger_context)

        mcp_server = create_bot_mcp_server(
            user_id=trigger.user_id, memory_repo=self.memory_repo,
            trigger_repo=self.trigger_repo, user_repo=self.user_repo,
            config=self.config, user_timezone=user.timezone,
            tavily_api_key=self.config.tavily_api_key,
            web_fetch_max_length=self.config.web_fetch_max_length,
        )

        allowed_tools = list(MCP_TOOL_NAMES)
        if self.config.tavily_api_key:
            allowed_tools.append("mcp__telegram-bot-tools__web_search")

        options = ClaudeAgentOptions(
            model=self.config.claude_model,
            system_prompt={"type": "preset", "preset": "", "append": system_prompt},
            permission_mode=self.config.agent_permission_mode,
            tools=None,
            mcp_servers={"telegram-bot-tools": mcp_server},
            allowed_tools=allowed_tools,
            max_turns=self.config.trigger_agent_max_turns,
            max_budget_usd=self.config.trigger_agent_max_budget_usd,
        )

        client = ClaudeSDKClient(options=options)
        try:
            async with client:
                await client.query(trigger.action_payload)
                response_text = ""
                async for message in client.receive_response():
                    if isinstance(message, AssistantMessage):
                        for block in message.content:
                            if isinstance(block, TextBlock):
                                response_text += block.text
                    elif isinstance(message, ResultMessage):
                        logger.info(f"Trigger #{trigger.id} agent cost: ${message.total_cost_usd}")
        except Exception as e:
            logger.error(f"Agent process failed for trigger #{trigger.id}: {e}", exc_info=True)
            raise

        if not response_text.strip():
            logger.info(f"Trigger #{trigger.id} agent returned empty response (no action taken)")
            return

        ok = await self._send_to_user(trigger.user_id, response_text)
        if not ok:
            trigger.is_active = False
            self.trigger_repo.commit()
            return

        self.conversation_repo.add_message(
            user_id=trigger.user_id, username=user.username,
            message_role="assistant",
            message_content=f"[Trigger: {trigger.name}] {response_text}",
        )

    def _compute_next_fire(self, trigger: ScheduledTrigger) -> Optional[datetime]:
        if not trigger.cron_expression:
            return None
        try:
            from croniter import croniter
            import pytz
            user = self.user_repo.get_user(trigger.user_id)
            if user and user.timezone:
                user_tz = pytz.timezone(user.timezone)
                now_local = datetime.now(user_tz)
                cron = croniter(trigger.cron_expression, now_local)
                next_local = cron.get_next(datetime)
                return next_local.astimezone(pytz.utc).replace(tzinfo=None)
            else:
                cron = croniter(trigger.cron_expression, datetime.utcnow())
                next_utc = cron.get_next(datetime)
                return next_utc.replace(tzinfo=None) if hasattr(next_utc, 'tzinfo') and next_utc.tzinfo else next_utc
        except Exception as e:
            logger.error(f"Failed to compute next fire for trigger #{trigger.id}: {e}")
            return None
```

### Step 9: `/triggers` Command and `/help` Update

**File(s)**: `src/bot/commands.py` (MODIFY)

```python
# Update CommandHandler.__init__ (line 22-29) — add trigger_repo:
def __init__(self, user_repository, memory_repo, conversation_repo, config,
             session_manager=None, trigger_repo=None):
    # ... existing ...
    self.trigger_repo = trigger_repo

# Add new method:
async def triggers_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /triggers command — list active triggers."""
    if not update.message or not update.effective_user:
        return
    user_id = update.effective_user.id
    if not self._is_user_authorized(user_id):
        await update.message.reply_text("Доступ закрыт.")
        return
    if not self.trigger_repo:
        await update.message.reply_text("Триггеры не настроены.")
        return
    triggers = self.trigger_repo.get_user_triggers(user_id, active_only=True)
    if not triggers:
        await update.message.reply_text(
            "Нет активных триггеров.\n\n"
            "Попроси меня напомнить о чём-нибудь или настроить регулярную отправку."
        )
        return
    lines = ["<b>Активные триггеры:</b>\n"]
    for t in triggers:
        rec = f"повтор: <code>{t.cron_expression}</code>" if t.cron_expression else "одноразовый"
        type_label = "отправка" if t.action_type == "send_message" else "агент"
        lines.append(
            f"#{t.id} <b>{t.name}</b>\n"
            f"  Тип: {type_label} | {rec}\n"
            f"  Следующий: {t.next_fire_at.strftime('%Y-%m-%d %H:%M')} UTC"
        )
    await update.message.reply_text("\n\n".join(lines), parse_mode="HTML")

# Update help_command text (line 108-123) — add triggers line:
# After "/reset — начать диалог заново (память сохраняется)\n"
# Add:  "/triggers — активные напоминания и триггеры\n"

# Update create_command_handler factory (line 218-225):
def create_command_handler(user_repository, memory_repo, conversation_repo,
                           config, session_manager=None, trigger_repo=None):
    return CommandHandler(user_repository, memory_repo, conversation_repo,
                          config, session_manager, trigger_repo)
```

### Step 10: Main Wiring

**File(s)**: `src/main.py` (MODIFY)

```python
# Update imports (line 24-29) — add TriggerRepository:
from .database.repository import (
    DatabaseManager, UserRepository, ConversationRepository,
    UserMemoryRepository, TriggerRepository,
)

# In initialize(), after memory_repository (line 104):
trigger_repository = TriggerRepository(self.session)

# Create SEPARATE DB session + repos for scheduler (avoids shared session race)
self._scheduler_session = self.db_manager.get_session()
scheduler_trigger_repo = TriggerRepository(self._scheduler_session)
scheduler_user_repo = UserRepository(self._scheduler_session)
scheduler_memory_repo = UserMemoryRepository(self._scheduler_session)
scheduler_conversation_repo = ConversationRepository(self._scheduler_session)

# Pass trigger_repo to SessionManager (line 110-114):
session_manager = SessionManager(
    config=self.config, user_repo=user_repository,
    memory_repo=memory_repository, trigger_repo=trigger_repository,
)

# Pass trigger_repo to create_command_handler (line 145-151):
command_handler = create_command_handler(
    user_repository=user_repository, memory_repo=memory_repository,
    conversation_repo=conversation_repository, config=self.config,
    session_manager=session_manager, trigger_repo=trigger_repository,
)

# Register /triggers command (after /reset handler, ~line 170):
self.application.add_handler(
    CommandHandler("triggers", command_handler.triggers_command)
)

# Store scheduler repos (separate DB session — see initialize()):
self._scheduler_trigger_repo = scheduler_trigger_repo
self._scheduler_user_repo = scheduler_user_repo
self._scheduler_memory_repo = scheduler_memory_repo
self._scheduler_conversation_repo = scheduler_conversation_repo

# In start(), after start_polling (line 274), before shutdown_event.wait:
if self.config.trigger_scheduler_enabled:
    from .services.trigger_scheduler import TriggerScheduler
    self._trigger_scheduler = TriggerScheduler(
        config=self.config, bot=self.application.bot,
        trigger_repo=self._scheduler_trigger_repo,
        user_repo=self._scheduler_user_repo,
        memory_repo=self._scheduler_memory_repo,
        conversation_repo=self._scheduler_conversation_repo,
    )
    await self._trigger_scheduler.start()

# In shutdown(), before closing sessions (line 288):
if hasattr(self, '_trigger_scheduler'):
    await self._trigger_scheduler.stop()

# In startup logs, add:
logger.info(f"  trigger_scheduler: {'enabled' if c.trigger_scheduler_enabled else 'disabled'}")
```

---

## 5. File Change Summary

| File | Change | Description |
|------|--------|-------------|
| `src/services/trigger_scheduler.py` | **NEW** | Background scheduler — polls DB, fires triggers, heartbeat, crash recovery |
| `src/utils/telegram.py` | **NEW** | Shared `send_formatted_message()` — extracted from handlers.py |
| `migrations/006_add_triggers_and_timezone.py` | **NEW** | DDL migration for new table + column |
| `src/database/models.py` | **MODIFY** | `ScheduledTrigger` model (incl. `fire_status`), `timezone` on `User` |
| `src/database/repository.py` | **MODIFY** | `TriggerRepository` class (incl. `set_fire_status`, `recover_stale_firing`, `cleanup_inactive`), migration in `run_migrations()` |
| `src/tools/mcp_tools.py` | **MODIFY** | 4 MCP tools, `MCP_TOOL_NAMES` constant, updated factory signature (+ `config` param) |
| `src/services/session_manager.py` | **MODIFY** | Pass `trigger_repo`/`user_repo`/`config`, use `MCP_TOOL_NAMES`, timezone in prompt |
| `src/ai/prompts.py` | **MODIFY** | Trigger instructions in system prompt + `build_system_prompt()` shared builder |
| `src/bot/commands.py` | **MODIFY** | `/triggers` command, `trigger_repo` param, `/help` update |
| `src/utils/config.py` | **MODIFY** | 7 scheduler/limit config fields |
| `src/main.py` | **MODIFY** | DI wiring, separate scheduler DB session, scheduler lifecycle, `/triggers` registration |
| `requirements.txt` | **MODIFY** | Add `croniter`, `pytz` |

---

## 6. Configuration Changes

| Variable | Default | Description |
|----------|---------|-------------|
| `TRIGGER_SCHEDULER_ENABLED` | `true` | Enable/disable the background trigger scheduler |
| `TRIGGER_SCHEDULER_INTERVAL_SECONDS` | `30` | How often to check for due triggers |
| `TRIGGER_AGENT_MAX_TURNS` | `5` | Max agent turns for `agent_process` triggers |
| `TRIGGER_AGENT_MAX_BUDGET_USD` | `0.10` | Max API cost per `agent_process` trigger fire |
| `TRIGGER_MAX_PER_USER` | `20` | Maximum active triggers per user |
| `TRIGGER_MIN_CRON_INTERVAL_MINUTES` | `30` | Minimum interval between recurring trigger fires |
| `TRIGGER_DAILY_BUDGET_USD` | `2.0` | Max daily API cost across all `agent_process` triggers per user |

---

## 7. Edge Cases and Race Conditions

1. **User chatting while trigger fires**: No conflict. `agent_process` creates an ephemeral `ClaudeSDKClient` completely independent of the user's main session in `session_manager._sessions`. Both can run concurrently in the same event loop. DB writes are serialized by SQLite.

2. **User blocked the bot**: `Forbidden` exception from `bot.send_message()` is caught. Trigger is deactivated (`is_active=False`). No retry.

3. **Agent returns empty response**: `agent_process` trigger may decide no action is needed. If `response_text` is empty, no message is sent, trigger is still marked as fired. This is correct — the agent made a conscious decision.

4. **Trigger fires during bot restart**: Triggers with `next_fire_at` in the past will fire on next scheduler cycle (within 30s of startup). Multiple overdue triggers fire sequentially. No "missed trigger" problem.

5. **Concurrent scheduler cycles**: The scheduler loop is sequential (`await self._check_and_fire()`). Each cycle waits for all triggers to finish before sleeping. If a trigger takes > 30s (e.g., slow `agent_process`), the next cycle simply starts late. No concurrent trigger processing for MVP.

6. **Cron timezone changes**: If user changes timezone after creating a recurring trigger, the next computed fire time uses the new timezone. Previous fire times are unaffected (already stored as UTC).

7. **DB session isolation**: The scheduler uses its own SQLAlchemy session (`scheduler_session`), separate from the session used by message handlers. This prevents race conditions where concurrent async operations (trigger firing + user chatting) could corrupt session state. Both sessions point to the same SQLite database — SQLite serializes writes at the file level.

8. **Trigger creation in the past**: If agent creates a trigger with `fire_at_iso` in the past, it will fire on the next scheduler cycle (within 30s). This is harmless — effectively an "ASAP" trigger.

9. **Double-fire after crash**: If the bot crashes while processing a trigger (between setting `fire_status='firing'` and calling `mark_fired()`), the trigger remains in `firing` state. On restart, `recover_stale_firing()` detects these triggers, logs a warning, and resets them to `pending`. They will fire once on the next cycle. This is safe: `send_message` is idempotent (user gets a duplicate at worst), and `agent_process` is stateless (ephemeral session).

---

## 8. Testing Plan

### Unit Tests
- [ ] `TriggerRepository.create_trigger()` — creates with correct defaults, one-shot sets `max_fires=1`, `fire_status='pending'`
- [ ] `TriggerRepository.get_due_triggers()` — returns only active + past-due + `fire_status='pending'`, sorted by time
- [ ] `TriggerRepository.get_due_triggers()` — does NOT return triggers with `fire_status='firing'` or `'done'`
- [ ] `TriggerRepository.cancel_trigger()` — sets `is_active=False`, returns True; returns False for missing/inactive
- [ ] `TriggerRepository.mark_fired()` — increments `fire_count`, deactivates when `max_fires` reached, sets `next_fire_at` + resets `fire_status='pending'` for recurring
- [ ] `TriggerRepository.set_fire_status()` — sets status and commits
- [ ] `TriggerRepository.recover_stale_firing()` — finds triggers stuck in `'firing'`, resets to `'pending'`, returns count
- [ ] `TriggerRepository.cleanup_inactive()` — deletes inactive triggers older than N days, returns count
- [ ] `TriggerScheduler._compute_next_fire()` — correct UTC conversion from user timezone, handles missing timezone
- [ ] `create_trigger` MCP tool — rejects when user has >= `trigger_max_per_user` active triggers
- [ ] `create_trigger` MCP tool — rejects cron with interval < `trigger_min_cron_interval_minutes`
- [ ] `create_trigger` MCP tool — accepts valid cron with interval >= minimum

### Integration Tests
- [ ] Create trigger via MCP tool → verify DB record with correct UTC time and `fire_status='pending'`
- [ ] `set_timezone` → verify `user.timezone` updated in DB
- [ ] Scheduler fires `send_message` trigger → verify `fire_status` transitions: `pending` → `firing` → `done`/`pending` (recurring)
- [ ] Scheduler fires `agent_process` trigger → verify ephemeral `ClaudeSDKClient` created, response sent
- [ ] Double-fire protection: set trigger to `fire_status='firing'` → call `get_due_triggers()` → verify trigger NOT returned
- [ ] Crash recovery: insert trigger with `fire_status='firing'` → call `recover_stale_firing()` → verify reset to `'pending'`
- [ ] Scheduler uses separate DB session — verify no interference with concurrent message handler DB operations
- [ ] Trigger count limit: create `trigger_max_per_user` triggers → attempt one more → verify rejection error

### Manual Testing
- [ ] Send "напомни мне через 2 минуты сказать привет" → verify trigger created → wait 2 min → verify proactive message received
- [ ] Send "каждый день в 9 утра присылай погоду" → verify recurring trigger created with cron `0 6 * * *` (UTC for Moscow)
- [ ] Run `/triggers` → verify formatted list appears
- [ ] Send "отмени триггер #1" → verify agent calls `cancel_trigger` → `/triggers` shows empty
- [ ] Send "какой у меня часовой пояс?" → verify agent checks and sets timezone
- [ ] Kill and restart bot → verify overdue triggers fire within 30s of restart
- [ ] Kill bot DURING trigger fire → restart → verify no duplicate message (trigger recovered, fires once)
- [ ] Try creating 21+ triggers → verify error "Trigger limit reached"

---

## 9. Risks and Mitigations

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| `agent_process` cost spiral (many recurring triggers) | Medium | High | Hard budget cap per fire ($0.10), daily budget per user ($2.00), max_turns=5, minimum cron interval (30m). All configurable via env |
| Trigger count explosion (user creates many triggers) | Medium | Medium | Per-user limit (`TRIGGER_MAX_PER_USER=20`), enforced at creation time in `create_trigger` tool. Inactive triggers cleaned up after 30 days |
| SQLite lock contention (scheduler + user messages) | Low | Medium | Separate DB sessions for scheduler vs handlers. Sequential trigger processing within scheduler. SQLite serializes writes at file level |
| Double-fire after crash | Low | Medium | `fire_status` column tracks processing state. On restart, `recover_stale_firing()` resets stuck triggers. `get_due_triggers()` only returns `fire_status='pending'` |
| Agent creates trigger with wrong UTC offset | Medium | Low | System prompt includes user timezone + local time; agent validates; user can cancel |
| Scheduler blocks event loop on slow `agent_process` | Low | Medium | Event loop is async — SDK client uses subprocess. `await` yields control. But very long tool chains could delay other triggers. Future: add per-trigger timeout |
| `croniter` computes wrong next time across DST changes | Low | Low | `croniter` handles DST correctly with `pytz` timezones. Edge cases at DST boundaries are inherent to cron |

---

## 10. Backward Compatibility

**Fully backward-compatible.** All changes are additive:
- New `timezone` column on `User` is nullable — existing users unaffected
- New `scheduled_triggers` table — no impact on existing tables
- `create_bot_mcp_server()` signature uses keyword defaults (`trigger_repo=None, user_repo=None, config=None`) — existing callers work unchanged
- `SessionManager.__init__` adds `trigger_repo=None` — existing instantiation works
- `create_command_handler()` adds `trigger_repo=None` — existing calls work
- `CONVERSATION_SYSTEM_PROMPT` is appended to, not replaced
- Scheduler is opt-out via `TRIGGER_SCHEDULER_ENABLED=false`
- No configuration defaults change for existing settings

Migration runs automatically via `DatabaseManager.run_migrations()` with `CREATE TABLE IF NOT EXISTS` and `ALTER TABLE ... ADD COLUMN` with `try/except` — safe to run multiple times.

---

## 11. Future Enhancements (Out of Scope)

- **Webhook triggers**: Incoming HTTP webhook → create trigger event → process. Requires adding an HTTP endpoint (Flask admin or new FastAPI)
- **Condition triggers**: Periodic check of a condition (price below threshold, weather change). Requires a `ConditionTrigger` model with check interval + expression
- **User inactivity trigger**: "If user hasn't chatted in N days, check in." Requires a background scan of `last_message_timestamp`
- **Concurrent trigger processing**: Use `asyncio.Semaphore` to process multiple triggers in parallel within a cycle
- **Per-trigger timeout**: Add `timeout_seconds` to model, cancel agent if exceeded
- **Trigger history/audit log**: Store all fire events in a separate table for debugging
- **Admin dashboard integration**: Show triggers in admin panel, allow admin to manage user triggers
