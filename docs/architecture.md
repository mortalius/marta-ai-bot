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
- Voice message transcription (via Nexara API)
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
│   ├── models.py               # SQLAlchemy ORM (8 tables)
│   └── repository.py           # Repository pattern (8 repos + DatabaseManager)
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
│   ├── session_manager.py      # HistoryManager — per-user message history cache + DB persistence
│   ├── agent_service.py        # Main orchestrator (query → agent.iter() → response with progress tracking)
│   ├── progress_tracker.py     # Tool progress emoji tracker for Telegram status messages
│   ├── trigger_scheduler.py    # Background scheduler for proactive triggers
│   ├── reflection_service.py   # Reflection: narrative + episodic memory extraction
│   └── consolidation_service.py  # Consolidation: old episodes → semantic facts
├── tools/
│   └── mcp_tools.py            # Native @agent.tool functions (16 tools)
└── admin/
    ├── app.py                  # Flask app factory
    ├── auth.py                 # Session-based auth decorator
    ├── routes.py               # Admin routes (users CRUD, approve/block)
    └── templates/              # Bootstrap 5 templates
```

## Core Architecture

### OpenRouter Provider

All models are accessed via [OpenRouter](https://openrouter.ai), configured with `OPENROUTER_API_KEY` and `OPENROUTER_MODEL`. This gives access to models from multiple vendors (Claude, Grok, Gemini, etc.) through a single API.

Two model roles:
1. **Main model** (`OPENROUTER_MODEL`) — chat + tool calling
2. **Summary model** (`OPENROUTER_SUMMARY_MODEL`, optional) — lightweight summaries for context preservation on persona switch. Falls back to main model if not set.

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
DatabaseManager → session
  → UserRepository, ConversationRepository, UserMemoryRepository,
    TriggerRepository, NoteRepository, MessageHistoryRepository,
    NarrativeRepository, EpisodeRepository
    → create_agent(config) → Agent[BotDeps]
    → HistoryManager(config, user_repo, memory_repo, history_repo)
      → AgentService(config, agent, history_manager, conversation_repo, user_repo)
          ._reflection_service = ReflectionService(...)
          ._narrative_repo, ._episode_repo = wired for BotDeps
        → create_message_handler(agent_service, user_repo, config, message_buffer)
        → create_command_handler(user_repo, memory_repo, conversation_repo, config, history_manager, trigger_repo, note_repo)
    → ReflectionService(config, conversation_repo, narrative_repo, episode_repo, user_repo)

DatabaseManager → scheduler_session (SEPARATE session to avoid SQLAlchemy race conditions)
  → scheduler repos (TriggerRepository, UserRepository, UserMemoryRepository,
    ConversationRepository, NoteRepository, NarrativeRepository, EpisodeRepository)
    → TriggerScheduler(config, bot, agent, scheduler_repos..., narrative_repo, episode_repo)
    → ConsolidationService(config, episode_repo, memory_repo, user_repo)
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
          → ToolProgressTracker.start() → sends 💭 to chat
          → agent.iter(user_prompt, deps=BotDeps, message_history=history)
            → on each CallToolsNode: tracker.track_tool() → updates emoji status
          → ToolProgressTracker.finish() → deletes status message
          → history_manager.save_message_history(user_id, result.all_messages())
          → conversation_repo.add_message() (backup + analytics)
        → _send_response_with_images()
          → extract_image_markers()
          → markdown_to_telegram_html() + split_html_message()
          → reply_text(parse_mode="HTML") (fallback to plain text)
          → _send_image() for each image (3-tier fallback)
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
    → _transcribe_audio() → Nexara API (POST multipart)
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
3. `DatabaseManager` → `create_tables()` + `run_migrations()`
4. Repositories → `create_agent()` → `HistoryManager` → `AgentService`
5. Register Telegram handlers (commands + messages + voice)
6. Start admin dashboard in daemon thread (if enabled)
7. `application.start()` + `start_polling()`
8. Start `TriggerScheduler` (if enabled) — crash recovery + background loop
9. Start `ConsolidationService` (if enabled) — periodic episode → fact consolidation

### Shutdown (signal handler → `shutdown()`)
1. Stop `TriggerScheduler` (cancel background task)
2. Stop `ConsolidationService` (cancel background task)
3. `history_manager.close_all()` — flush all cached message histories to DB
3. `message_buffer.cancel_all()` — cancel pending debounce timers
4. `updater.stop()` → `application.stop()` → `application.shutdown()`
5. Close DB sessions (main + scheduler)

## Tool Progress Tracking

When the agent processes a message, a `ToolProgressTracker` shows real-time emoji status in the Telegram chat:

1. **Start**: Sends a `💭` (thinking) message before agent iteration begins
2. **Tool calls**: As `agent.iter()` yields `CallToolsNode` nodes, each `ToolCallPart` triggers an emoji update (e.g., `🌤 checking weather...`, `🌤🔍 searching the web...`)
3. **Finish**: The status message is deleted once the agent completes (in a `finally` block)

Key properties:
- **Non-blocking**: All Telegram API errors are caught and logged — the tracker never breaks the main flow
- **Rate-limited**: Minimum 1 second between message edits to respect Telegram API limits
- **Optional**: Tracker is only created when `bot` and `chat_id` are available (skipped for trigger context)
- **Centralized**: Uses `agent.iter()` graph iteration instead of decorating individual tools

Emoji mapping is defined in `TOOL_EMOJI_MAP` in `src/services/progress_tracker.py`.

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
| Logging | [logging.md](logging.md) |
