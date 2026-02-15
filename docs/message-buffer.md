# Message Buffer

**File:** `src/bot/message_buffer.py`

## Overview

Per-user debounce buffer that merges rapid-fire messages into a single processing call. Handles common cases:
- Forwarded message + caption arriving as two separate updates
- Users typing in quick fragments
- Multiple forwarded messages sent in sequence

## Architecture

```
BufferedMessage — single message with text + forward metadata
UserBuffer — per-user state: messages list, timer, update, context
MessageBuffer — main class managing all user buffers
```

## MessageBuffer

```python
MessageBuffer(delay_ms=500, process_callback=None)
```

- `delay_ms` — debounce delay in milliseconds (0 disables buffering)
- `process_callback` — async callable: `(merged_text, update, context, message_count) → None`

### Flow

1. `add_message(user_id, message, update, context)`:
   - Add message to user's buffer
   - Show typing indicator on first message
   - Cancel existing timer, start new one

2. Timer expires → `_flush_after_delay(user_id)`:
   - `asyncio.sleep(delay_ms / 1000)`
   - `_flush(user_id)` — merge messages + invoke callback

3. `_flush(user_id)`:
   - Pop buffer under lock
   - `_merge_messages()` — combine all buffered messages
   - Call `process_callback(merged_text, update, context, count)`

## Message Merging

`_merge_messages(messages)` → str

- Regular messages: concatenated with `\n\n`
- Forwarded messages: prefixed with `[Forwarded from @username:]`

Example output:
```
Hey, check this out

[Forwarded from @news_channel:]
Breaking news article text

My thoughts on this
```

## BufferedMessage

```python
@dataclass
class BufferedMessage:
    text: str
    is_forwarded: bool = False
    forward_from: Optional[str] = None      # @username or channel title
    forward_date: Optional[str] = None      # ISO format
```

## Configuration

- `MESSAGE_BUFFER_DELAY_MS=500` — default 500ms debounce
- `MESSAGE_BUFFER_DELAY_MS=0` — disables buffering entirely (immediate processing)

When disabled, messages are still formatted via `_merge_messages()` but processed immediately without timer.

## Shutdown

`cancel_all()` — cancels all pending timers. Called during bot shutdown in `TelegramAIBot.shutdown()`.

## Gotchas

- **Only text messages buffered**: Photos and voice bypass the buffer entirely
- **First update kept for reply**: The `update` from the first buffered message is used for `reply_text()`
- **Typing indicator**: Sent immediately on first buffered message (before timer)
- **Per-user locks**: Prevent race conditions between add/flush operations
