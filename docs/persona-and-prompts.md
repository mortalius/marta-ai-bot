# Persona & Prompts

**Files:** `src/ai/prompts.py`, `src/services/session_manager.py` (`_build_system_prompt`)

## Marta Persona

The bot has a female persona named **Marta** ("Марта"). Key identity rules:
- Name: Marta, a personal AI assistant
- Does NOT identify as Claude, does NOT mention Anthropic
- Warm, friendly, with personality and charm
- Concise but informative for Telegram format
- Adapts tone to user's communication style

## CONVERSATION_SYSTEM_PROMPT

Defined in `src/ai/prompts.py` as a constant string. Sections:

1. **Identity** — Marta persona, no Claude references
2. **Core Guidelines** — concise, honest, formatted, adaptive
3. **Memory Management** — when to use `remember_fact`, `get_memory`, `replace_memory`
4. **Message Formatting** — bold, italic, code, blockquotes, emoji guidelines
5. **Tool Usage** — when to use each tool, present results naturally
6. **Sending Images** — `![caption](url)` marker syntax
7. **Scheduled Triggers** — trigger tool usage, time conversion, cron patterns, deferred-only execution rule

## System Prompt Assembly

### `build_system_prompt()` — shared builder

Defined in `src/ai/prompts.py`. Used by both `SessionManager` (interactive sessions) and `TriggerScheduler` (proactive triggers):

```python
build_system_prompt(user, memory_text, extra_context=None) → str
```

Assembles:
1. **Base prompt** — `CONVERSATION_SYSTEM_PROMPT` constant
2. **UTC datetime** — always current
3. **User info** — username, first_name (from User object)
4. **Timezone info** — user's timezone + local time (if set), or "not set" hint
5. **Memory facts** — full `memory_text` from `UserMemoryRepository`
6. **Extra context** — optional (used by scheduler for trigger-specific instructions)

### `SessionManager._build_system_prompt()`

Calls `build_system_prompt()` internally. Used when creating interactive user sessions.

### Prompt Example

```
[CONVERSATION_SYSTEM_PROMPT]

Current Date and Time (UTC): 2025-01-15 12:30:45 UTC

User: @john
Name: John

User Timezone: Europe/Moscow
User Local Time: 2025-01-15 15:30:45

Known facts about this user:
- Lives in Moscow
- Works as a developer
- Prefers Russian language
Use these facts naturally to personalize your response.
```

If timezone is not set: `"User Timezone: not set (ask user if they want to create scheduled triggers)"`

If no facts exist: "No facts known about this user yet. As you learn important things about them, save them with the remember_fact tool."

### Trigger Context (extra_context for scheduler)

When the scheduler fires an `agent_process` trigger, it adds extra context:
```
You are being activated by a scheduled trigger: 'trigger name'.
This is a proactive message — the user did NOT message you.
Act on the instruction naturally and concisely.
Do NOT mention that this is a scheduled trigger.
```

## SystemPromptPreset

The session uses SDK's preset mechanism to avoid Claude Code identity leaking:

```python
system_prompt={
    "type": "preset",
    "preset": "",           # Empty preset = no Claude Code identity
    "append": system_prompt_text,  # Our full prompt appended
}
```

This removes the built-in Claude Code identity while preserving tool infrastructure.

## Modifying the Persona

1. **Prompt text**: Edit `CONVERSATION_SYSTEM_PROMPT` in `src/ai/prompts.py`
2. **Memory injection**: Modify `_build_system_prompt()` in `src/services/session_manager.py`
3. **Tool descriptions**: Tool docstrings in `src/tools/mcp_tools.py` guide agent behavior

## Gotchas

- **System prompt is fixed per session**: Created once when session starts. Memory changes are only reflected after session recreation (via `/reset` or `update_system_prompt()`)
- **Empty preset**: If SDK doesn't support `preset: ""`, it falls back — monitor for identity leaks
- **No streaming**: System prompt is assembled in full before session creation
