# Configuration

**File:** `src/utils/config.py`

## Overview

Configuration is a singleton `@dataclass` loaded from environment variables via `Config.from_env()`. Supports `.env` files (via `python-dotenv`).

## Singleton Pattern

```python
_config: Optional[Config] = None

init_config() -> Config    # Load from env, validate, store globally
get_config() -> Config     # Get cached instance (raises RuntimeError if not initialized)
reset_config()             # Reset (for testing)
```

Called once in `main.py` at startup.

## Environment Variables

### Required

| Env Var | Field | Notes |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | `telegram_bot_token` | Telegram Bot API token |
| `ANTHROPIC_API_KEY` | `anthropic_api_key` | Also accepts `CLAUDE_API_KEY` (legacy) |

### Claude API

| Env Var | Default | Field |
|---|---|---|
| `ANTHROPIC_MODEL` | `claude-sonnet-4-5-20250929` | `claude_model` |
| `ANTHROPIC_MAX_TOKENS` | `4096` | `claude_max_tokens` |
| `ANTHROPIC_TEMPERATURE` | `0.7` | `claude_temperature` |

Also accepts `CLAUDE_MODEL`, `CLAUDE_MAX_TOKENS`, `CLAUDE_TEMPERATURE` (legacy prefixes).

### Database

| Env Var | Default | Notes |
|---|---|---|
| `DATABASE_URL` | `sqlite:///data/bot_database.db` | Full SQLAlchemy URL |
| `DATABASE_PATH` | `data/bot_database.db` | Alternative: builds `sqlite:///` URL |

`DATABASE_URL` takes priority. If absent, constructs from `DATABASE_PATH`.

### Application

| Env Var | Default | Field |
|---|---|---|
| `LOG_LEVEL` | `INFO` | `log_level` |
| `LOG_FILE` | `logs/telegram_bot.log` | `log_file` |
| `MESSAGE_BUFFER_DELAY_MS` | `500` | `message_buffer_delay_ms` (0 disables) |
| `ALLOWED_USER_IDS` | None | `allowed_user_ids` (comma-separated ints) |

### Tools

| Env Var | Default | Notes |
|---|---|---|
| `TAVILY_API_KEY` | None | Enables `web_search` tool (hidden when not set) |
| `WEB_FETCH_MAX_LENGTH` | `5000` | Max chars from web_fetch |
| `NEXARA_API_KEY` | None | Enables voice transcription |

### Agent

| Env Var | Default | Field |
|---|---|---|
| `AGENT_MAX_TURNS` | `25` | `agent_max_turns` -- max tool-call turns per user message |
| `HISTORY_MAX_MESSAGES` | `100` | `history_max_messages` -- max messages kept in conversation history |

### Admin Dashboard

| Env Var | Default | Field |
|---|---|---|
| `ADMIN_ENABLED` | `false` | `admin_enabled` |
| `ADMIN_PORT` | `8080` | `admin_port` |
| `ADMIN_USERNAME` | `admin` | `admin_username` |
| `ADMIN_PASSWORD` | None | `admin_password` (auto-generated if not set) |

### Trigger Scheduler

| Env Var | Default | Field |
|---|---|---|
| `TRIGGER_SCHEDULER_ENABLED` | `true` | `trigger_scheduler_enabled` |
| `TRIGGER_SCHEDULER_INTERVAL_SECONDS` | `30` | `trigger_scheduler_interval_seconds` |
| `TRIGGER_AGENT_MAX_TURNS` | `5` | `trigger_agent_max_turns` |
| `TRIGGER_AGENT_MAX_BUDGET_USD` | `0.10` | `trigger_agent_max_budget_usd` |
| `TRIGGER_MAX_PER_USER` | `20` | `trigger_max_per_user` |
| `TRIGGER_MIN_CRON_INTERVAL_MINUTES` | `30` | `trigger_min_cron_interval_minutes` |
| `TRIGGER_DAILY_BUDGET_USD` | `2.0` | `trigger_daily_budget_usd` |
| `TRIGGER_HISTORY_MESSAGES` | `30` | `trigger_history_messages` -- recent messages loaded as read-only context for `agent_process` triggers |

### Memory

| Env Var | Default | Field |
|---|---|---|
| `MEMORY_MAX_FACTS` | `200` | `memory_max_facts` |

### Notes

| Env Var | Default | Field |
|---|---|---|
| `NOTE_MAX_PER_USER` | `50` | `note_max_per_user` |

### Tool Approval

| Env Var | Default | Field |
|---|---|---|
| `TOOLS_REQUIRE_APPROVAL` | None | `tools_require_approval` (comma-separated tool names, e.g. `set_persona,replace_memory`) |
| `TOOL_APPROVAL_TIMEOUT` | `60` | `tool_approval_timeout` — seconds before auto-deny |

### Hidden Personas

| Env Var | Default | Field |
|---|---|---|
| `MARTI_USER_IDS` | None | `marti_user_ids` (comma-separated Telegram user IDs that can access the hidden "marti" persona) |

## Validation

`Config.validate()` checks:
- Token and API key are not empty
- `claude_max_tokens > 0`
- `claude_temperature` in `[0.0, 1.0]`
- `message_buffer_delay_ms >= 0`
- `log_level` is valid (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`)
- `history_max_messages >= 10`

## Gotchas

- **Legacy prefix fallback**: `ANTHROPIC_*` is preferred, `CLAUDE_*` is legacy -- both work but don't mix them
- **DATABASE_PATH vs DATABASE_URL**: If both set, `DATABASE_URL` wins
- **ALLOWED_USER_IDS**: Invalid format (non-integers) raises `ValueError` at startup
- **ADMIN_PASSWORD**: If not set, random one generated and printed to console
