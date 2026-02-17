# Session Management

**File:** `src/services/session_manager.py`

## Overview

Manages per-user `ClaudeSDKClient` sessions. Each user gets a persistent session that maintains conversation history via the Agent SDK. Sessions are lazily created on first message and can be resumed from stored `agent_session_id` on bot restart.

## SessionManager

```python
SessionManager(config, user_repo, memory_repo, trigger_repo=None, note_repo=None, conversation_repo=None, bot=None)
```

### State
- `_sessions: Dict[int, ClaudeSDKClient]` — in-memory session cache
- `_locks: Dict[int, asyncio.Lock]` — per-user locks for concurrent access
- `_pending_context_init: Set[int]` — user IDs pending context preservation after internal reset

### Key Methods

#### `get_or_create_client(user_id, username, first_name) → ClaudeSDKClient`
1. Check `_sessions` cache → return if exists
2. Load `user.agent_session_id` from DB for resume
3. Create MCP server scoped to user (`create_bot_mcp_server()`)
4. Build `allowed_tools` list (MCP tool names)
5. Build `ClaudeAgentOptions`
6. Create `ClaudeSDKClient` + `__aenter__()`
7. Store in `_sessions`

#### `update_system_prompt(user_id, username, first_name)`
Refreshes system prompt by closing and recreating the session. Used after memory changes. Marks user for context preservation (`mark_context_init`) before closing so the new session gets a conversation summary.

#### `mark_context_init(user_id)` / `pop_context_init(user_id) → bool`
Flag-based mechanism for context preservation on internal resets. `mark_context_init` adds user to `_pending_context_init` set. `pop_context_init` checks and clears the flag, returning `True` if it was set. Used by `set_persona` tool and `update_system_prompt`.

#### `save_session_id(user_id, session_id)`
Persists `agent_session_id` in the `users` table for resume on restart.

#### `detach_session(user_id)`
Remove session from cache WITHOUT killing the client subprocess. Used by `set_persona` and `update_system_prompt` — they run inside the current session's tool execution, so killing the client would cancel the ongoing query. The current query/response finishes normally on the detached client; the next message creates a fresh session.

#### `close_session(user_id)` / `close_all()`
Gracefully close one or all sessions via `__aexit__()`. Only call from OUTSIDE a running session (e.g. `/reset` command, shutdown).

## ClaudeAgentOptions

```python
ClaudeAgentOptions(
    model=config.claude_model,
    system_prompt={
        "type": "preset",
        "preset": "",           # Empty = no Claude Code identity
        "append": system_prompt_text,
    },
    permission_mode=config.agent_permission_mode,
    tools=builtin_tools or None,        # Built-in SDK tools whitelist
    mcp_servers={"telegram-bot-tools": mcp_server},
    allowed_tools=allowed_tools,        # MCP tool names only
    max_turns=config.agent_max_turns,
    max_budget_usd=config.agent_max_budget_usd,
    resume=resume_id,                   # Session ID for continuation
)
```

## Tool Access Control

### SDK Permission Model (reference)

Claude Agent SDK проверяет разрешения **сверху вниз** при каждом вызове инструмента. Первый уровень, давший ответ — побеждает:

```
1. Видимость: tools / mcp_servers / allowed_tools / disallowed_tools
   └─ Определяет какие инструменты Claude ВИДИТ и может вызвать
2. Hooks (settings.json / код)
   └─ Могут allow/deny/pass до проверки правил
3. Permission Rules (settings.json)
   └─ deny → block, allow → permit, ask → prompt
4. Permission Mode (default / acceptEdits / bypassPermissions)
   └─ Определяет что авто-апрувится
5. canUseTool callback
   └─ Финальное программное решение (если предыдущие уровни не ответили)
```

#### Ключевые параметры ClaudeAgentOptions

| Параметр | Что делает | Тип контроля |
|---|---|---|
| `tools` | Какие built-in инструменты Claude **видит** (Read, Edit, Glob...) | Видимость |
| `mcp_servers` | Какие MCP-серверы подключены | Видимость |
| `allowed_tools` | Белый список — только эти тулы доступны. Поддерживает wildcards (`mcp__github__*`) | Видимость |
| `disallowed_tools` | Чёрный список — эти тулы скрыты даже если доступны через `tools`/MCP | Видимость |
| `permission_mode` | `default` = ничего не авто-апрувится, `acceptEdits` = файловые операции, `bypassPermissions` = всё | Авто-апрув |
| `can_use_tool` | Async callback, вызывается если предыдущие уровни не решили. Возвращает `Allow`/`Deny` | Runtime-решение |

#### Когда вызывается `can_use_tool`

- `default` mode → вызывается для **всех** инструментов (ничего не авто-апрувится)
- `acceptEdits` mode → вызывается для не-файловых инструментов
- `bypassPermissions` mode → **НЕ вызывается** (всё авто-апрувится)

### Наша реализация

Три слоя defense-in-depth:

1. **`tools` + `allowed_tools`** (видимость) — Claude видит только разрешённые built-in и MCP-инструменты. `ALWAYS_BLOCKED_TOOLS` фильтруются из `tools` param даже если указаны в конфиге.
2. **`can_use_tool` callback** (runtime) — перехватывает каждый вызов:
   - `ALWAYS_BLOCKED_TOOLS` (Bash, ComputerTool) → `Deny`
   - MCP-инструменты (`mcp__` префикс) → `Allow`
   - Built-in инструменты → проверка по allowlist, если не в списке → `Deny`
3. **Config validation** (startup) — отклоняет неизвестные имена в `ALLOWED_BUILTIN_SDK_TOOLS`, предупреждает если указаны заблокированные.

> **Почему не `disallowed_tools`?** Параметр `disallowed_tools` из SDK дал бы один барьер (видимость). Наш подход с `ALWAYS_BLOCKED_TOOLS` + `can_use_tool` даёт два независимых барьера: фильтрация при создании сессии + runtime callback.

### Constants (in `session_manager.py`)

- **`ALWAYS_BLOCKED_TOOLS`** — `{"Bash", "ComputerTool"}` — blocked regardless of config
- **`KNOWN_BUILTIN_TOOLS`** — full set of known SDK tools, used for config validation

### Default MCP Tools (always allowed)
- `remember_fact`, `get_memory`, `replace_memory`
- `get_weather`, `web_fetch`, `search_images`, `youtube_transcript`

### Conditional MCP Tools
- `web_search` — only if `TAVILY_API_KEY` is set
- `create_trigger`, `list_triggers`, `cancel_trigger` — only if trigger_repo provided
- `set_timezone` — only if user_repo provided
- `show_note` — direct-send note display (requires `bot` + `chat_id`; falls back to text for trigger agents)

## Session Resume

1. On first message: session created, `agent_session_id` stored in DB
2. On bot restart: `get_or_create_client()` reads `agent_session_id` → passes as `resume=`
3. SDK resumes conversation context from where it left off
4. If resume fails (SDK version change, expired session): SDK creates fresh session gracefully

## Context Preservation on Internal Reset

When the bot performs an internal session reset (persona switch via `set_persona`, or prompt refresh via `update_system_prompt`), the new session would normally lose all conversation context. The context preservation mechanism prevents this:

### Flow
1. `set_persona` or `update_system_prompt` calls `mark_context_init(user_id)` before closing the session
2. The old agent finishes its response (e.g. "I'm transforming...") and the handler sends it to the user
3. Handler detects pending context init flag via `_pending_context_init` set
4. Background `asyncio.create_task` fires `AgentService.initialize_session_with_context()`:
   a. Generates summary via Anthropic Haiku from last 20 DB messages
   b. Creates new session via `get_or_create_client()`
   c. Sends summary + init instruction as first query
   d. Collects agent's "ready" response
   e. Sends response to user via `send_formatted_message()`

### Key Design Points
- **Haiku for summarization** — cheapest model, fast (~1s), sufficient for summary quality
- **Background task** — doesn't block the handler, user gets the persona switch response immediately
- **Summary from DB** (not SDK) — SDK client is already closed; DB has conversation history
- **Flag-based** — simple `Set[int]` on SessionManager, no DB changes needed
- **Only internal resets** — `/reset` command does NOT set the flag (intentional fresh start)

## Gotchas

- **System prompt fixed per session**: Memory updates require session recreation
- **One subprocess per user**: Each `ClaudeSDKClient` spawns a subprocess — monitor memory with many concurrent users
- **Session resume across SDK versions**: Old `session_id` may not work after SDK updates
- **Permission mode**: Set via `AGENT_PERMISSION_MODE` env var (default: `"default"`)
- **Bypass permissions in production**: `bypassPermissions` grants full shell access — dangerous with `Bash` tool enabled
- **Always-blocked tools**: `Bash` and `ComputerTool` are blocked by `can_use_tool` callback even if added to `ALLOWED_BUILTIN_SDK_TOOLS`
- **Trigger agents**: Get `tools=None` + empty allowlist in `can_use_tool` — no built-in tools at all
