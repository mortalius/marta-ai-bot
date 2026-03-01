# Memory Services — Technical Implementation

**Files:** `src/services/reflection_service.py`, `src/services/consolidation_service.py`, `src/tools/mcp_tools.py` (memory tools), `src/ai/prompts.py` (prompt injection)

For the conceptual model (what each memory layer is and why) see [docs/memory-architecture.md](memory-architecture.md).

## Overview

Three mechanisms populate and maintain the memory layers:

1. **Agent tools** (`remember_fact`, `get_memory`, `replace_memory`) — user-facing, writes to Semantic Memory directly
2. **ReflectionService** — background, extracts Narrative + Episodic Memory from conversations
3. **ConsolidationService** — background loop, converts old episodes into Semantic Memory facts

All three share the same DB repositories but are wired independently.

## Data Flow

```
User message → AgentService.process_message()
  ├── Agent may call remember_fact → UserMemoryRepository.append_to_memory()
  ├── Conversation saved → ConversationRepository.add_message() (ephemeral buffer)
  └── After response: should_reflect()? → asyncio.create_task(run_reflection())
                                              │
                                              ▼
                                   ReflectionService.run_reflection()
                                     ├── → NarrativeRepository.save_narrative()
                                     ├── → EpisodeRepository.add_episodes()
                                     └── → ConversationRepository.delete_messages_before()

ConsolidationService._run_loop() (every N hours)
  └── For each user with old episodes:
        ├── LLM extracts facts
        ├── → UserMemoryRepository.append_to_memory()
        └── → EpisodeRepository.delete_episodes()
```

## ReflectionService

### Class

```python
ReflectionService(config, conversation_repo, narrative_repo, episode_repo, user_repo)
```

Stateless — no background loop, called on demand.

### Trigger Condition

`should_reflect(user_id)` checks:
```
user.total_messages - narrative.message_count_at_update >= config.memory_reflection_interval_messages
```

Called by `AgentService.process_message()` after every response. If true, reflection runs as `asyncio.create_task` — does not block the user.

### `run_reflection(user_id)` Flow

1. Load recent messages from `conversations` table (up to `memory_reflection_max_conversation_messages`, default 100)
2. Messages come in DESC order, reversed to chronological
3. Each message truncated to 800 chars
4. Format as `"User: ...\nAssistant: ..."` plain text
5. Prepend `REFLECTION_PROMPT` and call LLM

**LLM call details:**
- Model: `config.openrouter_summary_model` (fallback: `config.openrouter_model`)
- Provider: OpenRouter (`openrouter:{model}`)
- Temperature: 0.3
- Reasoning: disabled (`extra_body.reasoning.enabled = False`)
- Output type: `ReflectionOutput` (structured via pydantic-ai `output_type`)

6. Save narrative: `narrative_repo.save_narrative(user_id, text, total_messages)`
   - Upserts — one row per user, always overwritten
7. Save episodes: `episode_repo.add_episodes(user_id, [...])`
   - Each episode has `event_date` (parsed from `YYYY-MM-DD`) and `content`
   - Bad dates are skipped with warning
8. Cleanup conversations buffer: `conversation_repo.delete_messages_before(user_id, cutoff)`
   - Cutoff = newest message timestamp + 1ms epsilon (avoids deleting messages that arrived at the exact same time)

### Structured Output Model

```python
class ReflectionOutput(BaseModel):
    narrative: str      # 3-5 sentence conversation summary
    episodes: list[ReflectionEpisode]  # [{date: "YYYY-MM-DD", content: "..."}]
```

Field descriptions in the Pydantic model serve as format instructions — `REFLECTION_PROMPT` focuses on the task, not on the output format.

### Error Handling

- On any exception: logs error, returns `False`, conversations buffer is NOT deleted (preserves data for retry on next reflection cycle)

## ConsolidationService

### Class

```python
ConsolidationService(config, episode_repo, memory_repo, user_repo)
```

Stateful — runs as a background `asyncio.Task` with a periodic loop.

### Lifecycle

- `start()` → checks `config.memory_consolidation_enabled`, launches `_run_loop()` as task
- `stop()` → cancels task gracefully
- Wired in `main.py` during `start()`, stopped during `shutdown()`

### `_run_loop()` Flow

1. Initial delay: 60 seconds (don't consolidate on startup)
2. Loop: `_consolidate_all_users()` → sleep `config.memory_consolidation_interval_hours * 3600`
3. On error: log and continue loop

### `_consolidate_all_users()` Flow

1. Get all approved users via `user_repo.get_all_users(status_filter="approved")`
2. Calculate cutoff: `utcnow() - consolidation_episode_age_days`
3. For each user: get episodes older than cutoff
4. If old episodes exist → `_consolidate_user(user_id, episodes)`

### `_consolidate_user()` Flow

1. Load existing semantic memory: `memory_repo.get_memory_text(user_id)`
2. Format episodes as `"- YYYY-MM-DD: content"` lines
3. Build prompt with `CONSOLIDATION_PROMPT` (includes existing memory to avoid duplicates)
4. Call LLM

**LLM call details:**
- Model: same as reflection (`openrouter_summary_model` or `openrouter_model`)
- Temperature: 0.2
- Reasoning: disabled
- Output: raw text (NOT structured output — parses JSON manually)

5. Parse JSON response: expects `["- fact one", "- fact two"]`
   - Strips markdown fences if present
6. Append each fact: `memory_repo.append_to_memory(user_id, fact_text)`
7. Delete processed episodes: `episode_repo.delete_episodes(episode_ids)`

### Error Handling

- **JSONDecodeError**: logs error, deletes old episodes anyway (prevents infinite retry loop)
- **Other exceptions**: logs error, episodes are preserved (will retry next cycle)

### Note on Structured Output

ConsolidationService currently uses manual JSON parsing instead of pydantic-ai `output_type`. This is a known inconsistency with the project convention (see `CLAUDE.md` → "Prefer Structured Output"). Reflection uses structured output correctly.

## Agent Memory Tools

Defined in `src/tools/mcp_tools.py`, these give the agent direct write access to Semantic Memory.

### `remember_fact(fact: str)`
- Appends one fact to `user_memory.memory_text`
- Format: each fact on its own line, prefixed with `- `
- Enforces `config.memory_max_facts` limit — if reached, returns `ModelRetry` instructing the agent to call `get_memory` → `replace_memory` first

### `get_memory()`
- Returns full `memory_text` for the user
- Used by agent before `replace_memory` to avoid data loss

### `replace_memory(memory_text: str)`
- Replaces entire `memory_text` with new content
- Validates fact count against `memory_max_facts`
- Used for reorganization, deduplication, removing outdated facts

## Prompt Injection

In `src/ai/prompts.py`, `build_system_prompt()` injects all memory layers into the system prompt on every `agent.run()` call:

```
<narrative>
Summary of your recent conversation with this user:
{narrative_text}
Use this context naturally — don't reference it explicitly.
</narrative>

<episodes>
Significant moments from this user's life (recent history):
- 15 Jan 2025: started learning piano
- 20 Feb 2025: frustrated with tennis loss
Refer to these naturally when relevant — show that you remember.
</episodes>

<memory>
- Lives in Moscow
- Works as a programmer
- Prefers tea over coffee
Use these facts naturally to personalize your response.
</memory>
```

**Episodes limit:** Only the last N episodes are injected (`config.memory_episodic_max_in_prompt`, default 20). Episodes are loaded via `episode_repo.get_recent_episodes()` — ordered by `event_date DESC`, then reversed to chronological.

## DB Tables

| Table | Model | Purpose | Rows per user |
|---|---|---|---|
| `conversations` | `Conversation` | Ephemeral text buffer for reflection | Variable (cleared after each reflection) |
| `user_memory` | `UserMemory` | Semantic memory (facts) | 1 (single text blob) |
| `user_narrative` | `UserNarrative` | Narrative summary | 1 (overwritten each reflection) |
| `user_episodes` | `UserEpisode` | Episodic memory entries | Accumulates (old ones consolidated) |

See [docs/database.md](database.md) for full schema details.

## Repositories

### ConversationRepository
- `add_message(user_id, username, role, content, tokens)` — append to buffer
- `get_recent_messages(user_id, limit)` — returns DESC by timestamp
- `delete_messages_before(user_id, before_timestamp)` — reflection cleanup
- `delete_user_conversations(user_id)` — full wipe (used by admin)

### NarrativeRepository
- `get_narrative_text(user_id) → str` — returns text or empty string
- `get_message_count_at_update(user_id) → int` — for reflection trigger check
- `save_narrative(user_id, text, message_count)` — upsert (one row per user)

### EpisodeRepository
- `add_episodes(user_id, [{event_date, content}])` — batch insert
- `get_recent_episodes(user_id, limit)` — for prompt injection (returns chronological)
- `get_old_episodes(user_id, older_than)` — for consolidation
- `delete_episodes(episode_ids)` — after consolidation

### UserMemoryRepository
- `get_memory_text(user_id) → str` — for prompt injection and agent tools
- `set_memory_text(user_id, text)` — full replace (used by `replace_memory` tool)
- `append_to_memory(user_id, fact) → str` — used by `remember_fact` tool and consolidation
- `count_memory_facts(user_id) → int` — for limit enforcement

## Wiring

### ReflectionService
Wired in `main.py` during `initialize()`:
```python
reflection_service = ReflectionService(config, conversation_repo, narrative_repo, episode_repo, user_repo)
agent_service._reflection_service = reflection_service
```
Called from `AgentService.process_message()` via `asyncio.create_task`.

### ConsolidationService
Wired in `main.py` during `start()`:
```python
self._consolidation_service = ConsolidationService(config, episode_repo, memory_repo, user_repo)
await self._consolidation_service.start()
```
Uses **scheduler DB session** (separate from main handler) to avoid SQLite lock contention.

Stopped in `shutdown()`:
```python
await self._consolidation_service.stop()
```

## Configuration

| Parameter | Default | Used by |
|---|---|---|
| `MEMORY_REFLECTION_INTERVAL_MESSAGES` | 80 | ReflectionService — trigger threshold |
| `MEMORY_REFLECTION_MAX_CONVERSATION_MESSAGES` | 100 | ReflectionService — max messages to analyze |
| `MEMORY_EPISODIC_MAX_IN_PROMPT` | 20 | Prompt injection — episodes limit |
| `MEMORY_CONSOLIDATION_ENABLED` | `true` | ConsolidationService — on/off |
| `MEMORY_CONSOLIDATION_INTERVAL_HOURS` | 24 | ConsolidationService — loop interval |
| `MEMORY_CONSOLIDATION_EPISODE_AGE_DAYS` | 90 | ConsolidationService — episode age threshold |
| `MEMORY_MAX_FACTS` | 200 | Agent tools — semantic memory limit |
| `OPENROUTER_SUMMARY_MODEL` | (none) | Both services — LLM model override |

See [docs/config.md](config.md) for full config reference.

## Gotchas

- **Reflection is async fire-and-forget**: Runs via `asyncio.create_task` — if the bot shuts down during reflection, work is lost. Conversations buffer is preserved in this case (cleanup happens only on success).
- **Conversation cleanup is destructive**: After successful reflection, messages are deleted from `conversations`. If the reflection output is bad, the source data is gone. The 1ms epsilon on cutoff prevents edge-case data loss.
- **Consolidation deletes on parse failure**: If JSON parsing fails, episodes are still deleted to prevent infinite retry. This means some episodic data can be lost silently.
- **No deduplication in episodes**: `add_episodes()` does not check for duplicate content. The same event can be extracted multiple times across reflection runs.
- **Memory text is a single blob**: `user_memory.memory_text` is one Text column, not normalized rows. Consolidation appends with `\n- ` prefix. The `replace_memory` tool is the only way to reorganize.
- **Consolidation shares scheduler DB session**: Uses the same separate session as `TriggerScheduler` to avoid contention with the main handler.
- **LLM model for both services**: Both use `openrouter_summary_model` (if set), otherwise fall back to `openrouter_model`. There's no way to use different models for reflection vs consolidation.
- **ConsolidationService doesn't use structured output**: Parses raw JSON string instead of pydantic-ai `output_type`. See note above.
