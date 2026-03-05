# Admin Dashboard

**Files:** `src/admin/app.py`, `src/admin/auth.py`, `src/admin/routes.py`, `src/admin/templates/`

## Overview

Flask web app running in a daemon thread. Provides user management: view, approve, block, unblock, delete users. Session-based authentication with rate limiting.

## Setup

Enabled via `ADMIN_ENABLED=true`. Started in `main.py` → `TelegramAIBot.initialize()` as a daemon thread:

```python
admin_thread = threading.Thread(
    target=admin_app.run,
    kwargs={"host": "0.0.0.0", "port": config.admin_port, "debug": False},
    daemon=True,
)
```

## Configuration

| Env Var | Default | Notes |
|---|---|---|
| `ADMIN_ENABLED` | `false` | Must be `true` to start dashboard |
| `ADMIN_PORT` | `8080` | HTTP port |
| `ADMIN_USERNAME` | `admin` | Login username |
| `ADMIN_PASSWORD` | None | Auto-generated + printed to console if not set |

## App Factory (`app.py`)

```python
create_app(config, sync_session_factory, history_manager, bot, event_loop) → Flask
```
- Sets random `secret_key` for session cookies
- Stores `DB_SESSION_FACTORY`, `ADMIN_USERNAME`, `ADMIN_PASSWORD` in `app.config`
- Stores memory config vars: `REFLECTION_INTERVAL`, `REFLECTION_MAX_MESSAGES`, `MEMORY_MAX_FACTS`, `EPISODIC_MAX_IN_PROMPT`, `HISTORY_MAX_MESSAGES`, `CONSOLIDATION_ENABLED`, `CONSOLIDATION_INTERVAL_HOURS`, `CONSOLIDATION_EPISODE_AGE_DAYS`
- Registers `admin_bp` blueprint

## Authentication (`auth.py`)

### Session-based
- `@login_required` decorator — checks `session["admin_logged_in"]`
- Redirects to `/login` with `next` param

### Credentials
- `check_credentials(username, password)` — compares against `app.config` values
- Plain text comparison (not hashed)

### Rate Limiting
- Max 5 login attempts per IP per 5 minutes
- Returns HTTP 429 on lockout
- Successful login clears attempt counter

## Routes (`routes.py`)

### Database Access
Each route creates its own DB session via `_get_db_session()`:
```python
engine = create_engine(current_app.config["DATABASE_URL"])
Session = sessionmaker(bind=engine)
return Session()
```
**Important**: Separate from bot's main session. Always closed in `finally` block.

### Pages

| Route | Method | Description |
|---|---|---|
| `/` | GET | Redirect to users list |
| `/login` | GET/POST | Login form |
| `/logout` | GET | Clear session, redirect to login |
| `/users` | GET | User list with filters |
| `/users/<id>` | GET | User detail + stats + memory |

### Filters (`/users?status=...&q=...`)
- `status`: `all`, `approved`, `pending`, `blocked`
- `q`: search by username, first_name, last_name, or user_id (if numeric)
- Shows count badges for each status

### Actions

| Route | Method | Description |
|---|---|---|
| `/users/<id>/approve` | POST | Set `is_approved=True` |
| `/users/<id>/block` | POST | Set `is_blocked=True`, `is_active=False` |
| `/users/<id>/unblock` | POST | Set `is_blocked=False`, `is_active=True` |
| `/users/<id>/memory/delete-fact` | POST | Delete a single memory fact by index |
| `/users/<id>/reset-history` | POST | Delete all conversation history and agent message history |
| `/users/<id>/delete` | POST | Delete user + cascade conversations |

All actions redirect back to referrer or users list.

## Templates

Bootstrap 5 templates in `src/admin/templates/`:

| Template | Description |
|---|---|
| `base.html` | Layout with navbar, flash messages |
| `login.html` | Login form |
| `users.html` | User list table with status badges, persona badge, filters, search |
| `user_detail.html` | User info, stats, Memory Architecture (4 layers + 2 processes with config vars, collapsible narrative/episodes), memory facts with per-fact delete, triggers table |

## WebApp Blueprint

The Flask app also serves the Telegram Mini App (WebApp) blueprint under the `/webapp/` URL prefix. The WebApp blueprint is registered in `create_app()` alongside the admin blueprint. See [docs/designdocs/design_telegram_mini_app.md](designdocs/design_telegram_mini_app.md) for details.

## Gotchas

- **Daemon thread**: Dashboard stops when main bot process exits
- **No HTTPS**: Runs plain HTTP — use reverse proxy (nginx) in production
- **Separate DB sessions**: Admin doesn't share session with bot — changes visible after commit
- **Password in console**: Auto-generated password printed to stdout at startup if not set
- **No CSRF protection**: Flask sessions provide some protection, but no explicit CSRF tokens
- **Flash messages**: Use Bootstrap alert classes (`success`, `danger`, `warning`, `info`)
