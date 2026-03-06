# Telegram Mini App (WebApp)

**Files:** `src/webapp/__init__.py`, `src/webapp/routes.py`, `src/webapp/auth.py`, `src/webapp/templates/webapp.html`, `src/webapp/static/`

## Overview

Telegram Mini App — embedded WebView UI for managing the bot without text commands. Opens via the Menu Button next to the chat input field. Provides visual management of personas, calendar events, reminders, tasks, notes, memory, timezone, and changelog. No LLM tokens consumed.

## Architecture

```
Telegram WebApp SDK (client)
  → X-Init-Data header (HMAC-signed)
  → Flask Blueprint (/webapp/api/*)
  → Sync SQLAlchemy (psycopg2)
  → JSON responses
```

The webapp runs as a **standalone Flask server** on a separate port (`WEBAPP_PORT`), started in a daemon thread from `src/main.py`. It shares the same PostgreSQL database as the bot via a sync `sessionmaker`.

### App Factory

```python
create_webapp_app(
    config: Config,
    sync_session_factory=None,  # SQLAlchemy sync sessionmaker
    bot=None,                   # Telegram Bot instance (for menu button updates)
    event_loop=None,            # asyncio loop (for cross-thread async calls)
    agent_service=None,         # AgentService (for persona switch context preservation)
) -> Flask
```

Flask app config keys:
- `DB_SESSION_FACTORY` — sync sessionmaker for PostgreSQL
- `TELEGRAM_BOT_TOKEN` — for initData HMAC validation
- `WEBAPP_URL` — Mini App URL (for menu button updates)
- `TELEGRAM_BOT` — Bot instance (for `set_chat_menu_button` calls)
- `EVENT_LOOP` — asyncio loop from the bot thread
- `AGENT_SERVICE` — AgentService instance (for context preservation on persona switch)

## Authentication

**File:** `src/webapp/auth.py`

All API endpoints (except `/`, `/static/*`, `/img/persona/`, `/api/changelog`) require the `X-Init-Data` header containing Telegram's `initData` string.

### Validation Flow (`validate_init_data`)

1. Parse query string into key-value pairs
2. Extract `hash` parameter
3. Build data-check-string: sorted `key=value` pairs joined by `\n`
4. Compute `HMAC-SHA256("WebAppData", bot_token)` → `secret_key`
5. Compute `HMAC-SHA256(secret_key, data_check_string)` → compare with received hash
6. Check `auth_date` freshness (max 24h by default)
7. Parse `user` JSON field

### Request Lifecycle (`before_request`)

1. Skip auth for SPA index, static assets, persona images, changelog
2. Validate `X-Init-Data` header → 401 if invalid/missing
3. Extract `user_id` from validated data → store in `g.webapp_user_id`
4. Query DB for user → 403 if not approved or blocked
5. Store `User` object in `g.db_user` for endpoint reuse

### DB Session Management

- Lazy-created in `g.db` via `_get_db()` — one session per request
- Closed in `teardown_request`

## Security Headers

CSP policy applied via `after_request`:
- `script-src`: self, telegram.org, cdn.tailwindcss.com, unsafe-inline (required for `onclick` handlers)
- `style-src`: self, fonts.googleapis.com, unsafe-inline
- `font-src`: self, fonts.gstatic.com
- `img-src`: self, data:
- `connect-src`: self

## API Endpoints

All endpoints return JSON. Authenticated endpoints require `X-Init-Data` header.

### User

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/me` | Yes | User info: user_id, username, first_name, persona, timezone, total_messages |

### Personas

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/personas` | Yes | List all personas with `is_current` flag |
| POST | `/api/personas` | Yes | Switch persona. Body: `{"persona": "key"}`. Also updates menu button emoji and triggers context preservation (reconstruct history from conversation_log → run agent with new persona → send transformation message to chat) via fire-and-forget async calls. |

### Events

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/events` | Yes | List events (optionally filtered by date range via `from` / `to` query params) |
| POST | `/api/events` | Yes | Create an event. Body: `{"title", "start_at", "description?", "end_at?", "all_day?", "location?"}` |
| PUT | `/api/events/<id>` | Yes | Update an event. Body: any subset of event fields |
| DELETE | `/api/events/<id>` | Yes | Delete an event |

### Triggers

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/triggers` | Yes | List active triggers (sorted by next_fire_at). Response includes `event_id` for linked reminders. |
| DELETE | `/api/triggers/<id>` | Yes | Cancel a trigger (sets `is_active=false`) |

### Notes

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/notes` | Yes | List notes (id, title, preview, labels, updated_at) |
| GET | `/api/notes/<id>` | Yes | Full note content with labels |
| POST | `/api/notes` | Yes | Create a note. Body: `{"title", "content", "labels?"}`. Title: 1-100 chars, content: max 2000 chars, labels: list max 5. Returns 409 if title exists. |
| PUT | `/api/notes/<id>` | Yes | Update title/content/labels. Title: 1-100 chars, content: max 2000 chars, labels: list max 5 |
| DELETE | `/api/notes/<id>` | Yes | Delete a note |

### Labels

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/labels` | Yes | List all unique labels used by this user (sorted) |

### Memory

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/api/memory` | Yes | Memory facts as list of strings, count, updated_at |
| DELETE | `/api/memory/<idx>` | Yes | Delete fact by index (0-based) |
| DELETE | `/api/memory` | Yes | Clear all memory |

### Settings

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| POST | `/api/settings/timezone` | Yes | Set timezone. Body: `{"timezone": "Europe/Moscow"}`. Validated via `zoneinfo`. |

### Static / Public

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/` | No | Serve the SPA (`webapp.html`) |
| GET | `/static/*` | No | Static JS/CSS assets (`src/webapp/static/`) |
| GET | `/img/persona/<key>.png` | No | Persona avatar image (from `src/ai/personas/`) |
| GET | `/api/changelog` | No | Build-time changelog from `src/webapp/changelog.json` |

## Menu Button Emoji

The Menu Button emoji changes per-user based on the active persona. When a persona is switched via the webapp's `POST /api/personas`, the endpoint calls `_update_menu_button_async()` which uses `asyncio.run_coroutine_threadsafe()` to invoke `update_menu_button_emoji()` on the bot's event loop. Additionally, `_trigger_context_preservation()` schedules context preservation: reconstructs full conversation history from conversation_log (truncated to 500 chars per message), runs the agent with the new persona and reconstructed history, and sends the transformation message. Both are fire-and-forget — failures are logged but don't block the response.

See [persona-and-prompts.md](persona-and-prompts.md) for the emoji mapping and all update trigger points.

## Frontend (SPA)

Modular SPA using ES Modules (no bundler). Flask serves static JS/CSS files, browser loads them via `<script type="module">`.

### File Structure

```
src/webapp/
├── static/
│   ├── css/
│   │   └── webapp.css          # Extracted styles
│   └── js/
│       ├── timezones.js        # TIMEZONE_DATA constant (no imports)
│       ├── core.js             # State, API wrapper, utilities, tg globals (no imports)
│       ├── home.js             # Home/dashboard tab (← core)
│       ├── calendar.js         # Calendar tab (← core)
│       ├── notes.js            # Notes + labels tab (← core)
│       ├── memory.js           # Memory tab (← core)
│       ├── profile.js          # Profile + persona + tz + changelog (← core, timezones)
│       └── main.js             # Entry point: imports, window bindings, init (← all)
├── templates/
│   └── webapp.html             # Slim HTML skeleton (~95 lines)
```

### Module Dependencies

```
timezones.js  (no imports)
core.js       (no imports)
home.js       ← core
calendar.js   ← core
notes.js      ← core
memory.js     ← core
profile.js    ← core, timezones
main.js       ← all modules
```

### Stack

- **Tailwind CSS** (CDN) — styling
- **marked.js** v15.0.12 (local UMD bundle in `static/js/marked.umd.js`) — markdown rendering in notes view. Bundled locally because CDN scripts may not load in Telegram WebView.
- **Inter / JetBrains Mono** (Google Fonts) — typography
- **Telegram WebApp SDK** — theme colors, initData, haptic feedback
- **ES Modules** — no bundler, native browser support (Chrome 61+, Safari 10.1+)

### Tabs

| Tab | Module | Content |
|-----|--------|---------|
| Home | `home.js` | Quick stats, recent events/reminders, recent notes |
| Calendar | `calendar.js` | Calendar view with events, reminders, and tasks |
| Notes | `notes.js` | Note list, detail view, edit, labels |
| Memory | `memory.js` | Fact list with delete, clear all |
| Profile | `profile.js` | User info, persona selector, timezone picker, changelog |

### Key Frontend Patterns

- **API calls**: `api(path, options)` wrapper in `core.js` that injects `X-Init-Data` header
- **Window bindings**: `main.js` assigns ~50 functions to `window.*` for `onclick` handlers in generated HTML
- **Shared state**: `core.js` exports `currentUser`, `currentTab`, `PERSONA_EMOJIS` with setter functions
- **Persona selection**: Two-tap — first tap expands description, second tap shows native confirmation dialog, then switches. Confirmation warns that conversation details may be lost. Rendered by `renderPersonaList()` in `profile.js`.
- **Timezone picker**: Hardcoded `TIMEZONE_DATA` array in `timezones.js`, grouped by region, with search filter
- **Error handling**: `showError()` toast, `tg.showAlert()` for confirmations

## Configuration

| Env Var | Default | Description |
|---------|---------|-------------|
| `WEBAPP_PORT` | None | Port for standalone webapp server. If not set, webapp is not started. |
| `WEBAPP_HOST` | `0.0.0.0` | Host to bind webapp server |
| `WEBAPP_URL` | None | Public HTTPS URL (e.g. `https://bot.example.com/webapp/`). Required for Menu Button registration. |

See [config.md](config.md) for full configuration reference.

## Gotchas

- **Sync Flask in async bot**: Webapp runs in a daemon thread with sync SQLAlchemy (psycopg2), not async. Cross-thread async calls (menu button) use `asyncio.run_coroutine_threadsafe()`.
- **One DB session per request**: Created lazily via `_get_db()`, stored in `g.db`, closed in `teardown_request`. All endpoints share the same session.
- **User object reused**: `before_request` stores the DB user in `g.db_user` — endpoints don't re-query.
- **CSP requires `unsafe-inline`**: Dynamically generated HTML with `onclick` handlers requires it. Cannot remove without refactoring to `addEventListener` + nonce-based CSP.
- **Changelog is build-time**: `src/webapp/changelog.json` is generated during Docker build, not at runtime.
- **initData freshness**: Default max age is 24 hours. After that, the user must reopen the Mini App.
- **Persona images**: Served from `src/ai/personas/{key}_512.png` — each persona needs a 512x512 PNG avatar.
