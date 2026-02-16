# Limit Dangerous Tool Access
> Status: done

## Description
Ограничить доступ к опасным встроенным инструментам типа `BashTool`, `ComputerTool` и т.д. Сейчас Agent SDK позволяет включать built-in tools — нужно контролировать, какие из них доступны пользователям, чтобы не дать shell-доступ через бота.

## Implementation

Three layers of defense-in-depth in `src/services/session_manager.py`:

1. **`ALWAYS_BLOCKED_TOOLS`** — `frozenset({"Bash", "ComputerTool"})`. Filtered out from `tools` param before passing to SDK, AND blocked by the permission callback. Cannot be overridden via config.
2. **`can_use_tool` permission callback** (`_build_permission_callback()`) — intercepts every tool call at runtime. Denies blocked tools, allows MCP tools, denies unlisted built-ins. Applied to both user sessions and trigger agents.
3. **Config validation** (`src/utils/config.py`) — rejects unknown tool names in `ALLOWED_BUILTIN_SDK_TOOLS` at startup; warns if blocked tools are listed.

Constants:
- `ALWAYS_BLOCKED_TOOLS` — tools blocked regardless of config
- `KNOWN_BUILTIN_TOOLS` — all known SDK tools (Read, Write, Edit, Glob, Grep, Bash, ComputerTool, WebFetch, WebSearch, NotebookEdit), used for validation