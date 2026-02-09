# Feature Implementation Plan: Message Buffering (Debounce)

## Problem Statement

When a user forwards a message to the bot from another channel/user and adds a caption, Telegram sends **two separate messages** in quick succession:
1. The caption — a regular text message from the user
2. The forwarded message — a message with `forward_from`/`forward_date` metadata

The bot currently processes each message independently. This causes:
- **Split context**: Claude sees the caption without the forwarded content, and vice versa
- **Double responses**: The user receives two separate bot replies instead of one cohesive answer
- **Wasted API calls**: Two Claude API calls where one would suffice
- **Counter inflation**: `messages_since_last_insight` incremented twice for what is logically one user turn

Additionally, users may sometimes send multiple rapid messages (e.g. typing in fragments) that logically form a single thought.

## Current Architecture Analysis

### Message Flow (as-is)
```
Telegram Update → handle_message() → conversation_service.process_message() → Claude API → reply_text()
```

Each `Update` is processed independently. There is:
- **No message buffering** or aggregation
- **No per-user locks** (`asyncio.Lock`) — concurrent messages from the same user can cause race conditions
- **No debounce** mechanism
- A **single shared SQLAlchemy session** (`src/main.py:95`) across all handlers
- `concurrent_updates` not explicitly set (python-telegram-bot v21 default: sequential processing)

### Key Files Affected
| File | Role |
|------|------|
| `src/bot/handlers.py` | Message reception, typing indicator, response sending |
| `src/services/conversation_service.py` | Orchestration: memory → context → Claude API → store |
| `src/main.py` | Service wiring, handler registration |
| `src/utils/config.py` | Configuration management |
| `src/bot/middleware.py` | Error handling, rate limiting (inactive) |
| `src/database/repository.py` | `update_user_activity()` — non-atomic read-modify-write |

### Race Condition Analysis (secondary issue)

Even without the forwarded-message scenario, if two messages arrive before the first finishes processing, the following issues occur:

1. **Lost counter updates**: `update_user_activity()` does read → modify → write (lines 197–203 of `repository.py`). Concurrent calls can overwrite each other's increment.
2. **Duplicate insight generation**: Two coroutines may both see `messages_since_last_insight >= threshold` and both trigger generation.
3. **Shared SQLAlchemy session**: Not designed for concurrent async access; can cause stale reads and integrity issues.

## Proposed Solution

### Core Concept: Per-User Message Buffer with Debounce Timer

```
Message arrives
    │
    ▼
┌─────────────────────────┐
│  MessageBuffer (per-user)│
│                         │
│  buffer[user_id] = {    │
│    messages: [...],     │
│    timer: Task | None   │
│  }                      │
└────────────┬────────────┘
             │
     Timer expires (no new messages
     within BUFFER_DELAY_MS)
             │
             ▼
┌─────────────────────────┐
│  Merge buffered messages │
│  into single text block  │
│  and process as one      │
└─────────────────────────┘
```

**Behavior**:
1. When a message arrives from `user_id`, it is added to the user's buffer
2. A debounce timer of `MESSAGE_BUFFER_DELAY_MS` (default: 500ms) is started (or restarted)
3. If another message from the same `user_id` arrives before the timer fires, the message is appended to the buffer and the timer resets
4. When the timer fires (no new messages within the delay), all buffered messages are merged and processed as a single logical message
5. The typing indicator is shown from the first message arrival

### Merge Strategy

Buffered messages are concatenated with a newline separator. For forwarded messages, metadata is preserved:

```
[User's caption text]

[Forwarded from @username / channel_name:]
[Forwarded message content]
```

This gives Claude full context in a single turn.

## Implementation Plan

### Step 1: Create `MessageBuffer` class

**New file**: `src/bot/message_buffer.py`

```python
import asyncio
from typing import Dict, Optional, Callable, Any, List
from dataclasses import dataclass, field
from ..utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class BufferedMessage:
    """A single message waiting in the buffer."""
    text: str
    is_forwarded: bool = False
    forward_from: Optional[str] = None  # username or channel name
    forward_date: Optional[str] = None


@dataclass
class UserBuffer:
    """Buffer state for a single user."""
    messages: List[BufferedMessage] = field(default_factory=list)
    timer: Optional[asyncio.Task] = None
    update: Any = None       # first Update (for reply_text)
    context: Any = None      # first ContextTypes (for send_chat_action)
    typing_started: bool = False


class MessageBuffer:
    """
    Per-user message buffer with debounce timer.

    Collects rapid-fire messages from the same user and processes
    them as a single merged message after a configurable delay.
    """

    def __init__(
        self,
        delay_ms: int = 500,
        process_callback: Optional[Callable] = None,
    ):
        self.delay_ms = delay_ms
        self.process_callback = process_callback
        self._buffers: Dict[int, UserBuffer] = {}
        self._locks: Dict[int, asyncio.Lock] = {}

    def _get_lock(self, user_id: int) -> asyncio.Lock:
        if user_id not in self._locks:
            self._locks[user_id] = asyncio.Lock()
        return self._locks[user_id]

    async def add_message(
        self,
        user_id: int,
        message: BufferedMessage,
        update: Any,
        context: Any,
    ) -> None:
        """Add a message to the user's buffer and (re)start the timer."""
        async with self._get_lock(user_id):
            buf = self._buffers.get(user_id)
            if buf is None:
                buf = UserBuffer(update=update, context=context)
                self._buffers[user_id] = buf

            buf.messages.append(message)

            # Show typing indicator on first message
            if not buf.typing_started:
                try:
                    await context.bot.send_chat_action(
                        chat_id=update.effective_chat.id, action="typing"
                    )
                    buf.typing_started = True
                except Exception:
                    pass

            # Cancel existing timer and start a new one
            if buf.timer and not buf.timer.done():
                buf.timer.cancel()

            buf.timer = asyncio.create_task(
                self._flush_after_delay(user_id)
            )

    async def _flush_after_delay(self, user_id: int) -> None:
        """Wait for the debounce delay, then flush the buffer."""
        await asyncio.sleep(self.delay_ms / 1000.0)
        await self._flush(user_id)

    async def _flush(self, user_id: int) -> None:
        """Merge and process all buffered messages for a user."""
        async with self._get_lock(user_id):
            buf = self._buffers.pop(user_id, None)
            if not buf or not buf.messages:
                return

        # Merge messages
        merged_text = self._merge_messages(buf.messages)

        # Call the processing callback
        if self.process_callback:
            await self.process_callback(
                merged_text=merged_text,
                update=buf.update,
                context=buf.context,
                message_count=len(buf.messages),
            )

    @staticmethod
    def _merge_messages(messages: List[BufferedMessage]) -> str:
        """Merge buffered messages into a single text."""
        parts = []
        for msg in messages:
            if msg.is_forwarded and msg.forward_from:
                parts.append(f"[Forwarded from {msg.forward_from}:]\n{msg.text}")
            else:
                parts.append(msg.text)
        return "\n\n".join(parts)
```

### Step 2: Add configuration parameter

**File**: `src/utils/config.py`

Add a new field to the `Config` dataclass:

```python
# Message buffering
message_buffer_delay_ms: int = 500
```

Load from env:
```python
message_buffer_delay_ms=int(os.getenv("MESSAGE_BUFFER_DELAY_MS", "500")),
```

### Step 3: Refactor `MessageHandler` to use the buffer

**File**: `src/bot/handlers.py`

The current `handle_message()` directly calls `conversation_service.process_message()`. Refactor so that:

1. `handle_message()` extracts message metadata (text, forwarded info) and adds it to the `MessageBuffer`
2. A new `_process_buffered()` method is the callback that does the actual processing (Claude API call, response sending)
3. The typing indicator is sent immediately on first message in buffer (handled by `MessageBuffer`)

Key changes:
- `__init__` receives a `MessageBuffer` instance
- `handle_message()` becomes a thin dispatcher: validate user → add to buffer
- `_process_buffered()` contains the current processing logic (Claude call, response, insight notification)
- Handle forwarded messages: extract `update.message.forward_from`, `update.message.forward_from_chat`, `update.message.forward_date`

### Step 4: Update handler registration to handle forwarded messages

**File**: `src/main.py`

Currently the handler filter is:
```python
filters.TEXT & ~filters.COMMAND
```

This already matches forwarded text messages. However, we should also consider forwarded messages that contain captions (photos, documents). For now, focus on text-only forwarded messages. A future enhancement can extend to media messages.

Wire the `MessageBuffer`:
```python
message_buffer = MessageBuffer(
    delay_ms=self.config.message_buffer_delay_ms,
)

message_handler = create_message_handler(
    conversation_service=conversation_service,
    user_repository=user_repository,
    config=self.config,
    message_buffer=message_buffer,
)
```

### Step 5: Add per-user processing lock (prevents race conditions)

Even with the buffer, we need to ensure that only one processing pipeline runs per user at a time. This prevents the race conditions identified in the analysis.

**Where**: Inside `MessageBuffer._flush()` or in `MessageHandler._process_buffered()`

Approach: maintain a `Dict[int, asyncio.Lock]` of per-user processing locks. Before calling `conversation_service.process_message()`, acquire the lock. This ensures:
- No concurrent Claude API calls for the same user
- No concurrent DB writes for the same user
- Proper counter increments

If a new buffer flush happens while the previous one is still being processed, it waits for the lock. This is the correct behavior — the user's messages are queued.

```python
class MessageHandler:
    def __init__(self, ...):
        ...
        self._processing_locks: Dict[int, asyncio.Lock] = {}

    def _get_processing_lock(self, user_id: int) -> asyncio.Lock:
        if user_id not in self._processing_locks:
            self._processing_locks[user_id] = asyncio.Lock()
        return self._processing_locks[user_id]

    async def _process_buffered(self, merged_text, update, context, message_count):
        user_id = update.effective_user.id
        async with self._get_processing_lock(user_id):
            # ... existing processing logic ...
```

### Step 6: Handle edge cases

1. **Single message (no forwarding)**: Buffer collects one message, timer fires after 500ms, processes normally. The added latency is 500ms which is acceptable since the Claude API call takes seconds anyway.

2. **Caption + forwarded message**: Both arrive within 500ms, merged into one text, processed as single turn.

3. **Rapid multi-message typing**: User sends "Hey" then "can you help me" within 500ms → merged into "Hey\n\ncan you help me".

4. **Messages during processing**: If a user sends a new message while their previous buffer is being processed (Claude API call in progress), the new message enters a fresh buffer. When the processing lock is released, the new buffer flushes and processes.

5. **Bot restart / shutdown**: On shutdown, pending buffers are lost. This is acceptable — the messages are not yet confirmed to the user. The `drop_pending_updates=True` already drops pending updates on restart.

6. **Timer cleanup**: When the bot shuts down, cancel all pending timer tasks to avoid "Task was destroyed" warnings.

## File Change Summary

| File | Change Type | Description |
|------|-------------|-------------|
| `src/bot/message_buffer.py` | **NEW** | `MessageBuffer`, `BufferedMessage`, `UserBuffer` classes |
| `src/bot/handlers.py` | **MODIFY** | Refactor to use buffer; add `_process_buffered()`; add per-user lock |
| `src/utils/config.py` | **MODIFY** | Add `message_buffer_delay_ms` config field |
| `src/main.py` | **MODIFY** | Wire `MessageBuffer` into handler chain |

## Configuration

| Env Variable | Default | Description |
|-------------|---------|-------------|
| `MESSAGE_BUFFER_DELAY_MS` | `500` | Debounce delay in milliseconds. Messages arriving within this window from the same user are merged. |

## Testing Plan

1. **Unit tests for `MessageBuffer`**:
   - Single message → flushes after delay
   - Two messages within delay → merged and flushed once
   - Messages from different users → independent buffers
   - Timer reset on new message
   - Merge formatting (regular + forwarded messages)

2. **Integration tests**:
   - Simulate forwarded message with caption → verify single Claude API call
   - Simulate rapid messages → verify merge behavior
   - Verify per-user lock prevents concurrent processing
   - Verify typing indicator sent on first message

3. **Manual testing**:
   - Forward a message with caption to the bot → expect single cohesive response
   - Send multiple rapid messages → expect single merged response
   - Send messages while bot is processing previous → expect queued processing

## Risks and Mitigations

| Risk | Mitigation |
|------|-----------|
| 500ms latency added to every message | Acceptable: Claude API call takes 2-10s; 500ms is negligible in comparison |
| Memory leak from abandoned buffers | Timer always fires; buffer is always flushed or cleaned on shutdown |
| Lock contention for active users | Per-user locks; different users are independent; single user serialization is desired |
| Forwarded non-text messages (photos) | Out of scope for this phase; can be extended later with media handling |

## Future Enhancements (Out of Scope)

- Support for media messages (photos, documents with captions)
- Configurable merge strategy (e.g. timestamp-based grouping)
- Make buffer delay configurable per-user via bot command
- Queue display: show user "Received N messages, processing..." feedback
