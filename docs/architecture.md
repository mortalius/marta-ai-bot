# Architecture

## Overview

**Marta** — personal AI Telegram Bot powered by Claude Agent SDK (`claude-agent-sdk`).

Key capabilities:
- Per-user agent sessions with automatic context compaction
- Long-term memory (per-user facts persisted in DB)
- Image understanding (photos sent to bot)
- Voice message transcription (via Nexara API)
- YouTube video summarization (transcript extraction)
- MCP tools: web search, weather, image search, scheduled triggers
- DB-based user authorization with admin dashboard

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
│   ├── models.py               # SQLAlchemy ORM (4 tables)
│   └── repository.py           # Repository pattern (4 repos + DatabaseManager)
├── ai/
│   └── prompts.py              # CONVERSATION_SYSTEM_PROMPT constant
├── bot/
│   ├── handlers.py             # Telegram message handlers (text + photo + voice)
│   ├── commands.py             # /start, /help, /memory, /insights, /stats, /reset
│   └── message_buffer.py       # Per-user debounce (merge rapid-fire messages)
├── services/
│   ├── session_manager.py      # Per-user ClaudeSDKClient management
│   ├── agent_service.py        # Main orchestrator (query → response)
│   └── trigger_scheduler.py    # Background scheduler for proactive triggers
├── tools/
│   └── mcp_tools.py            # MCP tools via @tool decorator (11 tools)
└── admin/
    ├── app.py                  # Flask app factory
    ├── auth.py                 # Session-based auth decorator
    ├── routes.py               # Admin routes (users CRUD, approve/block)
    └── templates/              # Bootstrap 5 templates
```

## Dependency Injection

All services wired manually in `src/main.py` → `TelegramAIBot.initialize()`:

```
DatabaseManager → session
  → UserRepository, ConversationRepository, UserMemoryRepository, TriggerRepository
    → SessionManager(config, user_repo, memory_repo, trigger_repo)
      → AgentService(config, session_manager, conversation_repo, user_repo)
        → create_message_handler(agent_service, user_repo, config, message_buffer)
        → create_command_handler(user_repo, memory_repo, conversation_repo, config, session_manager, trigger_repo)

DatabaseManager → scheduler_session (SEPARATE session)
  → scheduler repos (TriggerRepository, UserRepository, UserMemoryRepository, ConversationRepository)
    → TriggerScheduler(config, bot, scheduler_repos...)
```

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
          → session_manager.get_or_create_client()
          → client.query() → client.receive_response()
          → save session_id, store messages in DB
        → _send_response_with_images()
          → extract_image_markers()
          → markdown_to_telegram_html() + split_html_message()
          → reply_text(parse_mode="HTML") (fallback to plain text)
          → _send_image() for each image (3-tier fallback)
```

### Photo Message
```
Telegram update (photo)
  → handlers.handle_message()
    → _process_direct() (bypasses buffer)
      → download photo as bytes → base64
      → agent_service.process_message(image_data=base64)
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
      → agent_process: ephemeral ClaudeSDKClient → query → send response
      → mark_fired() → compute next fire (if recurring)
```

## Lifecycle

### Startup
1. `Config.from_env()` + `validate()`
2. `setup_logger()`
3. `DatabaseManager` → `create_tables()` + `run_migrations()`
4. Repositories → SessionManager → AgentService
5. Register Telegram handlers (commands + messages + voice)
6. Start admin dashboard in daemon thread (if enabled)
7. `application.start()` + `start_polling()`
8. Start `TriggerScheduler` (if enabled) — crash recovery + background loop

### Shutdown (signal handler → `shutdown()`)
1. Stop `TriggerScheduler` (cancel background task)
2. `session_manager.close_all()` — close all Agent SDK sessions
3. `message_buffer.cancel_all()` — cancel pending debounce timers
4. `updater.stop()` → `application.stop()` → `application.shutdown()`
5. Close DB sessions (main + scheduler)

## Error Handling
- **Telegram**: Global error handler in `TelegramAIBot._error_handler()` — logs + sends generic message to user
- **Agent SDK**: Retries and errors managed by SDK subprocess
- **User-facing**: Generic error messages in Russian (technical details logged only)
- **HTML fallback**: If Telegram rejects formatted HTML, bot falls back to plain text

## Detailed Specs

| System | Doc |
|---|---|
| Configuration & env vars | [config.md](config.md) |
| Database schema & repositories | [database.md](database.md) |
| User authorization flow | [authorization.md](authorization.md) |
| Marta persona & system prompt | [persona-and-prompts.md](persona-and-prompts.md) |
| Agent SDK sessions | [session-management.md](session-management.md) |
| MCP tools | [mcp-tools.md](mcp-tools.md) |
| Telegram handlers & commands | [telegram-handlers.md](telegram-handlers.md) |
| Message buffer (debounce) | [message-buffer.md](message-buffer.md) |
| Response formatting | [formatting.md](formatting.md) |
| Scheduled triggers | [triggers.md](triggers.md) |
| Admin dashboard | [admin-dashboard.md](admin-dashboard.md) |
| Logging | [logging.md](logging.md) |
