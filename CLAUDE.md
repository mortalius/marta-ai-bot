# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

This is a **Personal AI Telegram Bot** powered by Claude API with automatic insight generation and long-term memory. The bot analyzes conversations every N messages (default: 10) to extract and store user insights (preferences, goals, communication patterns, etc.), enabling increasingly personalized responses over time.

See **SPECS.md** for comprehensive technical specifications and **README.md** for setup instructions.

## Quick Start

```bash
# Setup
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # Then edit with your TELEGRAM_BOT_TOKEN and ANTHROPIC_API_KEY

# Run
python -m src.main

# Development
pytest                    # Run tests
black src/                # Format code
ruff check src/           # Lint
mypy src/                 # Type check
```

## Architecture

**6-Layer Design** (see SPECS.md §3 for details):

1. **Interface** (`src/bot/`) - Telegram handlers, commands, middleware
2. **Service** (`src/services/`) - Orchestration (conversation, insight, memory)
3. **Business Logic** (`src/ai/`) - Claude client (with tool use loop), context manager, insight generator
4. **Tools** (`src/tools/`) - Tool framework: weather (Open-Meteo), web search (Tavily), web fetch (trafilatura)
5. **Data Access** (`src/database/repository.py`) - Repository pattern (4 repos)
6. **Persistence** (`src/database/models.py`) - SQLAlchemy ORM (4 tables)

**Critical Flow**: User message → handlers → conversation_service → (memory_service + context_manager) → claude_client.send_message_with_tools() → [tool execution loop] → response → database → check insight trigger → async insight_service

## Key Concepts

### Insight System
- **7 Categories**: preferences, goals, communication_patterns, personal_context, recurring_topics, learning_style, pain_points
- **Versioned**: Insights update (version++) when values change, deprecated when no longer relevant
- **Confidence Scores**: 0.0-1.0, filtered at ≥0.5 for display
- **Trigger**: Automatic generation every N messages (configurable via `/set_frequency`)
- **Async**: Non-blocking generation in background

### Tool Use System
- **Framework**: `BaseTool` ABC + `ToolRegistry` in `src/tools/base.py`
- **Execution Loop**: `ClaudeClient.send_message_with_tools()` handles up to 10 tool iterations
- **5 Tools**: `get_weather` (Open-Meteo), `web_search` (Tavily), `web_fetch` (trafilatura), `update_insights` (re-analyse profile), `forget_insight` (remove specific fact)
- **Async Insight Tools**: `update_insights` and `forget_insight` run in background via `asyncio.create_task()` — return immediately, send Telegram notification on completion
- **LLM-as-a-Judge**: `forget_insight` uses Haiku (configurable via `ANTHROPIC_HAIKU_MODEL`, temperature=0) for semantic matching instead of substring search
- **User Context Injection**: Insight tools (`_InsightToolMixin`) receive current user_id/username/notification callback from ConversationService before each call (set/clear pattern)
- **Graceful Degradation**: Tools catch `ImportError` if optional deps missing; ConversationService falls back to `send_message()` if no tools registered

### Context Management
- **DateTime Injection**: Current UTC datetime prepended to system context in `build_system_context()`
- **Window Size**: MAX_CONVERSATION_HISTORY (default: 30) most recent messages
- **System Prompt**: Active insights injected into Claude's system prompt for personalization
- **Token Tracking**: Logs input/output tokens for all Claude API calls (accumulated across tool iterations)

### Database Schema
See SPECS.md §4 for full schema. Key points:
- `users.messages_since_last_insight` triggers insight generation
- `insights` has unique constraint on (user_id, category, insight_key) WHERE is_active=TRUE
- `conversations` indexed on (user_id, timestamp)
- `insight_generation_log` tracks performance metrics

## Important Implementation Details

### Service Initialization
Services are wired manually with explicit dependency injection in `src/main.py`:
```python
# Repositories
user_repo = UserRepository(session)
conversation_repo = ConversationRepository(session)
insight_repo = InsightRepository(session)
log_repo = InsightGenerationLogRepository(session)

# Tools
tool_registry = ToolRegistry()
tool_registry.register(WeatherTool())
if config.tavily_api_key:
    tool_registry.register(WebSearchTool(api_key=config.tavily_api_key))
tool_registry.register(WebFetchTool(max_length=config.web_fetch_max_length))
tool_registry.register(UpdateInsightsTool(
    insight_service=insight_service, claude_client=claude_client,
    haiku_model=config.haiku_model))
tool_registry.register(ForgetInsightTool(
    insight_service=insight_service, claude_client=claude_client,
    haiku_model=config.haiku_model))

# Services
conversation_service = ConversationService(
    session=session, config=config, claude_client=claude_client,
    memory_service=memory_service, insight_service=insight_service,
    context_manager=context_manager, tool_registry=tool_registry,
)
```

All services require a SQLAlchemy session. Initialize via `DatabaseManager` in `src/database/repository.py`.

### Async Patterns
- Bot uses `python-telegram-bot v21+` (async/await)
- All handlers are `async def`
- Insight generation runs async (doesn't block user responses)
- Main entry point uses `asyncio` event loop

### Configuration
Environment variables loaded via `src/utils/config.py`:
- **Required**: TELEGRAM_BOT_TOKEN, ANTHROPIC_API_KEY
- **Optional**: ANTHROPIC_MODEL, ANTHROPIC_HAIKU_MODEL, ANTHROPIC_MAX_TOKENS, ANTHROPIC_TEMPERATURE, MAX_CONVERSATION_HISTORY, INSIGHT_GENERATION_FREQUENCY, MIN_CONFIDENCE_SCORE, LOG_LEVEL, LOG_FILE, TAVILY_API_KEY, WEB_FETCH_MAX_LENGTH
- Config is a singleton (`get_config()`) validated at startup

### Error Handling
- Claude API: 3 retries with exponential backoff (1s, 2s, 4s, max 30s)
- Telegram: Global error handler in `src/bot/middleware.py`
- User-facing: Generic error messages (technical details logged only)

## Common Tasks

### Adding a New Bot Command
1. Add handler in `src/bot/commands.py` as `async def`
2. Register in `src/main.py`: `application.add_handler(CommandHandler('name', handler))`
3. Update `/help` command text

### Adding a New Insight Category
1. Update `INSIGHT_CATEGORIES` in `src/ai/prompts.py`
2. Update `category` CHECK constraint in `src/database/models.py` (Insight model)
3. Database migration required for existing databases

### Modifying Insight Generation Logic
- **Prompt**: Edit `INSIGHT_GENERATION_PROMPT` in `src/ai/prompts.py`
- **Parsing**: Modify `_parse_insight_response()` in `src/ai/insight_generator.py`
- **Storage**: Update `src/services/insight_service.py` for versioning/merging logic

### Adding a New Tool
1. Create `src/tools/my_tool.py` with a class extending `BaseTool` (implement `name`, `description`, `input_schema`, `execute`)
2. Export from `src/tools/__init__.py`
3. Register in `src/main.py`: `tool_registry.register(MyTool())`

### Debugging Insight Generation
Check `insight_generation_log` table:
```sql
SELECT * FROM insight_generation_log ORDER BY generation_timestamp DESC LIMIT 5;
```
Logs include: messages_analyzed, insights_created/updated/deprecated, processing_time_seconds, tokens_used

## Gotchas

- **Database path**: Defaults to `data/bot_database.db`, ensure `data/` directory exists
- **Telegram bot token**: Use BotFather to create; format is `123456:ABC-DEF...`
- **Claude API key**: Get from console.anthropic.com; stored as `ANTHROPIC_API_KEY`
- **Rate limiting**: 30 requests/min per user (see `src/bot/middleware.py`)
- **Insight frequency range**: 5-50 messages (validated in `/set_frequency`)
- **Message roles**: Must be 'user' or 'assistant' (database constraint)

## References

- **SPECS.md**: Complete technical specifications (26k words, 16 sections)
- **README.md**: Setup and usage guide
- **requirements.txt**: All dependencies with versions
- **`.env.example`**: Environment variable template
