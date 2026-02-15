# MCP Tools

**File:** `src/tools/mcp_tools.py`

## Overview

MCP tools are created per-user via closure pattern: `create_bot_mcp_server(user_id, memory_repo, ...)` captures `user_id` in each tool function. Returns an SDK MCP server registered as `"telegram-bot-tools"`.

Tools are referenced in code as `mcp__telegram-bot-tools__<name>`.

## Canonical Tool List

Defined in `MCP_TOOL_NAMES` constant:

```python
MCP_TOOL_NAMES = [
    "mcp__telegram-bot-tools__remember_fact",
    "mcp__telegram-bot-tools__get_memory",
    "mcp__telegram-bot-tools__replace_memory",
    "mcp__telegram-bot-tools__get_weather",
    "mcp__telegram-bot-tools__web_fetch",
    "mcp__telegram-bot-tools__search_images",
    "mcp__telegram-bot-tools__youtube_transcript",
    "mcp__telegram-bot-tools__create_trigger",
    "mcp__telegram-bot-tools__list_triggers",
    "mcp__telegram-bot-tools__cancel_trigger",
    "mcp__telegram-bot-tools__set_timezone",
]
```

## Tool Reference

### Memory Tools

| Tool | Args | Description |
|---|---|---|
| `remember_fact` | `fact: str` | Appends a fact to user's memory. Returns entry count. |
| `get_memory` | — | Returns full memory text. Call before `replace_memory`. |
| `replace_memory` | `memory_text: str` | Replaces entire memory. Format: `- fact` per line. |

### Information Tools

| Tool | Args | API/Library | Notes |
|---|---|---|---|
| `get_weather` | `location: str` | Open-Meteo + aiohttp | Geocoding → forecast. Free, no API key. |
| `web_search` | `query: str, max_results: int` | Tavily (sync client) | **Conditional**: only if `TAVILY_API_KEY` set. |
| `web_fetch` | `url: str` | httpx + trafilatura | Fetch URL → extract text. Max length from config. |
| `search_images` | `query: str, max_results: int` | duckduckgo-search (DDGS) | Free, no API key. `run_in_executor` for sync lib. Max 5 results. |
| `youtube_transcript` | `url: str` | youtube-transcript-api | Fetches subtitles. Priority: manual(ru>en>any) > auto(en>ru>any). |

### Trigger Tools (conditional: `trigger_repo is not None`)

| Tool | Args | Description |
|---|---|---|
| `create_trigger` | `name, action_type, action_payload, fire_at_iso, cron_expression` | Create scheduled trigger. See [triggers.md](triggers.md). |
| `list_triggers` | — | List user's active triggers. |
| `cancel_trigger` | `trigger_id: int` | Cancel a trigger by ID. |

### User Tools (conditional: `user_repo is not None`)

| Tool | Args | Description |
|---|---|---|
| `set_timezone` | `timezone: str` | Set IANA timezone (e.g. "Europe/Moscow"). Validated via pytz. |

## Factory Function

```python
create_bot_mcp_server(
    user_id: int,
    memory_repo,
    trigger_repo=None,      # Enables trigger tools
    user_repo=None,          # Enables set_timezone
    config=None,             # Needed for trigger limits
    user_timezone=None,      # User's IANA timezone
    tavily_api_key=None,     # Enables web_search
    web_fetch_max_length=5000,
) → SDK MCP Server
```

All tools are defined as `@tool`-decorated async functions inside the factory. They capture `user_id` and repos via closure.

## Adding a New MCP Tool

1. Define `@tool`-decorated function inside `create_bot_mcp_server()`:
   ```python
   @tool("my_tool", "Description for the agent", {"arg1": str, "arg2": int})
   async def my_tool(args: dict[str, Any]) -> dict[str, Any]:
       # Access user_id, memory_repo, etc. via closure
       return {"content": [{"type": "text", "text": "result"}]}
   ```
2. Append to `tools_list`: `tools_list.append(my_tool)`
3. Add tool name to `MCP_TOOL_NAMES` list in `mcp_tools.py`
4. Add to `allowed_tools` in `session_manager.py` (prefixed as `mcp__telegram-bot-tools__<name>`)

## Tool Response Format

All tools return:
```python
{"content": [{"type": "text", "text": "..."}]}
# or on error:
{"content": [{"type": "text", "text": "..."}], "is_error": True}
```

## Gotchas

- **`web_search` blocks event loop**: Uses synchronous `TavilyClient.search()` in async context
- **`search_images` uses executor**: `DDGS().images()` is sync, wrapped in `run_in_executor`
- **`youtube_transcript` uses executor**: `YouTubeTranscriptApi` is sync, wrapped in `run_in_executor`
- **Closure scope**: Each user gets a fresh MCP server instance — tools are scoped to that user
- **`create_trigger` validates**: per-user limit, cron interval minimum, ISO datetime parsing
