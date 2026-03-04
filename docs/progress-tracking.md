# Tool Progress Tracking

## Overview

When the agent processes a message, a `ToolProgressTracker` shows real-time emoji status in the Telegram chat so the user can see what the agent is doing. The status message appears immediately and updates as tools are called, then is deleted before the final response.

## User Experience

**Simple message (no tools):**
```
User: "Привет!"
Bot:  💭                    ← appears briefly while LLM generates response
Bot:  [status deleted]      ← status message removed
Bot:  "Привет! Как дела?"   ← final response arrives
```

**Single tool:**
```
User: "Какая погода в Москве?"
Bot:  💭                          ← thinking
Bot:  🌤 checking weather...     ← agent called get_weather
Bot:  [status deleted]
Bot:  "В Москве сейчас +15°C..." ← response
```

**Multiple tools:**
```
User: "Найди новости про AI и сохрани заметку"
Bot:  💭                                    ← thinking
Bot:  🔍 searching the web...              ← agent called web_search
Bot:  🔍📝 note...                          ← agent called add_note
Bot:  [status deleted]
Bot:  "Вот что я нашёл... Заметка сохранена" ← response
```

**Same tool called multiple times:**
```
User: "Погода в Москве и Питере"
Bot:  🌤 checking weather...
Bot:  🌤🌤 checking weather...    ← each call adds another emoji
```

The status message is always deleted before the final response, so the user sees a clean chat.

## Emoji Mapping

| Tool | Emoji | Label |
|------|-------|-------|
| `remember_fact`, `get_memory`, `replace_memory` | 🧠 | memory |
| `web_search` | 🔍 | searching the web |
| `web_fetch` | 🌐 | fetching page |
| `search_images` | 🖼 | searching images |
| `youtube_transcript` | 🎬 | reading transcript |
| `get_weather` | 🌤 | checking weather |
| `create_trigger`, `list_triggers`, `cancel_trigger` | ⏰ | reminder |
| `set_timezone` | 🕐 | setting timezone |
| `add_note`, `edit_note`, `get_notes`, `get_note`, `show_note`, `delete_note`, `add_note_label`, `delete_note_label` | 📝 | note |
| `generate_note_link` | 🔗 | link |
| `list_personas`, `set_persona` | 🎭 | persona |
| Unknown/future tools | 🔧 | tool |

Full mapping: `TOOL_EMOJI_MAP` in `src/services/progress_tracker.py`.

## How It Works

Uses pydantic-ai's `agent.iter()` to iterate the agent execution graph instead of `agent.run()`. On each `CallToolsNode`, the tracker reads `ToolCallPart.tool_name` from `model_response.parts` **before** the tools execute, and updates the status message.

### Event Flow

```
process_message()
  → ToolProgressTracker(bot, chat_id)
  → tracker.start()                      # sends 💭
  → agent.iter(prompt, deps, history)
    → async for node in agent_run:
      → if CallToolsNode:
        → for ToolCallPart in node.model_response.parts:
          → tracker.track_tool(tool_name)  # edits message: 🌤🔍 label...
  → result = agent_run.result
  → [finally] tracker.finish()            # deletes status message
```

### Key Properties

- **Non-blocking**: All Telegram API errors are caught and logged — the tracker never breaks the main flow
- **Rate-limited**: Minimum 1 second between message edits to respect Telegram API limits
- **Optional**: Tracker is only created when `bot` and `chat_id` are available (skipped for trigger context)
- **Centralized**: Zero changes to tool functions — interception happens at the graph level
- **Cleanup guaranteed**: `finish()` runs in a `finally` block, status message is always deleted

## Edge Cases

| Case | Behavior |
|------|----------|
| No bot/chat_id (trigger context) | `tracker = None`, no progress shown |
| Agent responds without tools | 💭 appears briefly, then deleted |
| Agent error / exception | `finally` block deletes message |
| Telegram API down | All tracker operations in try/except, silent fallback |
| Same tool called N times | Each call appends emoji: 🔍🔍🔍 |
| "Message not modified" error | Caught and ignored |

## Key Files

| File | Role |
|------|------|
| `src/services/progress_tracker.py` | `ToolProgressTracker` class + `TOOL_EMOJI_MAP` |
| `src/services/agent_service.py` | `agent.iter()` loop with tracker integration |

## Adding a New Tool Emoji

1. Add entry to `TOOL_EMOJI_MAP` in `src/services/progress_tracker.py`
2. Update the emoji mapping table above
