# Agent Tools

**File:** `src/tools/mcp_tools.py`

## Overview

Agent tools are native pydantic-ai tools registered on the `Agent[BotDeps]` instance via `register_tools(agent)`. Each tool receives a `RunContext[BotDeps]` as its first argument, giving access to user ID, repositories, config, and other runtime context through dependency injection.

Tools are plain `@agent.tool`-decorated async functions. No MCP protocol, no subprocess, no closure-based scoping -- dependencies come from `BotDeps` (see `src/ai/deps.py`).

## Registration

```python
from src.tools.mcp_tools import register_tools

agent = Agent("anthropic:claude-...", deps_type=BotDeps)
register_tools(agent)
```

Called once at agent creation time in `session_manager.py`.

## Tool Reference

### Memory Tools

| Tool | Args | Description |
|---|---|---|
| `remember_fact` | `fact: str` | Appends a fact to user's memory. Enforces per-user limit (`MEMORY_MAX_FACTS`, default 200). Returns `count/max`. Uses `ModelRetry` if limit reached. |
| `get_memory` | -- | Returns full memory text. Call before `replace_memory`. |
| `replace_memory` | `memory_text: str` | Replaces entire memory. Format: `- fact` per line. Rejects via `ModelRetry` if exceeds max facts limit. |

### Information Tools

| Tool | Args | API/Library | Notes |
|---|---|---|---|
| `get_weather` | `location: str` | Open-Meteo + aiohttp | Geocoding then forecast. Free, no API key. |
| `web_search` | `query: str, max_results: int` | Tavily (sync client) | **Conditional**: hidden via `prepare` callback when `TAVILY_API_KEY` not set. |
| `web_fetch` | `url: str` | httpx + trafilatura | Fetch URL, extract text. Max length from `BotDeps.web_fetch_max_length`. |
| `search_images` | `query: str, max_results: int` | duckduckgo-search (DDGS) | Free, no API key. `run_in_executor` for sync lib. Max 5 results. |
| `youtube_transcript` | `url: str` | youtube-transcript-api | Fetches subtitles. Priority: manual(ru>en>any) > auto(en>ru>any). |

### Calendar Tools

The calendar system has three entities: **events** (calendar entries), **reminders** (scheduled messages, no LLM), and **tasks** (scheduled agent actions). See [triggers.md](triggers.md).

#### Event Tools

| Tool | Args | Description |
|---|---|---|
| `create_event` | `title, start_at_iso, end_at_iso="", all_day=False, location="", description=""` | Create a calendar event. Returns event ID. |
| `list_events` | `days_ahead: int = 7, days_behind: int = 0` | List user's calendar events — upcoming and optionally past (max 90 days each direction). |
| `update_event` | `event_id: int, title="", start_at_iso="", end_at_iso="", location="", description=""` | Update an existing event by ID. Only provided fields are updated. |
| `delete_event` | `event_id: int` | Delete a calendar event by ID. |

#### Trigger Tools (Reminders & Tasks)

| Tool | Args | Description |
|---|---|---|
| `create_reminder` | `name, message, fire_at_iso="", cron_expression="", event_id=0` | Create a reminder — delivers a fixed message at scheduled time. One-shot: `fire_at_iso` (UTC). Recurring: `cron_expression` only (user's **local timezone**, `fire_at_iso` ignored). Optional `event_id` links to a calendar event. |
| `create_task` | `name, instruction, fire_at_iso="", cron_expression=""` | Create a scheduled task — wakes up the agent to execute an instruction with full tool access. One-shot: `fire_at_iso` (UTC). Recurring: `cron_expression` only (user's **local timezone**). |
| `list_schedule` | -- | List user's active reminders and tasks. |
| `cancel_reminder` | `trigger_id: int` | Cancel a reminder or task by ID. |

### Note Tools

| Tool | Args | Description |
|---|---|---|
| `create_note` | `title: str, content: str, labels: list[str] \| None` | Create a new personal note. Fails if a note with the same title already exists (use `edit_note` to update). Max title/content length from config. Optional labels (max `NOTE_MAX_LABELS_PER_NOTE`). |
| `edit_note` | `note_id: int, title: str \| None, content: str \| None, labels: list[str] \| None` | Edit an existing note by ID. Only provided fields are updated. Also use when user wants to add content to a note. Call `list_notes` first to find the ID. Same validation as `create_note`. |
| `list_notes` | -- | Returns list of all note titles with IDs and labels. Also lists all unique user labels. Call FIRST before `get_note`, `delete_note`, `edit_note`, or label operations. |
| `get_note` | `title: str` | Read specific note's full content into model context for processing (summarize, translate, analyze, edit). Title must be EXACT from `list_notes`. |
| `delete_note` | `note_id: int` | Delete a note by its ID. Requires user confirmation via inline buttons (`_require_approval`). Call `list_notes` first to find the ID. |
| `add_note_label` | `note_id: int, label: str` | Add a single label to a note. Validates per-note and per-user label limits. Prefer reusing existing labels. |
| `delete_note_label` | `note_id: int, label: str` | Remove a single label from a note. |
| `generate_note_link` | `note_id: int` | Send an inline button with WebAppInfo deep link that opens a specific note in the Mini App. Falls back to text if webapp not available. |

### Persona Tools

| Tool | Args | Description |
|---|---|---|
| `list_personas` | -- | Returns list of available personas with descriptions and marks current. |
| `set_persona` | `persona_name: str` | Switch user's persona. Validates against `PERSONAS` dict, updates DB, marks context for reinitialization. Updates Mini App menu button emoji. |

### User Tools

| Tool | Args | Description |
|---|---|---|
| `set_timezone` | `timezone: str` | Set IANA timezone (e.g. "Europe/Moscow"). Validated via pytz. |

## Dependency Injection (BotDeps)

Tools access all context through `RunContext[BotDeps]`. The `BotDeps` dataclass (`src/ai/deps.py`) provides:

```python
@dataclass
class BotDeps:
    user_id: int
    username: Optional[str]
    first_name: Optional[str]
    session_factory: Any      # async_sessionmaker (for batch transactions)
    memory_repo: Any          # UserMemoryRepository
    trigger_repo: Any         # TriggerRepository
    user_repo: Any            # UserRepository
    note_repo: Any            # NoteRepository
    config: Config
    history_manager: Any      # HistoryManager (for persona switch)
    event_repo: Any = None    # EventRepository
    narrative_repo: Any = None
    episode_repo: Any = None
    bot: Any = None           # Telegram Bot instance
    chat_id: Any = None       # Telegram chat_id
    approval_manager: Any = None
    user_timezone: Optional[str] = None
    tavily_api_key: Optional[str] = None
    web_fetch_max_length: int = 25000
    web_search_snippet_length: int = 300
```

## Conditional Tool Visibility

The `web_search` tool uses pydantic-ai's `prepare` callback to conditionally hide itself:

```python
async def _web_search_prepare(
    ctx: RunContext[BotDeps], tool_def: ToolDefinition
) -> ToolDefinition | None:
    if ctx.deps.tavily_api_key:
        return tool_def
    return None  # Tool hidden from agent

@agent.tool(prepare=_web_search_prepare)
async def web_search(ctx: RunContext[BotDeps], query: str, ...) -> str:
    ...
```

When `TAVILY_API_KEY` is not configured, the tool is completely invisible to the model.

## Error Handling

Tools use `ModelRetry` from pydantic-ai to signal recoverable errors back to the agent. The agent sees the error message and can adjust its approach:

```python
from pydantic_ai import ModelRetry

raise ModelRetry("Memory limit reached. Call get_memory first.")
```

Unrecoverable errors (network failures, API errors) are also raised as `ModelRetry` so the agent can inform the user.

## Adding a New Tool

1. Define `@agent.tool`-decorated async function inside `register_tools()` in `src/tools/mcp_tools.py`:
   ```python
   @agent.tool
   async def my_tool(ctx: RunContext[BotDeps], arg1: str, arg2: int = 5) -> str:
       """Tool description for the agent.

       Args:
           arg1: Description of arg1.
           arg2: Description of arg2.
       """
       # Access deps via ctx.deps.*
       return "result string"
   ```
2. If the tool needs conditional visibility, add a `prepare` callback (see `web_search` pattern above).
3. Update this doc.

## Tool Approval

Some tools can require user confirmation before executing. When configured, the tool sends inline Telegram buttons ("Да" / "Нет") and pauses execution until the user responds or a timeout expires.

**Configuration:**
- `TOOLS_REQUIRE_APPROVAL` — comma-separated list of tool names (e.g. `set_persona,replace_memory`)
- `TOOL_APPROVAL_TIMEOUT` — seconds before auto-deny (default: 60)

**How it works:**
1. Tool calls `_require_approval(ctx, tool_name, description)` before performing the action
2. If the tool is in the approval list and `bot`/`chat_id` are available, `ToolApprovalManager.request_approval()` sends inline buttons
3. User clicks "Да" → tool proceeds; "Нет" or timeout → `ModelRetry` raised, agent reports denial
4. The confirmation message is deleted after resolution

**Trigger agents** (no `bot`/`chat_id`) silently skip approval — tools execute without buttons.

**Implementation:** `src/services/approval_manager.py` (`ToolApprovalManager`), helper `_require_approval()` in `src/tools/mcp_tools.py`.

## Gotchas

- **`web_search` blocks event loop**: Uses synchronous `TavilyClient.search()` in async context
- **`search_images` uses executor**: `DDGS().images()` is sync, wrapped in `run_in_executor`
- **`youtube_transcript` uses executor**: `YouTubeTranscriptApi` is sync, wrapped in `run_in_executor`
- **`remember_fact` enforces limit**: raises `ModelRetry` if `memory_max_facts` reached, instructing agent to consolidate via `replace_memory`
- **`replace_memory` enforces limit**: raises `ModelRetry` if new text exceeds `memory_max_facts` lines
- **`create_reminder`/`create_task` validate**: per-user limit, cron interval minimum, ISO datetime parsing
- **`set_persona` context reinit**: Calls `history_manager.mark_context_init(user_id, old, new)` to store transition info; `initialize_session_with_context` then sends the transformation message via `build_context_init_prompt`
