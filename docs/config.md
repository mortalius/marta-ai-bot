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
| `OPENROUTER_API_KEY` | `openrouter_api_key` | OpenRouter API key |
| `OPENROUTER_MODEL` | `openrouter_model` | Model ID (e.g. `google/gemini-3.1-flash-lite-preview`). Required capabilities: **tool calling** (20+ tools), **vision** (photo analysis), **audio input** (voice messages), **reasoning/thinking** (if `OPENROUTER_REASONING_EFFORT` != `none`) |

### Database

| Env Var | Default | Notes |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://marta:password@localhost:5432/marta` | Async SQLAlchemy URL (asyncpg driver) |
| `ADMIN_DATABASE_URL` | `postgresql+psycopg2://marta:password@localhost:5432/marta` | Sync SQLAlchemy URL for Flask admin (psycopg2 driver) |
| `POSTGRES_PASSWORD` | — | PostgreSQL password (used in docker-compose.yml) |

### Application

| Env Var | Default | Field |
|---|---|---|
| `LOG_LEVEL` | `INFO` | `log_level` |
| `LOG_FILE` | `logs/telegram_bot.log` | `log_file` |
| `MESSAGE_BUFFER_DELAY_MS` | `500` | `message_buffer_delay_ms` (0 disables) |

### OpenRouter (Optional)

| Env Var | Default | Field |
|---|---|---|
| `OPENROUTER_DEFAULT_TEMPERATURE` | `0.7` | `openrouter_default_temperature` — default sampling temperature (0.0–2.0). Can be overridden per-persona via `temperature` field in persona YAML. |
| `OPENROUTER_REASONING_EFFORT` | `medium` | `openrouter_reasoning_effort` — reasoning effort level for models that support it. Values: `none`, `minimal`, `low`, `medium`, `high`, `xhigh`. Passed as `reasoning.effort` in OpenRouter extra_body. `none` disables reasoning entirely. |
| `OPENROUTER_SUMMARY_MODEL` | None | `openrouter_summary_model` — separate model for reflection and consolidation. Falls back to main `OPENROUTER_MODEL` if not set. |

### Tools

| Env Var | Default | Notes |
|---|---|---|
| `TAVILY_API_KEY` | None | Enables `web_search` tool (hidden when not set) |
| `WEB_FETCH_MAX_LENGTH` | `25000` | Max chars from web_fetch |
| `WEB_SEARCH_SNIPPET_LENGTH` | `300` | Max chars per search result snippet |

### Voice Transcription

| Env Var | Default | Field |
|---|---|---|
| `VOICE_TRANSCRIPTION_PROMPT` | `Transcribe this audio exactly as spoken. The primary language is Russian, but the speaker may mix in English words or phrases. Output only the transcription text, nothing else.` | `voice_transcription_prompt` — prompt sent alongside voice messages for transcription. Customize to improve language detection accuracy for your users. |

### Streaming

| Env Var | Default | Field |
|---|---|---|
| `STREAMING_ENABLED` | `false` | `streaming_enabled` — stream LLM responses to Telegram via `sendMessageDraft`. Requires python-telegram-bot >= 22.6. Bot must have forum topic mode enabled for draft streaming; falls back to `editMessageText` otherwise. |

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

### Telegram Mini App

| Env Var | Default | Field |
|---|---|---|
| `WEBAPP_URL` | None (disabled) | `webapp_url` — Full HTTPS URL where Mini App is served (e.g. `https://bot.example.com/webapp/`). Required for Menu Button. If not set, Menu Button is not registered. |
| `WEBAPP_HOST` | `0.0.0.0` | `webapp_host` — Bind address for standalone webapp server. Only used when `WEBAPP_PORT` is set. |
| `WEBAPP_PORT` | None | `webapp_port` — Run Mini App on a separate port (independent of admin dashboard). If not set, webapp is served as a Blueprint inside the admin Flask app on `ADMIN_PORT`. |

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

### Memory: Reflection & Consolidation

| Env Var | Default | Field |
|---|---|---|
| `MEMORY_REFLECTION_INTERVAL_MESSAGES` | `80` | `memory_reflection_interval_messages` — Run reflection every N user messages |
| `MEMORY_REFLECTION_MAX_CONVERSATION_MESSAGES` | `100` | `memory_reflection_max_conversation_messages` — How many conversation messages to feed into reflection prompt |
| `MEMORY_EPISODIC_MAX_IN_PROMPT` | `20` | `memory_episodic_max_in_prompt` — Max episodes injected into system prompt |
| `MEMORY_CONSOLIDATION_ENABLED` | `true` | `memory_consolidation_enabled` — Enable/disable consolidation background task |
| `MEMORY_CONSOLIDATION_INTERVAL_HOURS` | `24` | `memory_consolidation_interval_hours` — How often to check for episodes to consolidate |
| `MEMORY_CONSOLIDATION_EPISODE_AGE_DAYS` | `90` | `memory_consolidation_episode_age_days` — Episodes older than this are consolidated |

### Notes

| Env Var | Default | Field |
|---|---|---|
| `NOTE_MAX_PER_USER` | `50` | `note_max_per_user` |
| `NOTE_MAX_CONTENT_LENGTH` | `2000` | `note_max_content_length` — max characters per note body |
| `NOTE_MAX_TITLE_LENGTH` | `100` | `note_max_title_length` — max characters per note title |
| `NOTE_MAX_LABELS_PER_NOTE` | `5` | `note_max_labels_per_note` — max labels attached to a single note |
| `NOTE_MAX_LABELS_PER_USER` | `30` | `note_max_labels_per_user` — max unique labels a user can create |

### Tool Approval

| Env Var | Default | Field |
|---|---|---|
| `TOOLS_REQUIRE_APPROVAL` | None | `tools_require_approval` (comma-separated tool names, e.g. `set_persona,replace_memory`) |
| `TOOL_APPROVAL_TIMEOUT` | `60` | `tool_approval_timeout` — seconds before auto-deny |

## Validation

`Config.validate()` checks:
- `telegram_bot_token` is not empty
- `openrouter_api_key` is not empty
- `openrouter_model` is not empty
- `openrouter_default_temperature` in `[0.0, 2.0]`
- `openrouter_reasoning_effort` is valid (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`)
- `message_buffer_delay_ms >= 0`
- `log_level` is valid (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`)
- `history_max_messages >= 10`

## Gotchas

- **PostgreSQL required**: Both `DATABASE_URL` (async) and `ADMIN_DATABASE_URL` (sync) must point to the same PostgreSQL database, using different drivers
- **ADMIN_PASSWORD**: If not set, random one generated and printed to console
- **POSTGRES_PASSWORD**: Used by docker-compose.yml for the PostgreSQL container; must match the password in `DATABASE_URL`
