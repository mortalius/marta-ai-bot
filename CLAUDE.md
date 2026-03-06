# CLAUDE.md

This file is the **source of truth** about the project architecture and conventions for Claude Code.

## IMPORTANT: Verify Before Implementing

**When integrating with external APIs or libraries, ALWAYS check the official documentation first.** Do not guess parameter names, formats, or values from memory - look them up. This applies to:
- API request/response formats (OpenRouter, Telegram, etc.)
- Library constructor parameters (pydantic-ai Agent, model_settings, etc.)
- Provider-specific features (reasoning tokens, caching, tool calling schemas)

Use `WebFetch` or `WebSearch` to read the actual docs before writing integration code.

## IMPORTANT: Prefer Structured Output

**When an LLM call expects a specific data structure, use pydantic-ai `output_type` with a Pydantic model** instead of prompting for JSON and parsing manually. This applies to:
- Background LLM calls (reflection, consolidation, summarization)
- Any `Agent()` that returns data rather than free-form text

Benefits: schema-validated output, no manual `json.loads` / markdown fence stripping, no `JSONDecodeError` handling. Field descriptions in the Pydantic model serve as format instructions — keep the text prompt focused on the *task*, not the *format*.

Example: see `ReflectionOutput` in `src/services/reflection_service.py`.

## IMPORTANT: Read Specs Before Modifying Code

**Before modifying any source file, ALWAYS read the corresponding spec doc from the System Specifications table below.** Look up the file you're about to change in the "Key Files" column and read the linked doc first. This ensures you understand the existing design, constraints, and conventions. If a file appears in multiple rows, read all relevant docs.

## IMPORTANT: Update Lessons Learned

**After fixing bugs, discovering non-obvious gotchas, or correcting a wrong approach — add a brief entry to [.claude/lessons-learned.md](.claude/lessons-learned.md).** Describe what was done wrong, what the correct approach is, and (optionally) which file/system it relates to. This prevents repeating the same mistakes across sessions.

## IMPORTANT: Documentation Maintenance

**When making any code changes, ALWAYS update the relevant documentation in `docs/`.** This includes:
- Adding/modifying functions, classes, or methods → update the corresponding spec doc
- Adding new env vars → update [docs/config.md](docs/config.md)
- Adding new MCP tools → update [docs/mcp-tools.md](docs/mcp-tools.md)
- Changing DB schema → update [docs/database.md](docs/database.md)
- Adding new bot commands → update [docs/telegram-handlers.md](docs/telegram-handlers.md)
- Adding new files/modules → update this file's Project Structure and [docs/architecture.md](docs/architecture.md)

If a change spans multiple systems, update all affected docs. Outdated documentation is worse than no documentation.

## Design Docs

Technical design documents for features are stored in `docs/designdocs/`. These contain implementation plans, architecture decisions, and detailed specifications created during feature planning.

## Backlog Management

Ideas, bugs, and research topics that come up during conversations but aren't immediately actionable are tracked in `docs/backlog/`.

**Directory structure:**
- `docs/backlog/ideas/` - new features, enhancements, improvements
- `docs/backlog/bugs/` - known bugs, issues to fix
- `docs/backlog/research/` - technical investigations, architecture explorations, tool evaluations

**File naming:** kebab-case descriptive names (e.g., `voice-command-support.md`, `memory-leak-on-reconnect.md`)

**Template:**
```markdown
# Title
> Status: open | in-progress | done

## Description
...
```

**Behaviors:**
- Proactively suggest saving to backlog when a conversation discusses a feature idea, bug, or technical question that won't be implemented right now
- Check backlog at start of related new tasks - the item may already be described
- Update status when a backlog item gets implemented
- Don't force it - only suggest when genuinely useful

## Concepts

Human-readable documentation describing key concepts and systems in plain language — no deep technical details, just how things work from the user's perspective. Located in `docs/concepts/`.

| Concept | Doc |
|---------|-----|
| Memory (4 layers, reflection, consolidation) | [docs/concepts/memory.md](docs/concepts/memory.md) |
| Personas (characters, switching) | [docs/concepts/personas.md](docs/concepts/personas.md) |
| Calendar (events, reminders, tasks) | [docs/concepts/calendar.md](docs/concepts/calendar.md) |
| Notes (personal text storage, labels) | [docs/concepts/notes.md](docs/concepts/notes.md) |
| Conversation (message flow, tools, progress) | [docs/concepts/conversation.md](docs/concepts/conversation.md) |

## Overview

**Marta** — personal AI Telegram Bot powered by pydantic-ai (`pydantic-ai`) with multi-layer memory architecture (working/narrative/episodic/semantic), image support, voice message transcription, YouTube video summarization, scheduled triggers, and switchable personas. Default female persona ("Marta") with 5 available personas. Single Agent singleton shared across all users, with per-user DB-persisted message history (windowed). Background services: Reflection (narrative + episodic extraction) and Consolidation (old episodes → semantic facts). Native `@agent.tool` tools for web search/weather/memory/YouTube transcripts/triggers/personas. DB-based user authorization with admin dashboard.

## Quick Start

```bash
uv venv .venv && source .venv/bin/activate
uv pip install -r requirements.txt
cp .env.example .env  # Set TELEGRAM_BOT_TOKEN and ANTHROPIC_API_KEY
python -m src.main
```

> **Note:** Always use `uv` for virtual environment management and package installation (not `pip` or `python -m venv`).

## Project Structure

```
docs/
├── concepts/                   # Human-readable concept docs (calendar, etc.)
├── designdocs/                 # Technical design documents for features
├── backlog/
│   ├── ideas/                  # New features, enhancements
│   ├── bugs/                   # Known bugs, issues to fix
│   └── research/               # Technical investigations, tool evaluations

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
│   ├── models.py               # SQLAlchemy ORM (9 tables: TIMESTAMPTZ, JSONB, CHECK constraints)
│   └── repository.py           # Async repository pattern (9 repos + DatabaseManager, session-per-op)
├── ai/
│   ├── agent.py                # Agent singleton factory (create_agent, dynamic instructions)
│   ├── deps.py                 # BotDeps dataclass - DI container for agent tools
│   ├── prompts.py              # System prompt builder, guardrails, shared instructions
│   └── personas/               # Persona .md files (marta, professional, rebel, philosopher, chaos)
├── bot/
│   ├── handlers.py             # Telegram message handlers (text + photo + voice)
│   ├── commands.py             # /start, /help, /memory, /stats, /reset, /calendar (/triggers alias), /notes
│   └── message_buffer.py       # Per-user debounce (merge rapid-fire messages)
├── services/
│   ├── session_manager.py      # HistoryManager - per-user message history with async DB persistence
│   ├── agent_service.py        # Main orchestrator (query → response via pydantic-ai Agent)
│   ├── progress_tracker.py     # Tool progress emoji tracker for Telegram status messages
│   ├── streaming_responder.py  # Streaming text via sendMessageDraft with editMessageText fallback
│   ├── approval_manager.py     # Tool approval via Telegram inline buttons
│   ├── trigger_scheduler.py    # Background scheduler for proactive triggers
│   ├── reflection_service.py   # Reflection: narrative + episodic memory extraction from conversations
│   └── consolidation_service.py  # Consolidation: old episodes (>90d) → semantic memory facts
├── tools/
│   ├── locks.py                # Per-user asyncio.Lock for concurrent tool serialization
│   └── mcp_tools.py            # Native @agent.tool tools (20 tools: +4 event tools, renamed trigger tools)
├── admin/
│   ├── app.py                  # Flask app factory (accepts sync session factory)
│   ├── auth.py                 # Session-based auth decorator
│   ├── routes.py               # Admin routes (uses singleton session factory)
│   └── templates/              # Bootstrap 5 templates
└── webapp/
    ├── __init__.py             # Telegram Mini App package
    ├── auth.py                 # HMAC validation of Telegram WebApp initData
    ├── routes.py               # Flask Blueprint with JSON API endpoints
    ├── static/
    │   ├── css/
    │   │   └── webapp.css      # Extracted styles
    │   └── js/
    │       ├── timezones.js    # TIMEZONE_DATA constant
    │       ├── core.js         # State, API wrapper, utilities, tg globals
    │       ├── home.js         # Home/dashboard tab
    │       ├── calendar.js     # Calendar tab
    │       ├── notes.js        # Notes + labels tab
    │       ├── memory.js       # Memory tab
    │       ├── profile.js      # Profile + persona + tz + changelog
    │       └── main.js         # Entry point: imports, window bindings, init
    └── templates/
        └── webapp.html         # Slim HTML skeleton (~95 lines)
```

## System Specifications

Detailed docs for each subsystem. **You MUST read the linked doc before modifying any file listed in the "Key Files" column.**

| System                        | Doc                                                        | Key Files                                                                                               |
| ----------------------------- | ---------------------------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| Architecture & message flow   | [docs/architecture.md](docs/architecture.md)               | `src/main.py`, `src/services/agent_service.py`                                                          |
| Configuration & env vars      | [docs/config.md](docs/config.md)                           | `src/utils/config.py`                                                                                   |
| Database schema & repos       | [docs/database.md](docs/database.md)                       | `src/database/engine.py`, `src/database/models.py`, `src/database/repository.py`                        |
| User authorization            | [docs/authorization.md](docs/authorization.md)             | `src/database/repository.py`, `src/bot/handlers.py`                                                     |
| Persona & system prompt       | [docs/persona-and-prompts.md](docs/persona-and-prompts.md) | `src/ai/prompts.py`, `src/ai/personas/`, `src/ai/agent.py`                                              |
| Memory services (impl)        | [docs/memory-services.md](docs/memory-services.md)         | `src/services/reflection_service.py`, `src/services/consolidation_service.py`                           |
| Agent & history management    | [docs/session-management.md](docs/session-management.md)   | `src/ai/agent.py`, `src/ai/deps.py`, `src/services/session_manager.py`                                  |
| Tools                         | [docs/mcp-tools.md](docs/mcp-tools.md)                     | `src/tools/mcp_tools.py`, `src/tools/locks.py`                                                          |
| Telegram handlers & commands  | [docs/telegram-handlers.md](docs/telegram-handlers.md)     | `src/bot/handlers.py`, `src/bot/commands.py`                                                            |
| Message buffer (debounce)     | [docs/message-buffer.md](docs/message-buffer.md)           | `src/bot/message_buffer.py`                                                                             |
| Response formatting           | [docs/formatting.md](docs/formatting.md)                   | `src/utils/formatter.py`, `src/utils/telegram.py`                                                       |
| Calendar (events, reminders, tasks) | [docs/triggers.md](docs/triggers.md)               | `src/database/models.py`, `src/tools/mcp_tools.py`, `src/services/trigger_scheduler.py`                 |
| Tool progress & approval      | [docs/progress-tracking.md](docs/progress-tracking.md)     | `src/services/progress_tracker.py`, `src/services/approval_manager.py`, `src/services/agent_service.py` |
| Admin dashboard               | [docs/admin-dashboard.md](docs/admin-dashboard.md)         | `src/admin/`                                                                                            |
| Logging                       | [docs/logging.md](docs/logging.md)                         | `src/utils/logger.py`                                                                                   |
| Telegram Mini App (WebApp)  | [docs/webapp.md](docs/webapp.md)                           | `src/webapp/`, `src/main.py`                                                                            |
| Deployment (Docker + systemd) | [docs/deployment.md](docs/deployment.md)                   | `Dockerfile`, `justfile`                                                                                |

## Common Tasks

### Adding a New Bot Command
1. Add handler in `src/bot/commands.py` as `async def`
2. Register in `src/main.py`: `application.add_handler(CommandHandler('name', handler))`
3. Update `/help` command text in `commands.py`
4. Update [docs/telegram-handlers.md](docs/telegram-handlers.md)

### Adding a New Tool
1. Add `@agent.tool` decorated async function inside `register_tools()` in `src/tools/mcp_tools.py`
2. First parameter must be `ctx: RunContext[BotDeps]`; access deps via `ctx.deps`
3. Use `ModelRetry` for recoverable errors (agent will retry with the error message)
4. Update [docs/mcp-tools.md](docs/mcp-tools.md)

### Adding a New Env Var
1. Add field to `Config` dataclass in `src/utils/config.py`
2. Add to `Config.from_env()` parsing
3. Add validation if needed in `Config.validate()`
4. Update [docs/config.md](docs/config.md)

### Adding a New Persona
1. Create `src/ai/personas/{name}.yaml` with all fields (name, emoji, description, role, goal, backstory, style)
2. Restart the bot (PERSONAS cache is loaded at import time)
3. Update [docs/persona-and-prompts.md](docs/persona-and-prompts.md)

### Modifying Memory Behavior
- **Prompt**: Edit `SHARED_INSTRUCTIONS` in `src/ai/prompts.py`
- **Tools**: Modify `remember_fact`/`replace_memory` in `src/tools/mcp_tools.py`
- Update [docs/persona-and-prompts.md](docs/persona-and-prompts.md) and [docs/mcp-tools.md](docs/mcp-tools.md)

### Modifying DB Schema
1. Update model in `src/database/models.py`
2. Update DDL in `src/database/schema.sql`
3. Update repository if needed in `src/database/repository.py`
4. Update [docs/database.md](docs/database.md)

## Slash Commands

| Command | Description | Output |
| ------- | ----------- | ------ |
| `/webapp-preview` | Generate standalone HTML mock of the Telegram Mini App with test data for visual evaluation in a browser | `scripts/webapp-preview.html` |
| `/marta-deploy` | Deploy bot to Railway: check changes, sync env vars if needed, build+push+redeploy | — |
| `/marta-changelog` | Сгенерировать краткий changelog для пользователей на русском из git-истории | — |

## Key Gotchas

- **PostgreSQL required**: Database is PostgreSQL with async SQLAlchemy (asyncpg). Schema DDL in `src/database/schema.sql`.
- **Two database URLs**: `DATABASE_URL` (asyncpg, for bot) and `ADMIN_DATABASE_URL` (psycopg2, for Flask admin) must point to the same PG database
- **Session-per-operation**: Each async repository method creates its own session — no shared session state between calls
- **`updated_at` via PG triggers**: Models do NOT use SQLAlchemy `onupdate` — the PostgreSQL trigger `update_updated_at()` is the sole mechanism
- **Per-user locks**: Memory-mutating tools use `get_user_lock()` from `src/tools/locks.py` to prevent concurrent read-write races
- **Admin password**: If not set, random one generated and printed to console at startup
- **User approval**: New users registered but NOT approved by default
- **Agent singleton**: One `pydantic_ai.Agent` instance is shared across all users - per-user state is injected via `BotDeps` at each `agent.run()` call
- **Dynamic instructions**: System prompt (persona + memory) is rebuilt on every run via `@agent.instructions`, so persona/memory changes take effect immediately
- **Message history windowing**: `HistoryManager` keeps the last N messages (configurable via `HISTORY_MAX_MESSAGES`); older messages are trimmed on save. Tool parts (ToolCallPart/ToolReturnPart) are stripped from messages older than 20 to save tokens.
- **Reflection runs in background**: Triggered automatically after every N messages (configurable via `MEMORY_REFLECTION_INTERVAL_MESSAGES`). Runs as `asyncio.create_task` — does not block the user response.
- **Consolidation runs on a loop**: Background service that converts episodes older than 90 days into semantic memory facts, runs every 24h (configurable).

See individual spec docs for system-specific gotchas.
