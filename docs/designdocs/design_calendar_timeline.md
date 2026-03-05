# Design Doc: Calendar — единая система организации жизни

> **Status**: Implemented
> **Date**: 2026-03-05
> **Related spec**: [docs/backlog/ideas/calendar-timeline.md](../backlog/ideas/calendar-timeline.md)

---

## 1. Problem Statement

Сейчас Марта оперирует понятием "триггер" — техническим термином, который пользователю ни о чём не говорит. Пользователь думает в терминах **событие** ("обед с Леной в 14:00"), **напоминание** ("напомни позвонить в клинику") и **задача** ("проверь погоду утром"). Текущий интерфейс (таб "Напоминания" в мини-аппе, `/triggers` команда) смешивает эти сущности в один плоский список без привязки ко времени и дате.

Главная проблема — **отсутствие событий как первого класса**. Сегодня нельзя сказать "Запиши обед с Леной в четверг с 14 до 15" — Марта может только создать напоминание перед обедом, но само событие нигде не живёт. Это мешает Марте стать полноценным ежедневным ассистентом.

Без календаря Марта остаётся "будильником с текстом". С календарём она становится системой, в которой пользователь видит свой день, планирует время и получает проактивную помощь.

---

## 2. Current Architecture Analysis

### Relevant Flow (as-is)

```
User: "Напомни позвонить в 12:00"
  → pydantic-ai Agent
    → create_trigger_reminder(name, message, fire_at_iso, cron_expression)
      → _validate_and_create_trigger()
        → TriggerRepository.create_trigger()
          → DB: scheduled_triggers row (fire_status='pending')

TriggerScheduler._run_loop() every 30s:
  → get_due_triggers(now_utc)
  → _fire_trigger()
    → send_message | agent_process
    → mark_fired()
```

### Key Files Involved

| File | Role | Relevance |
|------|------|-----------|
| `src/database/models.py:144-201` | ORM: `ScheduledTrigger` | Добавляем `Event` модель, FK из triggers в events |
| `src/database/schema.sql:56-82` | DDL: `scheduled_triggers` | Добавляем `events` таблицу, миграция triggers |
| `src/database/repository.py:397-614` | `TriggerRepository` | Добавляем `EventRepository`, расширяем trigger repo |
| `src/tools/mcp_tools.py:18-70,381-463` | Trigger tools + validation | Переименование + новые event tools |
| `src/services/trigger_scheduler.py` | Background scheduler | Без изменений — scheduler работает с triggers as-is |
| `src/ai/prompts.py:146-158` | `<triggers>` instructions | Переписываем на `<calendar>` |
| `src/bot/commands.py:231-277` | `/triggers` command | Переименовываем в `/calendar` |
| `src/webapp/routes.py:205-253` | Trigger API endpoints | Добавляем event endpoints |
| `src/webapp/templates/webapp.html` | Frontend SPA | Перерабатываем таб в "Календарь" |
| `src/main.py` | DI wiring | Подключаем EventRepository |

### Relevant Code Patterns

Текущая валидация триггера и создание в БД (`src/tools/mcp_tools.py:18-70`):

```python
async def _validate_and_create_trigger(ctx: RunContext[BotDeps], name: str, action_type: str,
                                       payload: str, fire_at_iso: str, cron_expression: str = "") -> str:
    # 1. Validate name + payload non-empty
    # 2. Check per-user limit
    # 3. Parse fire_at_iso → UTC
    # 4. Validate cron_expression via croniter
    # 5. TriggerRepository.create_trigger(...)
```

Текущие tools (`src/tools/mcp_tools.py:383-463`):

```python
create_trigger_reminder(ctx, name, message, fire_at_iso, cron_expression="")  # → send_message
create_trigger_task(ctx, name, instruction, fire_at_iso, cron_expression="")  # → agent_process
list_triggers(ctx)
cancel_trigger(ctx, trigger_id)
```

Repository pattern — session-per-op (`src/database/repository.py:397-410`):

```python
class TriggerRepository:
    def __init__(self, session_factory):
        self.session_factory = session_factory

    async def create_trigger(self, user_id, name, action_type, ...):
        async with self.session_factory() as session:
            trigger = ScheduledTrigger(...)
            session.add(trigger)
            await session.commit()
            await session.refresh(trigger)
            return trigger
```

---

## 3. Proposed Solution

### Approach

Добавляем **новую сущность Event** (отдельная таблица `events`) для фиксации "что и когда происходит", при этом **оставляем триггеры без изменений** на уровне механики. Триггеры по-прежнему работают через `scheduled_triggers`, scheduler, и ту же firing flow. Меняется только **язык** (tool names, prompt instructions, UI labels) и добавляется **опциональная связь** напоминания с событием.

Ключевая идея: Events — это **записи в расписании** (не исполняются). Triggers — это **действия в будущем** (исполняются). Событие может иметь дочерние напоминания ("за час", "за 15 минут").

### Concept Diagram

```
┌─────────────────────────────────────────────────────────┐
│                    CALENDAR TAB (UI)                     │
│                                                         │
│  ┌─ Day strip ──────────────────────────────────────┐  │
│  │  пн  вт  ср [чт] пт  сб  вс                     │  │
│  │   3   4   5  *6*  7   8   9                      │  │
│  │        ●        ●                                 │  │
│  └──────────────────────────────────────────────────┘  │
│                                                         │
│  ┌─ Timeline ───────────────────────────────────────┐  │
│  │  🔵 Обед с Леной         14:00 – 15:00          │  │
│  │  🔵 Созвон с командой    15:30 – 16:00          │  │
│  │  ┈ 🔔 Позвонить в клинику  12:00  (reminder)  ┈ │  │
│  │  ┈ ⚡ Вечерняя сводка      20:00  (auto-task)  ┈ │  │
│  └──────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────┐
│                    DATA LAYER                            │
│                                                         │
│  events (NEW)             scheduled_triggers (EXISTING)  │
│  ┌──────────────┐         ┌──────────────────────┐      │
│  │ id           │    ┌───→│ id                   │      │
│  │ user_id      │    │    │ user_id              │      │
│  │ title        │    │    │ name                 │      │
│  │ start_at     │    │    │ action_type          │      │
│  │ end_at       │    │    │ action_payload       │      │
│  │ all_day      │    │    │ event_id (FK, NEW)   │──┐   │
│  │ location     │    │    │ ...                  │  │   │
│  │ description  │    │    └──────────────────────┘  │   │
│  │ ...          │◄───┘                              │   │
│  └──────────────┘    event_id references events.id ─┘   │
└─────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────┐
│                    TOOLS (Agent)                          │
│                                                         │
│  Events:      create_event, list_events,                 │
│               update_event, delete_event                 │
│                                                         │
│  Reminders:   create_reminder (was create_trigger_rem.)  │
│  Tasks:       create_task    (was create_trigger_task)   │
│  Common:      list_schedule, cancel_reminder             │
└─────────────────────────────────────────────────────────┘
```

### Alternatives Considered

| Approach | Pros | Cons | Verdict |
|----------|------|------|---------|
| **A: Отдельная таблица events + FK** | Чистая модель: event ≠ trigger. Каждая сущность имеет свою структуру (start/end vs next_fire_at). Scheduler не трогаем. | Больше кода: новая таблица, новый repository, новые tools. | **Selected** — правильное разделение ответственности |
| **B: Всё в scheduled_triggers** (event = trigger с action_type='event') | Меньше кода, один repo, один scheduler. | event принципиально другая сущность (start+end, не fire). Перегрузка таблицы. Scheduler начинает "знать" про events. | Rejected — смешение концепций |
| **C: Events как Notes с типом** | Переиспользование существующего NoteRepository. | Notes не имеют start/end/all_day. Слишком далеко от семантики. | Rejected — натянутая абстракция |

### Key Design Decisions

- **Events — новая таблица, не trigger**: Потому что event имеет start/end, all_day, location — структура принципиально другая. Trigger имеет fire_at, action_type, cron — это механика исполнения.
- **Scheduler не трогаем**: Trigger scheduler продолжает работать только с `scheduled_triggers`. Events не "исполняются". Привязанные к событию напоминания — обычные triggers.
- **Rename tools, но не rename DB**: Таблица остаётся `scheduled_triggers`, но tool names меняются для пользовательского и agent-facing языка. Внутренняя механика та же.
- **Повторяемость events — Phase 2**: MVP без rrule/RFC 5545. Повторяемость только у triggers (cron). Повторяющиеся события — отдельная задача.
- **event_id в triggers — nullable FK**: Напоминание может быть привязано к событию или быть самостоятельным. Старые триггеры автоматически имеют event_id=NULL.

---

## 4. Implementation Plan

### Step 1: Database — таблица events + FK в triggers

**File(s)**: `src/database/schema.sql` (MODIFY), `src/database/models.py` (MODIFY), `src/database/migrations/006_events.sql` (NEW)

Создаём таблицу `events` и добавляем `event_id` FK в `scheduled_triggers`.

```sql
-- src/database/migrations/006_events.sql

CREATE TABLE events (
    id              SERIAL PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    title           VARCHAR(255) NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    start_at        TIMESTAMPTZ NOT NULL,
    end_at          TIMESTAMPTZ,
    all_day         BOOLEAN NOT NULL DEFAULT false,
    location        VARCHAR(500),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_event_user_date ON events(user_id, start_at);

CREATE TRIGGER trg_events_updated_at BEFORE UPDATE ON events
    FOR EACH ROW EXECUTE FUNCTION update_updated_at();

-- FK from triggers to events (child reminders)
ALTER TABLE scheduled_triggers
    ADD COLUMN event_id INTEGER REFERENCES events(id) ON DELETE SET NULL;
```

ORM model (`src/database/models.py`):

```python
class Event(Base):
    __tablename__ = "events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False, server_default="")
    start_at = Column(TIMESTAMPTZ, nullable=False)
    end_at = Column(TIMESTAMPTZ, nullable=True)
    all_day = Column(Boolean, nullable=False, server_default="false")
    location = Column(String(500), nullable=True)
    created_at = Column(TIMESTAMPTZ, nullable=False, server_default=func.now())
    updated_at = Column(TIMESTAMPTZ, nullable=False, server_default=func.now())

    user = relationship("User", backref="events")
    reminders = relationship("ScheduledTrigger", backref="event", lazy="selectin")
```

Добавляем `event_id` в `ScheduledTrigger`:

```python
# В ScheduledTrigger:
event_id = Column(Integer, ForeignKey("events.id", ondelete="SET NULL"), nullable=True)
```

### Step 2: EventRepository

**File(s)**: `src/database/repository.py` (MODIFY)

Следуем паттерну session-per-op, как в TriggerRepository.

```python
class EventRepository:
    def __init__(self, session_factory):
        self.session_factory = session_factory

    async def create_event(self, user_id: int, title: str, start_at: datetime,
                           end_at: datetime = None, all_day: bool = False,
                           location: str = None, description: str = "") -> Event:
        async with self.session_factory() as session:
            event = Event(
                user_id=user_id, title=title, start_at=start_at,
                end_at=end_at, all_day=all_day, location=location,
                description=description,
            )
            session.add(event)
            await session.commit()
            await session.refresh(event)
            return event

    async def get_user_events(self, user_id: int,
                              from_date: datetime = None,
                              to_date: datetime = None) -> list[Event]:
        """Get user events in a date range. Defaults to all future events."""
        async with self.session_factory() as session:
            q = select(Event).where(Event.user_id == user_id)
            if from_date:
                q = q.where(Event.start_at >= from_date)
            if to_date:
                q = q.where(Event.start_at < to_date)
            q = q.order_by(Event.start_at)
            result = await session.execute(q)
            return list(result.scalars().all())

    async def get_event(self, event_id: int, user_id: int) -> Event | None:
        async with self.session_factory() as session:
            q = select(Event).where(Event.id == event_id, Event.user_id == user_id)
            result = await session.execute(q)
            return result.scalar_one_or_none()

    async def update_event(self, event_id: int, user_id: int, **kwargs) -> Event | None:
        async with self.session_factory() as session:
            q = select(Event).where(Event.id == event_id, Event.user_id == user_id)
            result = await session.execute(q)
            event = result.scalar_one_or_none()
            if not event:
                return None
            for key, value in kwargs.items():
                if hasattr(event, key):
                    setattr(event, key, value)
            await session.commit()
            await session.refresh(event)
            return event

    async def delete_event(self, event_id: int, user_id: int) -> bool:
        """Delete event. Linked reminders get event_id=NULL (ON DELETE SET NULL)."""
        async with self.session_factory() as session:
            q = select(Event).where(Event.id == event_id, Event.user_id == user_id)
            result = await session.execute(q)
            event = result.scalar_one_or_none()
            if not event:
                return False
            await session.delete(event)
            await session.commit()
            return True

    async def count_user_events(self, user_id: int) -> int:
        async with self.session_factory() as session:
            q = select(func.count()).select_from(Event).where(Event.user_id == user_id)
            result = await session.execute(q)
            return result.scalar() or 0
```

### Step 3: Rename trigger tools + add event tools

**File(s)**: `src/tools/mcp_tools.py` (MODIFY)

Переименовываем существующие tools и добавляем новые. `_validate_and_create_trigger` остаётся как есть — shared helper.

**Rename:**
- `create_trigger_reminder` → `create_reminder`
- `create_trigger_task` → `create_task`
- `list_triggers` → `list_schedule` (показывает и events, и triggers)
- `cancel_trigger` → `cancel_reminder` (удаляет reminder/task по ID)

**New tools:**

```python
@agent.tool
async def create_event(
    ctx: RunContext[BotDeps],
    title: str,
    start_at_iso: str,
    end_at_iso: str = "",
    all_day: bool = False,
    location: str = "",
    description: str = "",
) -> str:
    """Create a calendar event — a time block in the user's schedule.
    Use for appointments, meetings, plans, deadlines. Events are NOT executed —
    they exist in the calendar for reference.

    Examples: "обед с Леной в 14:00-15:00", "дедлайн проекта 10 марта",
    "день рождения мамы" (all_day=true).

    Args:
        title: Event name
        start_at_iso: Start time as UTC ISO 8601. Convert user's local time to UTC.
        end_at_iso: End time as UTC ISO 8601. Optional for point-in-time events.
        all_day: True for whole-day events (birthdays, holidays, deadlines)
        location: Optional location/place
        description: Optional details
    """
    from datetime import datetime as dt, timezone as tz

    if not title.strip():
        raise ModelRetry("title is required")

    start_at = _parse_datetime(start_at_iso, "start_at_iso")
    end_at = _parse_datetime(end_at_iso, "end_at_iso") if end_at_iso.strip() else None

    if end_at and end_at <= start_at:
        raise ModelRetry("end_at must be after start_at")

    event = await ctx.deps.event_repo.create_event(
        user_id=ctx.deps.user_id, title=title.strip(),
        start_at=start_at, end_at=end_at, all_day=all_day,
        location=location.strip() or None,
        description=description.strip(),
    )
    return (
        f"Event #{event.id} created: '{title.strip()}'\n"
        f"When: {start_at.strftime('%Y-%m-%d %H:%M')} UTC"
        + (f" – {end_at.strftime('%H:%M')} UTC" if end_at else "")
        + (f"\nLocation: {location.strip()}" if location.strip() else "")
    )


@agent.tool
async def list_events(
    ctx: RunContext[BotDeps],
    days_ahead: int = 7,
) -> str:
    """List user's upcoming calendar events.

    Args:
        days_ahead: How many days ahead to show (default 7, max 30)
    """
    from datetime import datetime as dt, timezone as tz, timedelta

    days_ahead = min(max(days_ahead, 1), 30)
    now = dt.now(tz.utc)
    to_date = now + timedelta(days=days_ahead)

    events = await ctx.deps.event_repo.get_user_events(
        ctx.deps.user_id, from_date=now, to_date=to_date
    )
    if not events:
        return f"No events in the next {days_ahead} days."

    lines = []
    for e in events:
        time_str = e.start_at.strftime("%Y-%m-%d %H:%M") if not e.all_day else e.start_at.strftime("%Y-%m-%d") + " (all day)"
        if e.end_at and not e.all_day:
            time_str += f" – {e.end_at.strftime('%H:%M')}"
        loc = f", 📍 {e.location}" if e.location else ""
        lines.append(f"- '{e.title}', {time_str} UTC{loc} (id={e.id})")
    return "\n".join(lines)


@agent.tool
async def update_event(
    ctx: RunContext[BotDeps],
    event_id: int,
    title: str = "",
    start_at_iso: str = "",
    end_at_iso: str = "",
    location: str = "",
    description: str = "",
) -> str:
    """Update an existing calendar event. Only provide fields that should change."""
    kwargs = {}
    if title.strip():
        kwargs["title"] = title.strip()
    if start_at_iso.strip():
        kwargs["start_at"] = _parse_datetime(start_at_iso, "start_at_iso")
    if end_at_iso.strip():
        kwargs["end_at"] = _parse_datetime(end_at_iso, "end_at_iso")
    if location.strip():
        kwargs["location"] = location.strip()
    if description.strip():
        kwargs["description"] = description.strip()

    if not kwargs:
        raise ModelRetry("At least one field must be provided to update.")

    event = await ctx.deps.event_repo.update_event(event_id, ctx.deps.user_id, **kwargs)
    if not event:
        raise ModelRetry(f"Event #{event_id} not found or does not belong to user.")
    return f"Event #{event_id} updated: '{event.title}'"


@agent.tool
async def delete_event(ctx: RunContext[BotDeps], event_id: int) -> str:
    """Delete a calendar event. Linked reminders will remain but become standalone."""
    ok = await ctx.deps.event_repo.delete_event(event_id, ctx.deps.user_id)
    if not ok:
        raise ModelRetry(f"Event #{event_id} not found or does not belong to user.")
    return f"Event #{event_id} deleted."
```

Shared datetime parser (добавляем рядом с `_validate_and_create_trigger`):

```python
def _parse_datetime(iso_str: str, field_name: str) -> datetime:
    """Parse ISO 8601 string to UTC-aware datetime."""
    from datetime import datetime as dt, timezone as tz
    try:
        parsed = dt.fromisoformat(iso_str.strip().replace("Z", "+00:00"))
        if parsed.tzinfo:
            return parsed.astimezone(tz.utc)
        return parsed.replace(tzinfo=tz.utc)
    except (ValueError, AttributeError):
        raise ModelRetry(f"Invalid {field_name}: {iso_str}")
```

Обновляем `create_reminder` с поддержкой `event_id`:

```python
@agent.tool
async def create_reminder(
    ctx: RunContext[BotDeps],
    name: str,
    message: str,
    fire_at_iso: str,
    cron_expression: str = "",
    event_id: int = 0,
) -> str:
    """Create a reminder — sends exact text at the specified time. No AI processing.
    Use for: notifications, greetings, simple reminders where exact text is known.

    Can be linked to a calendar event (e.g., "remind 1 hour before meeting").

    Args:
        name: Reminder name/label
        message: Exact text to send
        fire_at_iso: When to fire (UTC ISO 8601). Convert user's local time to UTC.
        cron_expression: Optional 5-field cron for recurring (e.g. '0 9 * * 1-5')
        event_id: Optional event ID to link this reminder to a calendar event
    """
    # Validate event_id if provided
    if event_id:
        event = await ctx.deps.event_repo.get_event(event_id, ctx.deps.user_id)
        if not event:
            raise ModelRetry(f"Event #{event_id} not found.")

    result = await _validate_and_create_trigger(
        ctx, name, "send_message", message, fire_at_iso, cron_expression
    )
    # TODO: set event_id on the created trigger (extend _validate_and_create_trigger)
    return result
```

### Step 4: Update BotDeps + DI wiring

**File(s)**: `src/ai/deps.py` (MODIFY), `src/main.py` (MODIFY)

Добавляем `event_repo` в `BotDeps`:

```python
# src/ai/deps.py — add field:
event_repo: Any = None  # EventRepository
```

```python
# src/main.py — wiring:
event_repository = EventRepository(session_factory)
# Pass to agent_service, command_handler, trigger_scheduler
```

### Step 5: Update system prompt

**File(s)**: `src/ai/prompts.py` (MODIFY)

Заменяем секцию `<triggers>` на `<calendar>`:

```python
# Replace lines 146-158 in SHARED_INSTRUCTIONS:
"""<calendar>
- You manage the user's calendar with three types of items:
  - **Events** (create_event) — blocks of time in the schedule. Meetings, appointments, deadlines.
    Not executed — they exist for reference. Can have linked reminders.
  - **Reminders** (create_reminder) — "tell me X at time Y". Sends exact text, no AI processing.
    Can be standalone or linked to an event (event_id).
  - **Auto-tasks** (create_task) — "do X at time Y". Wakes you up to think and act (web search, etc.).

- list_events — show upcoming events
- list_schedule — show active reminders and auto-tasks
- cancel_reminder — cancel a reminder/task by ID
- ALWAYS convert user's local time to UTC using their timezone
- If timezone is not set, ask for it first
- Common cron: daily 9am = '0 9 * * *', weekdays = '0 9 * * 1-5'
- When user describes a plan/meeting/appointment → create_event (+ optional reminders)
- When user says "напомни" → create_reminder
- When user needs proactive action (check weather, news) → create_task
- IMPORTANT: When user asks to do something LATER, ONLY create the trigger. Do NOT perform the action now.
</calendar>"""
```

### Step 6: Rename /triggers → /calendar bot command

**File(s)**: `src/bot/commands.py` (MODIFY), `src/main.py` (MODIFY)

Переименовываем команду и обогащаем вывод событиями:

```python
async def calendar_command(self, update, context):
    """Show user's calendar: upcoming events + active reminders/tasks."""
    user_id = update.effective_user.id
    if not await self._is_user_authorized(user_id):
        return

    events = await self.event_repo.get_user_events(user_id, from_date=now_utc)
    triggers = await self.trigger_repo.get_user_triggers(user_id, active_only=True)
    user = await self.user_repo.get_user(user_id)

    # Format events
    # Format triggers (as before, but with updated labels)
    # Send combined HTML response
```

В `src/main.py` — регистрация:
```python
application.add_handler(CommandHandler("calendar", command_handler.calendar_command))
# Keep /triggers as alias for backward compatibility
application.add_handler(CommandHandler("triggers", command_handler.calendar_command))
```

### Step 7: Webapp — API endpoints для events

**File(s)**: `src/webapp/routes.py` (MODIFY)

```python
# --- API: Events ---

@webapp_bp.route("/api/events")
def api_list_events():
    """List user's events in a date range."""
    from_str = request.args.get("from")  # ISO date
    to_str = request.args.get("to")      # ISO date
    db = _get_db()

    q = db.query(Event).filter(
        Event.user_id == g.webapp_user_id
    ).order_by(Event.start_at)

    if from_str:
        q = q.filter(Event.start_at >= datetime.fromisoformat(from_str))
    if to_str:
        q = q.filter(Event.start_at < datetime.fromisoformat(to_str))

    events = q.all()
    return jsonify([{
        "id": e.id,
        "title": e.title,
        "description": e.description[:200] if e.description else "",
        "start_at": e.start_at.isoformat(),
        "end_at": e.end_at.isoformat() if e.end_at else None,
        "all_day": e.all_day,
        "location": e.location,
    } for e in events])


@webapp_bp.route("/api/events", methods=["POST"])
def api_create_event():
    """Create event from Mini App."""
    data = request.get_json()
    title = (data.get("title") or "").strip()
    if not title or len(title) > 255:
        return jsonify({"error": "Title required (1-255 chars)"}), 400

    start_at = datetime.fromisoformat(data["start_at"])
    end_at = datetime.fromisoformat(data["end_at"]) if data.get("end_at") else None

    db = _get_db()
    event = Event(
        user_id=g.webapp_user_id, title=title,
        start_at=start_at, end_at=end_at,
        all_day=data.get("all_day", False),
        location=(data.get("location") or "").strip() or None,
        description=(data.get("description") or "").strip(),
    )
    db.add(event)
    db.commit()
    return jsonify({"ok": True, "id": event.id}), 201


@webapp_bp.route("/api/events/<int:event_id>", methods=["PUT"])
def api_update_event(event_id):
    """Update event fields."""
    db = _get_db()
    event = db.query(Event).filter(
        Event.id == event_id, Event.user_id == g.webapp_user_id
    ).first()
    if not event:
        return jsonify({"error": "Not found"}), 404

    data = request.get_json()
    for field in ("title", "description", "location", "all_day"):
        if field in data:
            setattr(event, field, data[field])
    if "start_at" in data:
        event.start_at = datetime.fromisoformat(data["start_at"])
    if "end_at" in data:
        event.end_at = datetime.fromisoformat(data["end_at"]) if data["end_at"] else None

    db.commit()
    return jsonify({"ok": True})


@webapp_bp.route("/api/events/<int:event_id>", methods=["DELETE"])
def api_delete_event(event_id):
    """Delete an event."""
    db = _get_db()
    event = db.query(Event).filter(
        Event.id == event_id, Event.user_id == g.webapp_user_id
    ).first()
    if not event:
        return jsonify({"error": "Not found"}), 404
    db.delete(event)
    db.commit()
    return jsonify({"ok": True})
```

### Step 8: Webapp — Calendar UI (frontend)

**File(s)**: `src/webapp/templates/webapp.html` (MODIFY)

Переименовываем таб "Напоминания" → "Календарь". Добавляем:
- Day strip (навигация по дням с точками-индикаторами)
- Timeline view: события + (опционально) напоминания/поручения
- Фильтры (чекбоксы: напоминания, поручения)
- Кнопка "+" для создания события
- Форма создания события (title, date, start/end time, all_day, location)

Ключевые JS функции:

```javascript
// State
let calendarDate = new Date(); // selected date
let calendarEvents = [];
let calendarTriggers = [];
let showReminders = false;
let showTasks = false;

async function loadCalendar() {
    // Compute week range for the day strip
    const weekStart = getWeekStart(calendarDate);
    const weekEnd = addDays(weekStart, 7);

    // Fetch events + triggers in parallel
    const [eventsRes, triggersRes] = await Promise.all([
        api(`/api/events?from=${weekStart.toISOString()}&to=${weekEnd.toISOString()}`),
        api('/api/triggers'),
    ]);
    calendarEvents = eventsRes;
    calendarTriggers = triggersRes;
    renderCalendar();
}

function renderCalendar() {
    // 1. Render day strip (7 days, dots under days with events)
    // 2. Filter to selected day
    // 3. Sort by time: events + (optional) reminders/tasks
    // 4. Render timeline cards
}
```

Tab icon меняется на calendar:
```html
<button data-tab="calendar" onclick="switchTab('calendar')">
    <svg><!-- calendar icon --></svg>
    <span>Календарь</span>
</button>
```

### Step 9: Update docs

**File(s)**: `docs/database.md` (MODIFY), `docs/mcp-tools.md` (MODIFY), `docs/triggers.md` (MODIFY), `docs/webapp.md` (MODIFY), `docs/telegram-handlers.md` (MODIFY), `CLAUDE.md` (MODIFY)

- `docs/database.md` — добавить таблицу `events`, обновить `scheduled_triggers` (event_id)
- `docs/mcp-tools.md` — переименованные tools + новые event tools
- `docs/triggers.md` — переименовать в `docs/calendar.md`, обновить содержание
- `docs/webapp.md` — обновить tabs, endpoints
- `docs/telegram-handlers.md` — `/calendar` вместо `/triggers`
- `CLAUDE.md` — обновить Project Structure, System Specifications table

---

## 5. File Change Summary

| File | Change | Description |
|------|--------|-------------|
| `src/database/migrations/006_events.sql` | **NEW** | DDL: events table + FK in triggers |
| `src/database/schema.sql` | **MODIFY** | Add events table, update triggers |
| `src/database/models.py` | **MODIFY** | Add `Event` model, add `event_id` FK to `ScheduledTrigger` |
| `src/database/repository.py` | **MODIFY** | Add `EventRepository` class |
| `src/tools/mcp_tools.py` | **MODIFY** | Rename 4 tools, add 4 event tools, add `_parse_datetime` helper |
| `src/ai/deps.py` | **MODIFY** | Add `event_repo` field to `BotDeps` |
| `src/ai/prompts.py` | **MODIFY** | Replace `<triggers>` with `<calendar>` section |
| `src/bot/commands.py` | **MODIFY** | Rename `triggers_command` → `calendar_command` |
| `src/main.py` | **MODIFY** | Wire `EventRepository`, register `/calendar`, add alias |
| `src/webapp/routes.py` | **MODIFY** | Add 4 event API endpoints |
| `src/webapp/templates/webapp.html` | **MODIFY** | Calendar UI (day strip + timeline) |
| `src/services/trigger_scheduler.py` | — | No changes |
| `docs/database.md` | **MODIFY** | Add events table |
| `docs/mcp-tools.md` | **MODIFY** | Update tool names |
| `docs/triggers.md` → `docs/calendar.md` | **RENAME+MODIFY** | Full rewrite |
| `docs/webapp.md` | **MODIFY** | Update tabs, endpoints |
| `docs/telegram-handlers.md` | **MODIFY** | `/calendar` command |
| `CLAUDE.md` | **MODIFY** | Project structure, spec table |

---

## 6. Configuration Changes

| Variable | Default | Description |
|----------|---------|-------------|
| `EVENT_MAX_PER_USER` | `100` | Max events per user |

Existing trigger config variables remain unchanged.

---

## 7. Edge Cases and Race Conditions

1. **Delete event with linked reminders**: ON DELETE SET NULL — reminders stay active but lose `event_id` reference. Agent informs user: "Event deleted, 2 linked reminders remain active."

2. **Create reminder for past event**: Validation only checks `fire_at_iso` (must be future). Event can be in the past (e.g., adding a note retroactively). This is intentional.

3. **Concurrent event creation**: Session-per-op pattern — no shared state. Two concurrent creates are independent. No uniqueness constraint on events (same user can have two events with the same title).

4. **Timezone and all-day events**: `all_day` events store `start_at` as midnight UTC of the event day. Frontend converts to user's local date for display. This matches the existing timezone handling pattern.

5. **Tool rename backward compatibility**: Old tool names disappear from agent. Existing triggers in DB are unaffected — they're identified by `action_type`, not tool name. No migration needed for existing data.

6. **Large calendar queries**: Index `idx_event_user_date(user_id, start_at)` covers the hot path. Webapp always queries with `from`/`to` range (1 week default).

---

## 8. Testing Plan

### Unit Tests
- [ ] `EventRepository.create_event` — basic creation, all fields stored correctly
- [ ] `EventRepository.get_user_events` — date range filtering, ordering by start_at
- [ ] `EventRepository.update_event` — partial update, user ownership check
- [ ] `EventRepository.delete_event` — cascading SET NULL on linked triggers
- [ ] `_parse_datetime` — valid ISO, Z suffix, timezone-aware, invalid input → ModelRetry
- [ ] `create_event` tool — validation (empty title, end < start)
- [ ] `create_reminder` tool — with and without event_id
- [ ] `list_schedule` — merged output of events + triggers

### Integration Tests
- [ ] Full flow: create event → create linked reminder → list_schedule → delete event → verify reminder persists
- [ ] Webapp: POST /api/events → GET /api/events → PUT → DELETE
- [ ] `/calendar` command — shows events and triggers

### Manual Testing
- [ ] Сказать Марте "Запиши обед с Леной завтра с 14 до 15" → event создан
- [ ] "Напомни за час до обеда" → reminder привязан к event
- [ ] "Что у меня на завтра?" → agent вызывает list_events, показывает расписание
- [ ] Мини-апп: таб "Календарь" → видны события на этой неделе
- [ ] Мини-апп: создание события через "+" → событие появляется в ленте

---

## 9. Risks and Mitigations

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| Tool rename сломает existing prompts in users' heads | Med | Low | Agent naturally adapts; old tool names were never visible to users |
| Calendar UI complexity in single HTML file | High | Med | Инкрементальная разработка: сначала день-вью, потом week strip |
| all_day timezone handling edge cases | Med | Med | Store as UTC midnight, convert to local in frontend. Document explicitly. |
| Agent confused between event/reminder/task | Low | Med | Clear docstrings with examples, explicit instructions in `<calendar>` block |
| webapp.html grows too large | Med | Low | Calendar JS is self-contained; can extract to separate file later |

---

## 10. Backward Compatibility

- **DB**: Additive change only — new table `events`, new nullable column `event_id` in triggers. No existing data migration needed. Old triggers work as before.
- **Scheduler**: Zero changes. Scheduler only reads `scheduled_triggers` — unaware of events.
- **Tools**: Tool names change (`create_trigger_reminder` → `create_reminder`). Since the agent discovers tools dynamically from `@agent.tool` decorators, this is seamless — no stored references to old names.
- **Bot command**: `/triggers` kept as alias → no user-facing breakage.
- **Webapp API**: `/api/triggers` endpoints preserved. New `/api/events` endpoints added.
- **System prompt**: `<triggers>` section replaced with `<calendar>`. Takes effect on next agent run.

Fully backward-compatible. Can deploy without downtime.

---

## 11. Future Enhancements (Out of Scope)

- **Повторяющиеся события** (rrule/RFC 5545) — recurring meetings, birthdays. Requires new `rrule` column, expansion logic, UI for editing occurrences. Deferred — triggers already handle recurring via cron.
- **Google Calendar sync** — bidirectional sync via Modular Connectors. Deferred — see [modular-connectors.md](../backlog/ideas/modular-connectors.md).
- **Event reminders auto-creation** — agent automatically suggests reminders when creating events ("Хочешь напоминание за 15 минут?"). Can be done via prompt instructions without code changes.
- **iCal export/import** — export user's calendar as .ics file. Useful for sharing and migration.
- **Week/month view in webapp** — current MVP is day view with day strip. Full week/month calendar is a significant UI effort.
- **Event categories/colors** — visual differentiation in calendar UI.
