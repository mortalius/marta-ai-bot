# Session Management

**File:** `src/services/session_manager.py`

## Overview

Manages per-user message history with in-memory caching and DB persistence. The `HistoryManager` class replaces the old `SessionManager` — there are no subprocesses, no MCP server protocol, and no SDK client lifecycle to manage. pydantic-ai runs the agent in-process, so "session management" reduces to maintaining the conversation message list for each user.

## HistoryManager

```python
HistoryManager(config, user_repo, memory_repo, history_repo)
```

### Dependencies

| Parameter | Type | Purpose |
|---|---|---|
| `config` | `Config` | `history_max_messages` windowing limit |
| `user_repo` | `UserRepository` | User lookups (persona, timezone) |
| `memory_repo` | `UserMemoryRepository` | Memory text for system prompt |
| `history_repo` | `MessageHistoryRepository` | DB persistence of serialized message history |

### State

- `_cache: Dict[int, List[ModelMessage]]` — in-memory message history per user ID
- `_pending_context_init: Dict[int, Dict]` — user IDs pending context preservation after persona switch, with transition info (`old_persona`, `new_persona`)

### Key Methods

#### `get_message_history(user_id) -> List[ModelMessage]`
1. Check `_cache` — return if exists
2. Load JSON from DB via `history_repo.get_history_json()`
3. Deserialize with `ModelMessagesTypeAdapter.validate_json()`
4. On deserialization failure, start fresh (empty list)
5. Sanitize: if first message has orphaned tool results, scan forward to valid boundary via `_find_valid_start`
6. Cache and return

#### `save_message_history(user_id, messages)`
1. Apply windowing: if exceeds `config.history_max_messages`, find the nearest valid start boundary via `_find_valid_start` (scans backward to avoid splitting tool exchanges)
2. Update `_cache`
3. Serialize via `pydantic_core.to_json()` and persist to DB

#### `clear_history(user_id)`
Remove from cache and DB. Used by `/reset` command and context preservation flow.

#### `mark_context_init(user_id, old_persona, new_persona)` / `pop_context_init(user_id) -> Optional[Dict]`
Dict-based mechanism for context preservation on persona switches. `mark_context_init` stores transition info (`old_persona`, `new_persona`) keyed by user ID. `pop_context_init` returns the transition dict and removes it, or `None` if not set. Used by `set_persona` tool and WebApp persona switch.

#### `close_all()`
Flush all cached histories to DB on shutdown. Iterates `_cache`, serializes each, and persists. Called from `TelegramAIBot.shutdown()`.

## Message History Lifecycle

### Normal Message Flow
```
user sends message
  -> AgentService.process_message()
    -> history_manager.get_message_history(user_id)  # load from cache or DB
    -> agent.run(user_prompt, message_history=history)
    -> history_manager.save_message_history(user_id, result.all_messages())
```

### Windowing (Tool-Aware)
pydantic-ai does not have built-in context compaction. Instead, `save_message_history()` applies a sliding window: if the message list exceeds `history_max_messages` (default 100), old messages are trimmed from the beginning.

**Important:** The trim point is adjusted to land on a clean message boundary — a `ModelRequest` containing a `UserPromptPart`. This prevents orphaned `tool_result` blocks (whose corresponding `tool_use` was trimmed) from being sent to the API, which would cause a 400 error.

The algorithm (`_find_valid_start`):
1. Calculate ideal start: `len(messages) - max_messages`
2. If it's already a valid boundary (ModelRequest with UserPromptPart), use it
3. Otherwise scan **backward** to find the nearest valid boundary — this keeps slightly more messages than `max_messages` but preserves the full tool exchange
4. Fallback: scan forward (drops orphaned prefix)

On load (`get_message_history`), the same validation is applied to catch already-corrupted history from DB.

### Serialization Format
Messages are stored in the `agent_message_history` table as a single JSON blob per user. The format is pydantic-ai's native `ModelMessage` list, serialized via `ModelMessagesTypeAdapter` / `pydantic_core.to_json()`. This preserves tool calls, tool results, and multi-part content (text + images).

## Context Preservation on Persona Switch

When the user switches personas (via `set_persona` tool or WebApp UI), the full conversation history is reconstructed from the conversation log and passed to the new persona as `message_history`.

### Flow

**Tool-based** (`set_persona` in chat):
1. `set_persona` tool updates persona in DB, calls `history_manager.mark_context_init(user_id, old, new)`
2. Tool returns short acknowledgment; agent sends brief confirmation to user
3. On next message, handler detects the pending context init flag via `_maybe_launch_context_init`
4. Background `asyncio.create_task` fires `AgentService.initialize_session_with_context()`

**WebApp** (Profile → persona card):
1. `POST /api/personas` updates persona in DB, calls `_trigger_context_preservation(user_id, old, new)`
2. `mark_context_init` stores transition info, then `initialize_session_with_context` is scheduled via `asyncio.run_coroutine_threadsafe`

**Shared `initialize_session_with_context()` flow:**
   a. Pops transition info (`old_persona`, `new_persona`) from `_pending_context_init`
   b. Builds transition prompt via `build_context_init_prompt(old_key, new_key)` — includes persona names, backstories, and goal
   c. Loads last `HISTORY_MAX_MESSAGES` entries from `conversations` table (newest-first, then reversed)
   d. Reconstructs `ModelMessage` list: user → `ModelRequest(UserPromptPart)`, assistant → `ModelResponse(TextPart)`, each truncated to 500 chars
   e. Runs the agent with the transition prompt and `message_history=reconstructed` (new persona via dynamic instructions)
   f. Saves new history from the result
   g. Sends the agent's transformation message to the user

### Key Design Points
- **Unified prompt** — `build_context_init_prompt()` is the single transformation prompt used by both tool and webapp paths
- **No summary LLM call** — full history is reconstructed directly, no extra model invocation
- **Background task** — doesn't block the handler; user gets persona switch response immediately
- **History from DB** (not working memory) — the `conversations` table holds the flat text log; tool calls are not preserved but dialogue context is
- **Dict-based** — `Dict[int, Dict]` in memory stores transition info (old/new persona keys), no DB changes needed
- **Only persona switches** — `/reset` command does NOT set the flag (intentional fresh start)

## How System Prompt Works (No Session Restart Needed)

Unlike the old subprocess-based approach where system prompt was fixed per session, pydantic-ai rebuilds the system prompt on every `agent.run()` call via `@agent.instructions`:

```python
@agent.instructions
def build_instructions(ctx: RunContext[BotDeps]) -> str:
    user = ctx.deps.user_repo.get_user(ctx.deps.user_id)
    persona_name = user.persona if user and user.persona else "marta"
    memory_text = ctx.deps.memory_repo.get_memory_text(ctx.deps.user_id)
    narrative_text = deps.narrative_repo.get_narrative_text(user_id) if deps.narrative_repo else None
    episodes = deps.episode_repo.get_recent_episodes(user_id, limit=...) if deps.episode_repo else None
    return build_system_prompt(user, memory_text, persona_name,
                               narrative_text=narrative_text, episodes=episodes)
```

This means memory updates, persona changes, and narrative/episodic memory take effect on the very next message without any session restart.

## Comparison with Old Architecture

| Aspect | Old (claude-agent-sdk) | New (pydantic-ai) |
|---|---|---|
| Session = | Subprocess (`ClaudeSDKClient`) | Message list (`List[ModelMessage]`) |
| One per user | One subprocess per user | One cached list per user |
| Memory usage | Heavy (subprocess + MCP server) | Light (in-memory list + JSON blob in DB) |
| System prompt | Fixed at session creation | Dynamic per `agent.run()` via `@agent.instructions` |
| Session resume | Via `agent_session_id` stored in DB | Via deserialized message history from DB |
| Tool access | MCP server protocol, `allowed_tools` list | Native `@agent.tool`, conditional via `prepare` callbacks |
| Context compaction | Handled by Agent SDK internally | Sliding window (`history_max_messages`) |

## Tool Part Cleaning

### `_clean_tool_parts(messages, keep_recent)`

To reduce token usage in long conversations, `HistoryManager` strips `ToolCallPart` and `ToolReturnPart` from messages that are older than the most recent `keep_recent` messages (default: 20).

- **What is cleaned**: Tool call and tool return parts are removed from `ModelRequest`/`ModelResponse` messages that fall outside the recency window
- **What is preserved**: The text content of messages is always kept; only tool-specific parts are stripped
- **When it runs**: Applied during `save_message_history()` before persisting to DB
- **Purpose**: Tool parts can be verbose (e.g. web search results, memory dumps); removing them from older messages significantly reduces the JSON blob size and prompt token count on subsequent runs

## Gotchas

- **No subprocess management**: `HistoryManager` is purely a data manager. The agent runs in-process.
- **Windowing is lossy**: Old messages beyond the window are permanently discarded from the agent's context. The `conversations` table is ephemeral — messages are cleaned up after Reflection processes them.
- **Tool-aware trimming**: The window boundary is adjusted to avoid splitting tool call/result pairs. The actual message count may slightly exceed `history_max_messages` to preserve a complete tool exchange. With `agent_max_turns=25`, the overshoot is at most ~50 messages in the worst case (25 tool calls × 2 messages each).
- **JSON blob size**: With 100 messages including tool calls, the JSON blob can grow to several hundred KB. Monitor DB size with many active users.
- **Cache is per-process**: If running multiple bot instances (not currently supported), each would have its own cache and could overwrite each other's DB entries.
- **Deserialization failures**: If `ModelMessage` format changes between pydantic-ai versions, old history blobs may fail to deserialize. The code handles this gracefully by starting fresh.
