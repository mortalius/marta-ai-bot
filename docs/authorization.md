# Authorization

**Files:** `src/database/repository.py` (UserRepository.is_user_allowed), `src/bot/handlers.py`, `src/bot/commands.py`

## Overview

DB-based user authorization. New users are always registered in the database (visible in admin panel) but NOT approved by default. Access is checked on every message and command.

## Authorization Flow

`UserRepository.is_user_allowed(user_id, allowed_user_ids)`:

```
1. User in ALLOWED_USER_IDS env list?
   → YES: auto-approve in DB (set is_approved=True) + allow

2. User is_blocked?
   → YES: deny

3. User is_approved?
   → YES: allow

4. Otherwise → deny ("pending approval")
```

**Priority**: env whitelist > blocked > approved > deny

## Where Auth is Checked

### Message Handler (`handlers.py`)
- `handle_message()` — checks before buffering text or processing photo
- `handle_voice()` — checks before transcription
- Denied users get: "Доступ закрыт. Это приватный бот. Запрос на доступ отправлен администратору."

### Command Handler (`commands.py`)
- Each command checks `_is_user_authorized()` individually
- `/start` — registers user first (so admin sees them), then checks auth
- `/help`, `/memory`, `/stats`, `/reset` — deny with "Доступ закрыт."

## User Registration

Users are registered in DB on every interaction via `get_or_create_user()`:
- Called in `handle_message()`, `handle_voice()`, `start_command()`
- Updates `username`, `first_name`, `last_name` if changed
- New users: `is_approved=False`, `is_blocked=False`, `is_active=True`

This ensures unapproved users appear in the admin panel for manual approval.

## Admin Actions

Via admin dashboard (`/users/<id>/approve`, `/users/<id>/block`, etc.):
- **Approve**: sets `is_approved=True`
- **Block**: sets `is_blocked=True`, `is_active=False`
- **Unblock**: sets `is_blocked=False`, `is_active=True`
- **Delete**: removes user and cascades to conversations

## ALLOWED_USER_IDS

Env var `ALLOWED_USER_IDS` — comma-separated Telegram user IDs.

Users in this list:
- Are auto-approved in DB on first interaction
- Always pass auth check (even if blocked flag is set — whitelist takes priority)

## Gotchas

- **New users NOT approved by default**: Must be explicitly approved via admin or env whitelist
- **Whitelist overrides block**: A user in `ALLOWED_USER_IDS` can't be blocked via admin
- **Registration happens before auth check**: Even denied users are registered in DB
