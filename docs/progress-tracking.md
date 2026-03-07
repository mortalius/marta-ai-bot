# Tool Progress Tracking

## Overview

When the agent processes a message, the bot shows a native Telegram "typing..." indicator in the chat header while the LLM is thinking. If tools are called, a `ToolProgressTracker` sends an emoji status message showing what the agent is doing. The status message is deleted before the final response.

## User Experience

**Simple message (no tools):**
```
User: "Привет!"
      [Marta typing...]          ← native typing indicator in chat header
Bot:  "Привет! Как дела?"        ← final response arrives
```

**Single tool:**
```
User: "Какая погода в Москве?"
      [Marta typing...]                ← typing indicator while LLM decides
Bot:  🌤 гляжу в окно...              ← agent called get_weather
Bot:  [status deleted]
Bot:  "В Москве сейчас +15°C..."       ← response
```

**Multiple tools:**
```
User: "Найди новости про AI и сохрани заметку"
      [Marta typing...]                         ← typing indicator
Bot:  🔍 шуршу по интернету...                  ← agent called web_search
Bot:  🔍📝 черкаю в блокнот...                   ← agent called create_note
Bot:  [status deleted]
Bot:  "Вот что я нашёл... Заметка сохранена"     ← response
```

**Same tool called multiple times:**
```
User: "Погода в Москве и Питере"
Bot:  🌤 гляжу в окно...
Bot:  🌤🌤 гляжу в окно...    ← each call adds another emoji
```

The typing indicator runs continuously until streaming starts or the response is sent. The tool status message is always deleted before the final response, so the user sees a clean chat.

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
| `create_note`, `edit_note`, `list_notes`, `get_note`, `delete_note`, `add_note_label`, `delete_note_label` | 📝 | note |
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
  → tracker.start()                      # starts typing loop (send_chat_action every 4s)
  → agent.iter(prompt, deps, history)
    → async for node in agent_run:
      → if CallToolsNode:
        → for ToolCallPart in node.model_response.parts:
          → tracker.track_tool(tool_name)  # sends/edits message: 🌤🔍 label...
  → result = agent_run.result
  → [finally] tracker.finish()            # stops typing, deletes status message
```

### Key Properties

- **Non-blocking**: All Telegram API errors are caught and logged — the tracker never breaks the main flow
- **Rate-limited**: Minimum 1 second between message edits to respect Telegram API limits
- **Typing loop**: Background `asyncio.Task` sends `send_chat_action("typing")` every 4 seconds until cancelled
- **Lazy status message**: Tool emoji message is only created on the first tool call (no message if agent responds without tools)
- **Optional**: Tracker is only created when `bot` and `chat_id` are available (skipped for trigger context)
- **Centralized**: Zero changes to tool functions — interception happens at the graph level
- **Cleanup guaranteed**: `finish()` runs in a `finally` block, typing loop is cancelled and status message is always deleted

## Edge Cases

| Case | Behavior |
|------|----------|
| No bot/chat_id (trigger context) | `tracker = None`, no progress shown |
| Agent responds without tools | Only typing indicator shown, no status message |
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
