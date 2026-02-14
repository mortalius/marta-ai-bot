# CLAUDE.md

This file is the **source of truth** about the project architecture and conventions for Claude Code.

## Overview

**Marta** — personal AI Telegram Bot powered by Claude Agent SDK (`claude-agent-sdk`) with long-term memory, image support, voice message transcription, and YouTube video summarization. Female persona ("Marta"), per-user agent sessions with automatic context compaction, MCP tools for web search/weather/memory/YouTube transcripts, DB-based user authorization with admin dashboard.

## Quick Start

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # Set TELEGRAM_BOT_TOKEN and ANTHROPIC_API_KEY
python -m src.main
```

## Project Structure

```
src/
├── main.py                     # Entry point, DI wiring, TelegramAIBot class
├── utils/
│   ├── config.py               # Config dataclass, env vars, singleton
│   ├── logger.py               # Colored console + file logging
│   └── formatter.py            # Markdown → Telegram HTML conversion
├── database/
│   ├── models.py               # SQLAlchemy ORM (3 tables)
│   └── repository.py           # Repository pattern (3 repos)
├── ai/
│   └── prompts.py              # CONVERSATION_SYSTEM_PROMPT constant
├── bot/
│   ├── handlers.py             # Telegram message handlers (text + photo + voice)
│   ├── commands.py             # /start, /help, /memory, /insights, /stats, /reset
│   └── message_buffer.py      # Per-user debounce (merge rapid-fire messages)
├── services/
│   ├── session_manager.py      # Per-user ClaudeSDKClient management
│   └── agent_service.py        # Main orchestrator (query → response)
├── tools/
│   └── mcp_tools.py            # MCP tools via @tool decorator (8 tools)
└── admin/
    ├── app.py                  # Flask app factory
    ├── auth.py                 # Session-based auth decorator
    ├── routes.py               # Admin routes (users CRUD, approve/block)
    └── templates/              # Bootstrap 5 templates (base, login, users, user_detail)
```

## Message Flow

### Text Message
```
Telegram update
  → handlers.handle_message()
    → user_repo.get_or_create_user() (register even unapproved)
    → user_repo.is_user_allowed() (DB auth check)
    → MessageBuffer.add_message() (debounce + merge)
      → [timer expires] → _process_buffered()
        → agent_service.process_message(text)
          → session_manager.get_or_create_client()
          → client.query() → client.receive_response()
          → save session_id, store messages in DB
        → _send_response_with_images()
          → extract_image_markers() (strip ![caption](url))
          → markdown_to_telegram_html() + split_html_message()
          → reply_text(parse_mode="HTML") (fallback to plain text)
          → _send_image() for each image (3-tier: URL → bytes → link)
```

### Photo Message
```
Telegram update (photo)
  → handlers.handle_message()
    → _process_direct() (bypasses buffer)
      → download photo as bytes
      → agent_service.process_message(image_data=base64)
      → _send_response_with_images() (same as text)
```

### Voice Message
```
Telegram update (voice/audio)
  → handlers.handle_voice()
    → user auth check
    → download .ogg bytes from Telegram
    → _transcribe_audio() → Nexara API (POST multipart)
    → agent_service.process_message("[Голосовое сообщение]: {text}")
    → _send_response_with_images() (same as text)
```

Voice messages bypass the buffer (like photos). Telegram's .ogg (Opus) format is supported by Nexara natively — no conversion needed. Requires `NEXARA_API_KEY` env var; without it, voice messages return a "not configured" message.

## Key Concepts

### Memory System
- `user_memory` table: one text field per user
- `remember_fact` tool: agent appends facts during conversation
- `replace_memory` tool: agent reorganizes/consolidates memory
- All stored facts injected into system prompt on every message via `session_manager._build_system_prompt()`

### MCP Tools (`src/tools/mcp_tools.py`)
Created per-user via closure: `create_bot_mcp_server(user_id, memory_repo, tavily_api_key, web_fetch_max_length)`

| Tool | API/Library | Notes |
|---|---|---|
| `remember_fact` | Internal (memory_repo) | Appends fact to user memory |
| `get_memory` | Internal (memory_repo) | Reads current memory text |
| `replace_memory` | Internal (memory_repo) | Replaces entire memory text |
| `get_weather` | Open-Meteo + aiohttp | Geocoding → forecast |
| `web_search` | Tavily (sync client) | Only if TAVILY_API_KEY set |
| `web_fetch` | httpx + trafilatura | Fetch URL → extract text |
| `search_images` | duckduckgo-search (DDGS) | Free, no API key, run_in_executor |
| `youtube_transcript` | youtube-transcript-api | Fetches subtitles (manual > auto, ru/en priority) |

Tools are registered in `session_manager.py` as `mcp__telegram-bot-tools__<name>` in `allowed_tools`.

**Note:** `allowed_tools` only restricts MCP tools (SDK bug — built-in tools are ignored). Built-in SDK tools (Bash, Read, etc.) are controlled via the `tools` parameter, populated from `ALLOWED_BUILTIN_SDK_TOOLS` env var.

### Session Management (`src/services/session_manager.py`)
- Per-user `ClaudeSDKClient` instances stored in `_sessions` dict
- `ClaudeAgentOptions`: model, system_prompt (SystemPromptPreset), permission_mode, MCP server, `tools` (built-in whitelist), `allowed_tools` (MCP only), max_turns, max_budget
- **System prompt**: uses `SystemPromptPreset` with empty `preset` + custom prompt in `append` — removes Claude Code identity while preserving tool infrastructure
- Session resume via `agent_session_id` stored in `users` table
- System prompt assembled from: `CONVERSATION_SYSTEM_PROMPT` (Marta persona) + UTC datetime + user info + memory facts
- **Tool access**: MCP tools always allowed + optional built-in SDK tools via `ALLOWED_BUILTIN_SDK_TOOLS` env var

### Agent Service (`src/services/agent_service.py`)
- Calls `client.query(prompt)` with text or `[image_block, text_block]` for photos
- Iterates `client.receive_response()` collecting `AssistantMessage.TextBlock` content
- Extracts `ResultMessage` metadata (session_id, cost, turns)
- Stores both user and assistant messages in `conversations` table

### Message Buffering (`src/bot/message_buffer.py`)
- Per-user debounce timer merges rapid-fire messages
- Forwarded messages included with `[Forwarded from ...]` prefix
- `MESSAGE_BUFFER_DELAY_MS` (default 500ms, 0 disables)
- Typing indicator shown immediately on first buffered message

### User Authorization
DB-based via `UserRepository.is_user_allowed()`:
1. User in `ALLOWED_USER_IDS` env → auto-approve in DB + allow
2. `is_blocked` → deny
3. `is_approved` → allow
4. Otherwise → deny with "pending approval" message

New users always registered in DB (visible in admin panel).

### Response Formatting (`src/utils/formatter.py`)
- `extract_image_markers()`: extracts `![caption](url)` markers before HTML conversion, returns `(cleaned_text, list[ImageMarker])`
- `markdown_to_telegram_html()`: bold, italic, code blocks, inline code, links, strikethrough, blockquotes, headers
- `split_html_message()`: splits at safe boundaries (paragraph > newline > space > hard) if > 4096 chars
- On `BadRequest` from Telegram: automatic fallback to plain text

### Image Sending (`src/bot/handlers.py`)
- Agent includes `![caption](url)` in response text to signal images
- `_send_response_with_images()`: extracts markers, sends text as HTML, then sends each image
- `_send_image()`: 3-tier fallback — Telegram URL fetch → download bytes via httpx → clickable `<a>` link

## Database Schema

### Tables

**`users`** — Telegram users with auth state

| Column | Type | Notes |
|---|---|---|
| user_id | Integer PK | Telegram user ID |
| username | String(255) | @username |
| first_name, last_name | String(255) | |
| total_messages | Integer (0) | |
| last_message_timestamp | DateTime | |
| is_approved | Boolean (False) | |
| is_blocked | Boolean (False) | |
| is_active | Boolean (True) | |
| agent_session_id | String(255) | SDK session for resume |
| created_at, updated_at | DateTime | |

**`conversations`** — Message history

| Column | Type | Notes |
|---|---|---|
| id | Integer PK | Auto |
| user_id | FK → users | |
| message_role | String(50) | 'user' or 'assistant' |
| message_content | Text | |
| timestamp | DateTime | |
| tokens_used | Integer (0) | |

Indexes: `(user_id, timestamp)`, `role`, `timestamp`

**`user_memory`** — Per-user facts

| Column | Type | Notes |
|---|---|---|
| user_id | Integer PK, FK → users | |
| memory_text | Text ("") | All facts as text |
| updated_at | DateTime | |

### Repositories
- `UserRepository` — User CRUD, auth checks, approve/block
- `ConversationRepository` — Message storage, history retrieval
- `UserMemoryRepository` — get/set/append memory text

## Bot Commands (`src/bot/commands.py`)

| Command | Description |
|---|---|
| `/start` | Welcome message, registers user |
| `/help` | Shows commands and usage tips |
| `/memory` | Shows stored facts about user |
| `/insights` | Alias for `/memory` (backwards compat) |
| `/stats` | Total messages, facts count, member since |
| `/reset` | Clear agent session, start fresh conversation (memory preserved) |

## Configuration (`src/utils/config.py`)

Config is a singleton dataclass. Supports both `ANTHROPIC_*` (preferred) and `CLAUDE_*` (legacy) env var prefixes.

### Required
| Env Var | Field |
|---|---|
| `TELEGRAM_BOT_TOKEN` | telegram_bot_token |
| `ANTHROPIC_API_KEY` | anthropic_api_key |

### Optional
| Env Var | Default | Notes |
|---|---|---|
| `ANTHROPIC_MODEL` | `claude-sonnet-4-5-20250929` | |
| `ANTHROPIC_MAX_TOKENS` | `4096` | |
| `ANTHROPIC_TEMPERATURE` | `0.7` | |
| `DATABASE_URL` | `sqlite:///data/bot_database.db` | Or built from DATABASE_PATH |
| `LOG_LEVEL` | `INFO` | |
| `LOG_FILE` | `logs/telegram_bot.log` | |
| `TAVILY_API_KEY` | None | Enables web_search tool |
| `WEB_FETCH_MAX_LENGTH` | `5000` | |
| `MESSAGE_BUFFER_DELAY_MS` | `500` | 0 disables buffering |
| `ALLOWED_USER_IDS` | None | Comma-separated, auto-approves |
| `AGENT_MAX_TURNS` | `25` | |
| `AGENT_MAX_BUDGET_USD` | None | |
| `ALLOWED_BUILTIN_SDK_TOOLS` | None | Comma-separated list of built-in SDK tools to allow (e.g. `Task,WebFetch,WebSearch`) |
| `NEXARA_API_KEY` | None | Enables voice message transcription ([nexara.ru](https://nexara.ru)) |
| `ADMIN_ENABLED` | `false` | |
| `ADMIN_PORT` | `8080` | |
| `ADMIN_USERNAME` | `admin` | |
| `ADMIN_PASSWORD` | None | Auto-generated if not set |

## Admin Dashboard (`src/admin/`)

Flask app running in daemon thread on `ADMIN_PORT` (default 8080).

- **Login**: session auth, rate limited (5 attempts / 5 min per IP)
- **User list**: filter by status (all/approved/pending/blocked), search by name/username/ID
- **User detail**: stats, memory facts
- **Actions**: approve, block, unblock, delete (with confirmation)
- **Note**: each route creates its own DB session (not shared with bot)

## Dependency Injection

All services wired manually in `src/main.py` → `TelegramAIBot.initialize()`:
```
DatabaseManager → session
  → UserRepository, ConversationRepository, UserMemoryRepository
    → SessionManager(config, user_repo, memory_repo)
      → AgentService(config, session_manager, conversation_repo, user_repo)
        → create_message_handler(agent_service, user_repo, config, message_buffer)
        → create_command_handler(user_repo, memory_repo, conversation_repo, config)
```

## Error Handling
- **Telegram**: Global error handler in `TelegramAIBot._error_handler()` in `main.py`
- **Agent SDK**: Retries and errors managed by SDK subprocess
- **User-facing**: Generic error messages (technical details logged only)

## Common Tasks

### Adding a New Bot Command
1. Add handler in `src/bot/commands.py` as `async def`
2. Register in `src/main.py`: `application.add_handler(CommandHandler('name', handler))`
3. Update `/help` command text in `commands.py`

### Adding a New MCP Tool
1. Add `@tool` decorated function inside `create_bot_mcp_server()` in `src/tools/mcp_tools.py`
2. Add tool name to `allowed_tools` list in `src/services/session_manager.py` (prefixed as `mcp__telegram-bot-tools__<name>`)

### Modifying Memory Behavior
- **Prompt**: Edit `CONVERSATION_SYSTEM_PROMPT` in `src/ai/prompts.py`
- **Tools**: Modify `remember_fact`/`replace_memory` in `src/tools/mcp_tools.py`

## Built-in SDK Tools

The Agent SDK provides built-in tools that can be selectively enabled via `ALLOWED_BUILTIN_SDK_TOOLS`. By default none are enabled (only MCP tools).

| Tool | Description |
|---|---|
| `Task` | Launch subagent for complex tasks |
| `AskUserQuestion` | Ask clarifying questions |
| `Bash` | Execute shell commands |
| `Edit` | Edit files |
| `Read` | Read files |
| `Write` | Write files |
| `Glob` | Find files by pattern |
| `Grep` | Search file contents |
| `NotebookEdit` | Edit Jupyter notebooks |
| `WebFetch` | Fetch and analyze URLs |
| `WebSearch` | Web search |
| `TodoWrite` | Manage todo lists |
| `BashOutput` | Read background shell output |
| `KillBash` | Kill background shell |
| `ExitPlanMode` | Exit plan mode |
| `ListMcpResources` | List MCP resources |
| `ReadMcpResource` | Read MCP resource |

## Gotchas

- **Database path**: Defaults to `data/bot_database.db`, ensure `data/` directory exists
- **Admin password**: If not set, random one generated and printed to console at startup
- **User approval**: New users registered but NOT approved by default
- **HTML fallback**: If Telegram rejects formatted HTML, bot falls back to plain text
- **Agent SDK subprocess**: Each user session spawns a subprocess — monitor memory with many concurrent users
- **Session resume**: If SDK version changes, old session_ids may not work — bot creates fresh sessions gracefully
- **Built-in SDK tools**: If `ALLOWED_BUILTIN_SDK_TOOLS` is empty/unset, only MCP tools are available. Avoid enabling `Bash` in production — it grants shell access on the server with `bypassPermissions`
- **System prompt preset**: Uses empty `preset` + `append` to avoid Claude Code identity leaking. If preset `""` is not supported by SDK, fallback to plain string
- **web_search blocks event loop**: Uses synchronous `TavilyClient.search()` in async context
- **`agent_session_id` migration**: Column defined in models but no migration script — only created on fresh databases via `create_all()`
- **Voice transcription**: Requires `NEXARA_API_KEY`. Without it, voice/audio messages get a "not configured" reply. Nexara API timeout set to 60s for long recordings
