# CLAUDE.md

This file is the **source of truth** about the project architecture and conventions for Claude Code.

## IMPORTANT: Documentation Maintenance

**When making any code changes, ALWAYS update the relevant documentation in `docs/`.** This includes:
- Adding/modifying functions, classes, or methods → update the corresponding spec doc
- Adding new env vars → update [docs/config.md](docs/config.md)
- Adding new MCP tools → update [docs/mcp-tools.md](docs/mcp-tools.md)
- Changing DB schema → update [docs/database.md](docs/database.md)
- Adding new bot commands → update [docs/telegram-handlers.md](docs/telegram-handlers.md)
- Adding new files/modules → update this file's Project Structure and [docs/architecture.md](docs/architecture.md)

If a change spans multiple systems, update all affected docs. Outdated documentation is worse than no documentation.

## Backlog Management

Ideas, bugs, and research topics that come up during conversations but aren't immediately actionable are tracked in `docs/backlog/`.

**Directory structure:**
- `docs/backlog/ideas/` — new features, enhancements, improvements
- `docs/backlog/bugs/` — known bugs, issues to fix
- `docs/backlog/research/` — technical investigations, architecture explorations, tool evaluations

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
- Check backlog at start of related new tasks — the item may already be described
- Update status when a backlog item gets implemented
- Don't force it — only suggest when genuinely useful

## Overview

**Marta** — personal AI Telegram Bot powered by Claude Agent SDK (`claude-agent-sdk`) with long-term memory, image support, voice message transcription, YouTube video summarization, scheduled triggers, and switchable personas. Default female persona ("Marta") with 5 available personas, per-user agent sessions with automatic context compaction, MCP tools for web search/weather/memory/YouTube transcripts/triggers/personas, DB-based user authorization with admin dashboard.

## Quick Start

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # Set TELEGRAM_BOT_TOKEN and ANTHROPIC_API_KEY
python -m src.main
```

## Project Structure

```
docs/backlog/
├── ideas/                      # New features, enhancements
├── bugs/                       # Known bugs, issues to fix
└── research/                   # Technical investigations, tool evaluations

src/
├── main.py                     # Entry point, DI wiring, TelegramAIBot class
├── utils/
│   ├── config.py               # Config dataclass, env vars, singleton
│   ├── logger.py               # Colored console + file logging
│   ├── formatter.py            # Markdown → Telegram HTML conversion
│   └── telegram.py             # Shared message sending utility
├── database/
│   ├── models.py               # SQLAlchemy ORM (5 tables)
│   └── repository.py           # Repository pattern (5 repos + DatabaseManager)
├── ai/
│   ├── prompts.py              # System prompt builder, guardrails, shared instructions
│   └── personas/               # Persona .md files (marta, professional, rebel, philosopher, chaos)
├── bot/
│   ├── handlers.py             # Telegram message handlers (text + photo + voice)
│   ├── commands.py             # /start, /help, /memory, /insights, /stats, /reset, /triggers, /notes
│   └── message_buffer.py       # Per-user debounce (merge rapid-fire messages)
├── services/
│   ├── session_manager.py      # Per-user ClaudeSDKClient management
│   ├── agent_service.py        # Main orchestrator (query → response)
│   └── trigger_scheduler.py    # Background scheduler for proactive triggers
├── tools/
│   └── mcp_tools.py            # MCP tools via @tool decorator (16 tools)
└── admin/
    ├── app.py                  # Flask app factory
    ├── auth.py                 # Session-based auth decorator
    ├── routes.py               # Admin routes (users CRUD, approve/block)
    └── templates/              # Bootstrap 5 templates
```

## System Specifications

Detailed docs for each subsystem. **Read the relevant spec before modifying that system.**

| System | Doc | Key Files |
|---|---|---|
| Architecture & message flow | [docs/architecture.md](docs/architecture.md) | `main.py` |
| Configuration & env vars | [docs/config.md](docs/config.md) | `utils/config.py` |
| Database schema & repos | [docs/database.md](docs/database.md) | `database/models.py`, `database/repository.py` |
| User authorization | [docs/authorization.md](docs/authorization.md) | `database/repository.py`, `bot/handlers.py` |
| Persona & system prompt | [docs/persona-and-prompts.md](docs/persona-and-prompts.md) | `ai/prompts.py`, `ai/personas/`, `services/session_manager.py` |
| Agent SDK sessions | [docs/session-management.md](docs/session-management.md) | `services/session_manager.py` |
| MCP tools | [docs/mcp-tools.md](docs/mcp-tools.md) | `tools/mcp_tools.py` |
| Telegram handlers & commands | [docs/telegram-handlers.md](docs/telegram-handlers.md) | `bot/handlers.py`, `bot/commands.py` |
| Message buffer (debounce) | [docs/message-buffer.md](docs/message-buffer.md) | `bot/message_buffer.py` |
| Response formatting | [docs/formatting.md](docs/formatting.md) | `utils/formatter.py`, `utils/telegram.py` |
| Scheduled triggers | [docs/triggers.md](docs/triggers.md) | `database/models.py`, `tools/mcp_tools.py`, `services/trigger_scheduler.py` |
| Admin dashboard | [docs/admin-dashboard.md](docs/admin-dashboard.md) | `admin/` |
| Logging | [docs/logging.md](docs/logging.md) | `utils/logger.py` |

## Common Tasks

### Adding a New Bot Command
1. Add handler in `src/bot/commands.py` as `async def`
2. Register in `src/main.py`: `application.add_handler(CommandHandler('name', handler))`
3. Update `/help` command text in `commands.py`
4. Update [docs/telegram-handlers.md](docs/telegram-handlers.md)

### Adding a New MCP Tool
1. Add `@tool` decorated function inside `create_bot_mcp_server()` in `src/tools/mcp_tools.py`
2. Add tool name to `MCP_TOOL_NAMES` list in `mcp_tools.py`
3. Add tool name to `allowed_tools` list in `src/services/session_manager.py`
4. Update [docs/mcp-tools.md](docs/mcp-tools.md)

### Adding a New Env Var
1. Add field to `Config` dataclass in `src/utils/config.py`
2. Add to `Config.from_env()` parsing
3. Add validation if needed in `Config.validate()`
4. Update [docs/config.md](docs/config.md)

### Adding a New Persona
1. Create `src/ai/personas/{name}.md` with the persona text
2. Add entry to `AVAILABLE_PERSONAS` dict in `src/ai/prompts.py`
3. Update [docs/persona-and-prompts.md](docs/persona-and-prompts.md)

### Modifying Memory Behavior
- **Prompt**: Edit `SHARED_INSTRUCTIONS` in `src/ai/prompts.py`
- **Tools**: Modify `remember_fact`/`replace_memory` in `src/tools/mcp_tools.py`
- Update [docs/persona-and-prompts.md](docs/persona-and-prompts.md) and [docs/mcp-tools.md](docs/mcp-tools.md)

### Modifying DB Schema
1. Update model in `src/database/models.py`
2. Add migration SQL in `DatabaseManager.run_migrations()` in `src/database/repository.py`
3. Update repository if needed
4. Update [docs/database.md](docs/database.md)

## Key Gotchas

- **Database path**: Defaults to `data/bot_database.db` — ensure `data/` directory exists
- **Admin password**: If not set, random one generated and printed to console at startup
- **User approval**: New users registered but NOT approved by default
- **Agent SDK subprocess**: Each user session spawns a subprocess — monitor memory
- **Built-in SDK tools**: `Bash` and `ComputerTool` are always blocked via `ALWAYS_BLOCKED_TOOLS` + `can_use_tool` callback in `session_manager.py`. Other built-in tools controlled by `ALLOWED_BUILTIN_SDK_TOOLS` env var
- **System prompt preset**: Uses empty `preset` + `append` to avoid Claude Code identity leaking
- **No Alembic**: DB migrations are ad-hoc SQL in `run_migrations()`

See individual spec docs for system-specific gotchas.
