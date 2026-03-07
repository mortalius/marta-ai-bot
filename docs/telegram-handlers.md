# Telegram Handlers

**Files:** `src/bot/handlers.py`, `src/bot/commands.py`

## Message Handler

`MessageHandler` class — handles text, photo, and voice messages.

### Factory
```python
create_message_handler(agent_service, user_repository, config, message_buffer) → MessageHandler
```

### State
- `_processing_locks: Dict[int, asyncio.Lock]` — per-user lock to prevent concurrent processing

### handle_message(update, context)

Entry point for text and photo messages.

1. Validate update has text/caption/photo
2. Register user via `get_or_create_user()`
3. Auth check via `is_user_allowed()`
4. **Photo**: download highest-res → `_process_direct()` (bypasses buffer)
5. **Text**: extract forward metadata → create `BufferedMessage` → add to buffer
6. **If buffer disabled** (`delay_ms == 0`): process immediately

### handle_voice(update, context)

Entry point for voice/audio messages. Bypasses buffer.

1. Register user + auth check
2. Download audio bytes from Telegram
3. Show typing indicator
4. `_transcribe_audio()` → OpenRouter (main model, audio content part)
5. Process as `"[Голосовое сообщение]: {text}"`

### _transcribe_audio(audio_bytes) → str

Sends audio as base64-encoded content part to OpenRouter Chat Completions API using the main model (`OPENROUTER_MODEL`). The text prompt is configurable via `VOICE_TRANSCRIPTION_PROMPT` (default includes Russian as primary language with English mixing).

```python
POST https://openrouter.ai/api/v1/chat/completions
Headers: Authorization: Bearer {openrouter_api_key}
Body: {"model": openrouter_model, "messages": [{"role": "user", "content": [input_audio + config.voice_transcription_prompt]}]}
Timeout: 60s
```

Returns `response.json()["choices"][0]["message"]["content"]`.

### _process_direct(text, image_data, image_media_type, update, context)

For photos — processes immediately with per-user lock:
1. Show typing
2. `agent_service.process_message(text, image_data, image_media_type)`
3. `_send_response_with_images()`

### _process_buffered(merged_text, update, context, message_count)

Callback from `MessageBuffer` after debounce timer expires:
1. Per-user lock
2. Refresh typing indicator
3. `agent_service.process_message(merged_text)`
4. `_send_response_with_images()`

### _send_response_with_images(response_text, update, context)

1. `extract_image_markers()` — pull `![caption](url)` markers
2. Format cleaned text → `markdown_to_telegram_html()` → `split_html_message()`
3. Send each text chunk as HTML. On `BadRequest` → fallback to plain text
4. Send each image via `_send_image()`

### _send_image(chat_id, context, image)

3-tier fallback:
1. **Tier 1**: `send_photo(photo=url)` — let Telegram fetch the URL
2. **Tier 2**: Download bytes via httpx → `send_photo(photo=bytes)`
3. **Tier 3**: Send as clickable `<a href>` link (guaranteed)

## Command Handler

`CommandHandler` class — handles bot commands.

### Factory
```python
create_command_handler(user_repository, memory_repo, conversation_repo, config, session_manager, trigger_repo, note_repo) → CommandHandler
```

### Commands

| Command | Method | Description |
|---|---|---|
| `/start` | `start_command()` | Welcome message, registers user |
| `/help` | `help_command()` | Shows capabilities, commands, and persona switching |
| `/memory` | `memory_command()` | Shows stored facts |
| `/insights` | `memory_command()` | Alias for `/memory` |
| `/stats` | `stats_command()` | Message count, facts count, member since |
| `/reset` | `reset_command()` | Closes session + clears `agent_session_id` |
| `/calendar` | `calendar_command()` | Lists upcoming events and active reminders/tasks (HTML formatted). `/triggers` is kept as an alias. |
| `/notes` | `notes_command()` | Lists user's personal notes with labels (HTML formatted) |

All commands check authorization first. `/start` registers user before checking.

### `/calendar` Command

Displays user's upcoming events and active reminders/tasks in HTML format:
- Events: title (bold), start time, optional location
- Reminders/Tasks: ID, name (bold), type ("отправка" or "агент"), recurrence, next fire time in UTC

If nothing scheduled: shows hint to ask Marta to set up events or reminders.

`/triggers` is registered as an alias for backward compatibility.

### Adding a New Command

1. Add handler method in `CommandHandler` class in `src/bot/commands.py`
2. Register in `src/main.py`: `application.add_handler(CommandHandler('name', handler))`
3. Update `/help` text in `help_command()`

## Gotchas

- **Photos and voice bypass buffer**: Only text messages go through debounce
- **Per-user processing lock**: Prevents race conditions when multiple messages arrive simultaneously
- **Forward metadata**: PTB v21 uses `forward_origin` (not `forward_from`)
- **Caption limit**: Image captions truncated to 1024 chars (Telegram limit)
- **Audio transcription**: Uses the main OpenRouter model with audio content part; requires a model that supports audio input (e.g. Gemini). Timeout: 60s.
