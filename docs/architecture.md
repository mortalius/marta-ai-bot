# Architecture

## Overview

**Marta** — personal AI Telegram Bot powered by pydantic-ai with a shared `Agent` singleton and DB-backed message history.

Key capabilities:
- Per-user conversation history with sliding window (DB-persisted)
- Dynamic system prompt rebuilt on every agent call (persona + memory)
- Long-term memory (per-user facts, narrative summary, and episodic memories persisted in DB)
- Periodic reflection: extracts narrative and episodic memories from conversation history
- Background consolidation: old episodes are merged into semantic facts
- Image understanding (photos sent to bot)
- Voice message transcription (via OpenRouter, same model)
- YouTube video summarization (transcript extraction)
- Native agent tools: web search, weather, image search, scheduled triggers, notes, personas
- DB-based user authorization with admin dashboard
- Switchable personas (5 available) — take effect immediately, no session restart

## Project Structure

```
src/
├── main.py                     # Entry point, DI wiring, TelegramAIBot class
├── utils/
│   ├── config.py               # Config dataclass, env vars, singleton
│   ├── logger.py               # Colored console + file logging
│   ├── formatter.py            # Markdown → Telegram HTML conversion
│   └── telegram.py             # Shared message sending utility
├── database/
│   ├── schema.sql              # PostgreSQL DDL (all tables, indexes, triggers)
│   ├── migrations/             # Incremental SQL migrations (when needed)
│   ├── engine.py               # Async + sync engine factories (asyncpg, psycopg2)
│   ├── models.py               # SQLAlchemy ORM (8 tables, TIMESTAMPTZ, JSONB, CHECK constraints)
│   └── repository.py           # Async repository pattern (8 repos + DatabaseManager, session-per-op)
├── ai/
│   ├── agent.py                # create_agent() factory, @agent.instructions, tool registration
│   ├── deps.py                 # BotDeps dataclass (dependency injection container)
│   ├── prompts.py              # System prompt builder, guardrails, shared instructions
│   └── personas/               # Persona .md files (marta, professional, rebel, philosopher, chaos)
├── bot/
│   ├── handlers.py             # Telegram message handlers (text + photo + voice)
│   ├── commands.py             # /start, /help, /memory, /stats, /reset, /triggers, /notes
│   └── message_buffer.py       # Per-user debounce (merge rapid-fire messages)
├── services/
│   ├── session_manager.py      # HistoryManager — per-user message history cache + async DB persistence
│   ├── agent_service.py        # Main orchestrator (query → agent.iter() → response with progress tracking)
│   ├── progress_tracker.py     # Tool progress emoji tracker for Telegram status messages
│   ├── streaming_responder.py  # Streaming text via sendMessageDraft with editMessageText fallback
│   ├── approval_manager.py     # Tool approval via Telegram inline buttons
│   ├── trigger_scheduler.py    # Background scheduler for proactive triggers
│   ├── reflection_service.py   # Reflection: narrative + episodic memory extraction
│   └── consolidation_service.py  # Consolidation: old episodes → semantic facts
├── tools/
│   ├── locks.py                # Per-user asyncio.Lock for concurrent tool serialization
│   └── mcp_tools.py            # Native @agent.tool functions (16 tools)
├── admin/
│   ├── app.py                  # Flask app factory (accepts sync session factory)
│   ├── auth.py                 # Session-based auth decorator
│   ├── routes.py               # Admin routes (users CRUD, approve/block)
│   └── templates/              # Bootstrap 5 templates
└── webapp/
    ├── __init__.py             # Telegram Mini App package
    ├── auth.py                 # HMAC validation of Telegram WebApp initData
    ├── routes.py               # Flask Blueprint with JSON API endpoints
    └── templates/
        └── webapp.html         # Single-page Mini App (HTML + CSS + JS)
```

## Core Architecture

### OpenRouter Provider

All models are accessed via [OpenRouter](https://openrouter.ai), configured with `OPENROUTER_API_KEY` and `OPENROUTER_MODEL`. This gives access to models from multiple vendors (Claude, Grok, Gemini, etc.) through a single API.

Two model roles:
1. **Main model** (`OPENROUTER_MODEL`) — chat + tool calling
2. **Summary model** (`OPENROUTER_SUMMARY_MODEL`, optional) — used by Reflection and Consolidation background services. Falls back to main model if not set.

### Agent Singleton

A single `Agent[BotDeps]` instance is created at startup via `create_agent()` in `src/ai/agent.py`. The agent is shared across all users — per-user state comes from:

1. **`BotDeps`** — dataclass injected into every `agent.run()` call, carrying user ID, repos, config, and runtime context
2. **`message_history`** — per-user conversation history loaded by `HistoryManager`
3. **`@agent.instructions`** — dynamic callback that rebuilds the system prompt from the user's current persona and memory on every call

```python
agent = Agent("openrouter:{model}", deps_type=BotDeps)

@agent.instructions
def build_instructions(ctx: RunContext[BotDeps]) -> str:
    # Reads persona + memory fresh on every run()
    return build_system_prompt(user, memory_text, persona_name)
```

### Tool Registration

Tools are registered as native `@agent.tool` functions in `src/tools/mcp_tools.py` via `register_tools(agent)`. Each tool receives `RunContext[BotDeps]` with access to all repos and config. Conditional tool visibility is handled via `prepare` callbacks (e.g., `web_search` is hidden when `TAVILY_API_KEY` is not set).

### Dependency Injection

All services are wired manually in `src/main.py` → `TelegramAIBot.initialize()`:

```
create_async_db(database_url) → (async_engine, session_factory)
  → DatabaseManager(engine, session_factory)
  → All repositories share same session_factory (session-per-operation, no shared state)
    → UserRepository, ConversationRepository, UserMemoryRepository,
      TriggerRepository, NoteRepository, MessageHistoryRepository,
      NarrativeRepository, EpisodeRepository
      → create_agent(config) → Agent[BotDeps]
      → HistoryManager(config, user_repo, memory_repo, history_repo)
        → AgentService(config, agent, history_manager, conversation_repo, user_repo, session_factory)
            ._reflection_service = ReflectionService(..., session_factory)
            ._narrative_repo, ._episode_repo = wired for BotDeps
          → create_message_handler(agent_service, user_repo, config, message_buffer)
          → create_command_handler(user_repo, memory_repo, conversation_repo, config, ...)
      → TriggerScheduler(config, bot, agent, repos...) — same session_factory
      → ConsolidationService(config, episode_repo, memory_repo, user_repo, session_factory)

create_sync_db(admin_database_url) → (sync_engine, sync_session_factory)
  → admin Flask app (singleton factory, not per-request engine creation)
```

### BotDeps (Dependency Container)

`BotDeps` (`src/ai/deps.py`) is a dataclass passed to every `agent.run()` call. Tools access it via `ctx.deps`:

| Field | Type | Purpose |
|---|---|---|
| `user_id` | `int` | Telegram user ID |
| `username` / `first_name` | `Optional[str]` | Telegram user metadata |
| `memory_repo` | `UserMemoryRepository` | Long-term memory CRUD |
| `trigger_repo` | `TriggerRepository` | Scheduled trigger CRUD |
| `user_repo` | `UserRepository` | User settings (persona, timezone) |
| `note_repo` | `NoteRepository` | Personal notes CRUD |
| `narrative_repo` | `NarrativeRepository` | Narrative memory (optional) |
| `episode_repo` | `EpisodeRepository` | Episodic memory (optional) |
| `config` | `Config` | Application configuration |
| `history_manager` | `HistoryManager` | For persona switch context preservation |
| `bot` / `chat_id` | Telegram Bot / int | For direct-send tools (show_note) |
| `user_timezone` | `Optional[str]` | IANA timezone for time display |
| `tavily_api_key` | `Optional[str]` | Web search API key |
| `web_fetch_max_length` | `int` | Max chars for web_fetch tool |

## Message Flow

### Text Message
```
Telegram update
  → handlers.handle_message()
    → user_repo.get_or_create_user()
    → user_repo.is_user_allowed() (DB auth check)
    → MessageBuffer.add_message() (debounce + merge)
      → [timer expires] → _process_buffered()
        → agent_service.process_message(text)
          → history_manager.get_message_history(user_id)
          → ToolProgressTracker.start() → starts typing indicator loop
          → agent.iter(user_prompt, deps=BotDeps, message_history=history)
            → on each CallToolsNode: tracker.track_tool() → sends/updates emoji status
          → ToolProgressTracker.finish() → stops typing, deletes status message
          → history_manager.save_message_history(user_id, result.all_messages())
          → conversation_repo.add_message() (backup + analytics)
        → _send_response_with_images()
          → extract_image_markers()
          → markdown_to_telegram_html() + split_html_message()
          → reply_text(parse_mode="HTML") (fallback to plain text)
          → _send_image() for each image (3-tier fallback)
        → _maybe_launch_context_init() (persona switch follow-up)
```

### Text Message (Streaming — `STREAMING_ENABLED=true`)
```
Telegram update
  → handlers.handle_message()
    → user_repo.get_or_create_user()
    → user_repo.is_user_allowed() (DB auth check)
    → MessageBuffer.add_message() (debounce + merge)
      → [timer expires] → _process_buffered()
        → agent_service.process_message(text, bot=bot, chat_id=chat_id)
          → history_manager.get_message_history(user_id)
          → StreamingResponder.start() → starts typing indicator loop
          → agent.run_stream_events(user_prompt, deps=BotDeps, message_history=history)
            → FunctionToolCallEvent: responder.track_tool() → updates emoji status
            → PartDeltaEvent + TextPartDelta: responder.append_text_delta()
              → [first delta] deletes tool msg → starts sendMessageDraft / editMessageText
              → [subsequent deltas] rate-limited draft/edit updates (~500ms)
            → AgentRunResultEvent: captures result
          → StreamingResponder.finalize(result.output)
            → extract_image_markers() + markdown_to_telegram_html() + split_html_message()
            → send_message(HTML) replaces draft, additional chunks as new messages
            → send images (3-tier fallback)
          → history_manager.save_message_history(user_id, result.all_messages())
          → returns {"response": ..., "streamed": True}
        → [streamed=True] skip _send_response_with_images() (already sent by responder)
        → _maybe_launch_context_init() (persona switch follow-up)
```

### Photo Message
```
Telegram update (photo)
  → handlers.handle_message()
    → _process_direct() (bypasses buffer)
      → download photo as bytes
      → agent_service.process_message(image_data=bytes)
        → agent.run([BinaryContent(data=...), text], message_history=history)
      → _send_response_with_images()
```

### Voice Message
```
Telegram update (voice/audio)
  → handlers.handle_voice()
    → download .ogg bytes from Telegram
    → _transcribe_audio() → OpenRouter (base64 audio content part, main model)
    → agent_service.process_message("[Голосовое сообщение]: {text}")
    → _send_response_with_images()
```

### Proactive Trigger (no incoming message)
```
TriggerScheduler._run_loop() (every 30s)
  → trigger_repo.get_due_triggers(now_utc)
    → for each due trigger:
      → set fire_status = "firing"
      → send_message: send_formatted_message(bot, user_id, payload)
      → agent_process: agent.run(payload, deps=BotDeps, message_history=[], instructions=custom_prompt)
      → mark_fired() → compute next fire (if recurring)
```

## Lifecycle

### Startup
1. `Config.from_env()` + `validate()`
2. `setup_logger()`
3. `create_async_db()` → `DatabaseManager` → `create_tables()`
4. Repositories (all share `session_factory`) → `create_agent()` → `HistoryManager` → `AgentService`
5. Register Telegram handlers (commands + messages + voice)
6. `create_sync_db()` → Start admin dashboard + WebApp in daemon thread (if enabled)
7. Register Mini App Menu Button via `set_chat_menu_button` (if `WEBAPP_URL` set)
8. `application.start()` + `start_polling()`
9. Start `TriggerScheduler` (if enabled) — crash recovery + background loop
10. Start `ConsolidationService` (if enabled) — periodic episode → fact consolidation

### Shutdown (signal handler → `shutdown()`)
1. Stop `TriggerScheduler` (cancel background task)
2. Stop `ConsolidationService` (cancel background task)
3. `await history_manager.close_all()` — flush all cached message histories to DB
4. `message_buffer.cancel_all()` — cancel pending debounce timers
5. `updater.stop()` → `application.stop()` → `application.shutdown()`
6. `await async_engine.dispose()` — close async connection pool
7. `sync_engine.dispose()` — close sync connection pool (admin)

## Tool Progress Tracking

When the agent processes a message, a `ToolProgressTracker` shows real-time emoji status in the Telegram chat:

1. **Start**: Starts a background typing indicator loop (`send_chat_action("typing")` every 4s)
2. **Tool calls**: As `agent.iter()` yields `CallToolsNode` nodes, each `ToolCallPart` triggers an emoji status message (e.g., `🌤 гляжу в окно...`, `🌤🔍 шуршу по интернету...`). The message is created on the first tool call.
3. **Finish**: Typing loop is cancelled and the status message is deleted once the agent completes (in a `finally` block)

Key properties:
- **Non-blocking**: All Telegram API errors are caught and logged — the tracker never breaks the main flow
- **Rate-limited**: Minimum 1 second between message edits to respect Telegram API limits
- **Lazy status message**: Tool emoji message only appears when tools are actually called
- **Optional**: Tracker is only created when `bot` and `chat_id` are available (skipped for trigger context)
- **Centralized**: Uses `agent.iter()` graph iteration instead of decorating individual tools

Emoji mapping is defined in `TOOL_EMOJI_MAP` in `src/services/progress_tracker.py`.

### Streaming Mode (`STREAMING_ENABLED=true`)

When streaming is enabled, `StreamingResponder` replaces `ToolProgressTracker` and handles both tool progress and text streaming:

1. **Tool phase**: Same emoji-based progress messages as `ToolProgressTracker` (edit-based)
2. **Text phase**: On first text delta, deletes tool message and starts streaming via `sendMessageDraft()` (animated draft bubble) or `editMessageText()` (fallback)
3. **Finalize**: Sends `send_message()` with formatted HTML — draft disappears, regular message appears
4. **Fallback**: If `sendMessageDraft` fails (e.g. bot doesn't have forum topic mode), automatically switches to `editMessageText` with cursor `▌` for all subsequent updates
5. **Rate limiting**: 500ms for draft updates, 1s for editMessageText updates

Streaming is disabled for: image messages, trigger context (no bot/chat_id), and when `STREAMING_ENABLED=false`.

## Error Handling
- **Telegram**: Global error handler in `TelegramAIBot._error_handler()` — logs + sends generic message to user
- **Agent errors**: Caught in `AgentService.process_message()`, re-raised to handler which sends user-friendly message
- **Tool errors**: Tools raise `ModelRetry` for recoverable errors (agent retries with the error message)
- **User-facing**: Generic error messages in Russian (technical details logged only)
- **HTML fallback**: If Telegram rejects formatted HTML, bot falls back to plain text

## Detailed Specs

| System | Doc |
|---|---|
| Configuration & env vars | [config.md](config.md) |
| Database schema & repositories | [database.md](database.md) |
| User authorization flow | [authorization.md](authorization.md) |
| Persona & system prompt | [persona-and-prompts.md](persona-and-prompts.md) |
| Message history & sessions | [session-management.md](session-management.md) |
| Tools (native @agent.tool) | [mcp-tools.md](mcp-tools.md) |
| Telegram handlers & commands | [telegram-handlers.md](telegram-handlers.md) |
| Message buffer (debounce) | [message-buffer.md](message-buffer.md) |
| Response formatting | [formatting.md](formatting.md) |
| Scheduled triggers | [triggers.md](triggers.md) |
| Tool progress tracking | [progress-tracking.md](progress-tracking.md) |
| Admin dashboard | [admin-dashboard.md](admin-dashboard.md) |
| Telegram Mini App (WebApp) | [designdocs/design_telegram_mini_app.md](designdocs/design_telegram_mini_app.md) |
| Logging | [logging.md](logging.md) |
