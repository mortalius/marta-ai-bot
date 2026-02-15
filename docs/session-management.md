# Session Management

**File:** `src/services/session_manager.py`

## Overview

Manages per-user `ClaudeSDKClient` sessions. Each user gets a persistent session that maintains conversation history via the Agent SDK. Sessions are lazily created on first message and can be resumed from stored `agent_session_id` on bot restart.

## SessionManager

```python
SessionManager(config, user_repo, memory_repo, trigger_repo=None)
```

### State
- `_sessions: Dict[int, ClaudeSDKClient]` — in-memory session cache
- `_locks: Dict[int, asyncio.Lock]` — per-user locks for concurrent access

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
Refreshes system prompt by closing and recreating the session. Used after memory changes.

#### `save_session_id(user_id, session_id)`
Persists `agent_session_id` in the `users` table for resume on restart.

#### `close_session(user_id)` / `close_all()`
Gracefully close one or all sessions via `__aexit__()`.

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

Two separate mechanisms:

1. **`allowed_tools`** — restricts MCP tools only. List of `mcp__telegram-bot-tools__<name>` strings.
2. **`tools`** — controls built-in SDK tools (Bash, Read, Write, etc.). Populated from `ALLOWED_BUILTIN_SDK_TOOLS` env var.

**SDK bug**: `allowed_tools` has no effect on built-in tools. Only the `tools` parameter controls them.

### Default MCP Tools (always allowed)
- `remember_fact`, `get_memory`, `replace_memory`
- `get_weather`, `web_fetch`, `search_images`, `youtube_transcript`

### Conditional MCP Tools
- `web_search` — only if `TAVILY_API_KEY` is set
- `create_trigger`, `list_triggers`, `cancel_trigger` — only if trigger_repo provided
- `set_timezone` — only if user_repo provided

## Session Resume

1. On first message: session created, `agent_session_id` stored in DB
2. On bot restart: `get_or_create_client()` reads `agent_session_id` → passes as `resume=`
3. SDK resumes conversation context from where it left off
4. If resume fails (SDK version change, expired session): SDK creates fresh session gracefully

## Gotchas

- **System prompt fixed per session**: Memory updates require session recreation
- **One subprocess per user**: Each `ClaudeSDKClient` spawns a subprocess — monitor memory with many concurrent users
- **Session resume across SDK versions**: Old `session_id` may not work after SDK updates
- **Permission mode**: Set via `AGENT_PERMISSION_MODE` env var (default: `"default"`)
- **Bypass permissions in production**: `bypassPermissions` grants full shell access — dangerous with `Bash` tool enabled
