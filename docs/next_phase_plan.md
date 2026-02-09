# Next Phase Plan

## Overview

Three improvements to the Telegram AI Bot:
1. Admin Dashboard UI for user management
2. Remove user message content from logs (privacy)
3. Telegram text formatting support in bot responses

---

## Task 1: Admin Dashboard UI

### Goal
Web-based admin panel for managing bot users: view list, approve new users, block/delete users.

### Technology Choice: Flask + SQLAlchemy (shared DB) + Bootstrap 5

**Why Flask:**
- Lightweight — fits alongside the existing async bot without heavy overhead
- Native SQLAlchemy support — reuses existing models and DB directly
- Simple to deploy — runs as a separate process on a different port
- Fast to implement — no boilerplate like Django's ORM migration system
- The bot already uses SQLAlchemy ORM — Flask reads the same `data/bot_database.db`

**Why not Django/heavy frameworks:**
- Overkill for a single-model admin panel
- Would require duplicating or migrating the DB layer
- Adds unnecessary complexity

**UI: Bootstrap 5 (CDN) + Jinja2 templates**
- No build step, no npm, no frontend toolchain
- Responsive, modern look out of the box
- Jinja2 templates are native to Flask

### Database Changes

Add two columns to the `users` table:

```sql
-- Migration 003
ALTER TABLE users ADD COLUMN is_approved BOOLEAN DEFAULT FALSE NOT NULL;
ALTER TABLE users ADD COLUMN is_blocked BOOLEAN DEFAULT FALSE NOT NULL;
```

- `is_approved` — controls whether a user can interact with the bot (replaces/extends the env-based whitelist)
- `is_blocked` — explicitly blocked users (takes priority over approval)

Update `User` model in `src/database/models.py` to include these fields.

### Architecture

```
agents-team-test1/
├── src/
│   ├── admin/                    # NEW — Admin dashboard package
│   │   ├── __init__.py
│   │   ├── app.py                # Flask app factory
│   │   ├── routes.py             # Route handlers (views)
│   │   ├── auth.py               # Basic auth middleware (password protection)
│   │   └── templates/
│   │       ├── base.html         # Layout with Bootstrap 5
│   │       ├── login.html        # Login page
│   │       ├── users.html        # User list with actions
│   │       └── user_detail.html  # Single user detail view
│   ├── database/
│   │   └── models.py             # Updated — add is_approved, is_blocked
│   │   └── repository.py         # Updated — add admin query methods
│   ...
├── migrations/
│   └── 003_add_approval_blocked.sql  # NEW migration
```

### Implementation Steps

#### Step 1: Database Migration
- Create `migrations/003_add_approval_blocked.sql`
- Add `is_approved` (BOOLEAN, default FALSE) and `is_blocked` (BOOLEAN, default FALSE) to `users`
- Update `src/database/models.py` — add columns to `User` model
- Auto-approve existing users from `ALLOWED_USER_IDS` env

#### Step 2: Update Bot Authorization Logic
- Modify `src/bot/handlers.py` and `src/bot/commands.py`:
  - Replace simple `ALLOWED_USER_IDS` check with a combined check:
    1. If user is in `ALLOWED_USER_IDS` env → auto-approve in DB + allow
    2. If `is_blocked` → deny
    3. If `is_approved` → allow
    4. Otherwise → deny with "pending approval" message
  - Create new method in `UserRepository`: `is_user_allowed(user_id)` that encapsulates this logic
- Unapproved users still get registered in DB (so admin can see them and approve)

#### Step 3: Admin Repository Methods
- Add to `UserRepository` in `src/database/repository.py`:
  - `get_all_users()` — list all users with sorting/filtering
  - `approve_user(user_id)` — set `is_approved = True`
  - `block_user(user_id)` — set `is_blocked = True, is_active = False`
  - `unblock_user(user_id)` — set `is_blocked = False, is_active = True`
  - `delete_user(user_id)` — remove user and related data (conversations, insights)

#### Step 4: Flask Admin App
- `src/admin/app.py` — Flask app factory:
  - Connects to same SQLite DB via SQLAlchemy
  - Configures session, secret key, basic auth
- `src/admin/auth.py` — Simple password-based auth:
  - Uses `ADMIN_PASSWORD` env variable (or generates random on first run)
  - Session-based login (Flask-Login or simple session cookie)
- `src/admin/routes.py`:
  - `GET /` → redirect to `/users`
  - `GET /login` → login form
  - `POST /login` → authenticate
  - `GET /users` → user list (table with sorting)
  - `POST /users/<id>/approve` → approve user
  - `POST /users/<id>/block` → block user
  - `POST /users/<id>/unblock` → unblock user
  - `POST /users/<id>/delete` → delete user (with confirmation)
  - `GET /users/<id>` → user detail (stats, insights summary)

#### Step 5: Dashboard UI Templates
- **`base.html`**: Bootstrap 5 layout, navbar, flash messages
- **`login.html`**: Simple login form
- **`users.html`**: Table with columns:
  - Telegram ID, Username, Name, Registered, Last Active, Messages, Status (approved/pending/blocked), Actions (approve/block/delete buttons)
  - Color-coded status badges
  - Search/filter by status
- **`user_detail.html`**: Detailed user view:
  - User info card
  - Stats (messages, insights count, last active)
  - Quick actions (approve/block/delete)

#### Step 6: Startup & Configuration
- Add env variables to `.env.example`:
  ```
  ADMIN_ENABLED=true
  ADMIN_PORT=8080
  ADMIN_PASSWORD=your_secure_password
  ADMIN_USERNAME=admin
  ```
- Update `src/utils/config.py` — add admin config fields
- Update `src/main.py` — optionally start Flask in a separate thread alongside the bot:
  ```python
  if config.admin_enabled:
      from src.admin.app import create_app
      admin_app = create_app(config)
      # Run in background thread
      threading.Thread(target=admin_app.run, kwargs={"port": config.admin_port}, daemon=True).start()
  ```

#### Step 7: Dependencies
- Add to `requirements.txt`:
  ```
  Flask>=3.0.0
  ```
  (No other new deps needed — SQLAlchemy already present, Bootstrap loaded from CDN)

### Security Considerations
- Admin panel protected by username/password (env-configured)
- Runs on a separate port (not exposed to Telegram webhook)
- No CSRF needed for simple session-based forms (Flask-WTF optional)
- Rate limiting on login endpoint to prevent brute force

---

## Task 2: Remove User Message Logging

### Goal
Stop logging the content of user messages for privacy. Keep metadata logging (user ID, timestamps, token counts) but strip message text.

### Files to Modify

#### `src/bot/handlers.py`
**Current** (line ~52):
```python
logger.info(f"Received message from user {user_id}: {message_text[:50]}...")
```
**Change to:**
```python
logger.info(f"Received message from user {user_id} (@{username})")
```

**Current** (unauthorized access, line ~58):
```python
logger.warning(
    f"⛔ Unauthorized access attempt from user {user_id} "
    f"(@{username}) - message: {message_text[:50]}"
)
```
**Change to:**
```python
logger.warning(
    f"⛔ Unauthorized access attempt from user {user_id} (@{username})"
)
```

#### `src/services/conversation_service.py`
**Current** (line ~56):
```python
logger.info(f"Processing message from user {user_id}: {message[:50]}...")
```
**Change to:**
```python
logger.info(f"Processing message from user {user_id}")
```

### Not Affected
- Database storage of messages (`conversations` table) — this is needed for context and insight generation, NOT a logging concern
- Token/insight statistics logs — these are already metadata-only
- Error logs — these don't include message content

---

## Task 3: Telegram Text Formatting Support

### Goal
Convert Claude's Markdown responses (**bold**, *italic*, `code`, etc.) to Telegram-compatible formatting so they render properly in chat.

### Approach: HTML parse_mode + Markdown-to-HTML Conversion

**Why HTML over MarkdownV2:**
- Telegram's MarkdownV2 requires escaping 18 special characters (`_`, `*`, `[`, `]`, `(`, `)`, `~`, `` ` ``, `>`, `#`, `+`, `-`, `=`, `|`, `{`, `}`, `.`, `!`) — fragile and error-prone
- HTML is more predictable and handles edge cases better
- Easier to convert Claude's Markdown to HTML than to Telegram MarkdownV2

### Mapping: Claude Markdown → Telegram HTML

| Claude Markdown | Telegram HTML |
|----------------|---------------|
| `**bold**` | `<b>bold</b>` |
| `*italic*` | `<i>italic</i>` |
| `` `code` `` | `<code>code</code>` |
| ```` ```code block``` ```` | `<pre>code block</pre>` |
| `~~strikethrough~~` | `<s>strikethrough</s>` |
| `[text](url)` | `<a href="url">text</a>` |
| `> blockquote` | `<blockquote>text</blockquote>` |

### Implementation Steps

#### Step 1: Create Formatter Utility
New file `src/utils/formatter.py`:

```python
def markdown_to_telegram_html(text: str) -> str:
    """Convert Claude's Markdown to Telegram-compatible HTML."""
    # 1. Escape existing HTML entities (& < >)
    # 2. Convert code blocks (``` ... ```) → <pre>...</pre>
    # 3. Convert inline code (` ... `) → <code>...</code>
    # 4. Convert bold (**text**) → <b>text</b>
    # 5. Convert italic (*text*) → <i>text</i>
    # 6. Convert strikethrough (~~text~~) → <s>text</s>
    # 7. Convert links [text](url) → <a href="url">text</a>
    # 8. Convert blockquotes (> text) → <blockquote>text</blockquote>
    # 9. Strip unsupported markdown (headers #, ---, etc.)
    return converted_text
```

Order matters — code blocks first (to protect their content from other conversions), then inline elements.

#### Step 2: Update Response Sending
Modify `src/bot/handlers.py` — `handle_message()`:

```python
from src.utils.formatter import markdown_to_telegram_html

# Before sending:
formatted_response = markdown_to_telegram_html(response_text)
await update.message.reply_text(formatted_response, parse_mode="HTML")
```

#### Step 3: Update Command Responses
Modify `src/bot/commands.py` — update all command responses that use markdown-style formatting:
- `/start`, `/help`, `/insights`, `/stats` — these already use `**bold**` syntax
- Change their `reply_text()` calls to include `parse_mode="HTML"`
- Convert their hardcoded formatting to HTML tags, OR run them through the same converter

#### Step 4: Error Handling for Formatting
Telegram rejects messages with invalid HTML. Add a fallback:

```python
try:
    await update.message.reply_text(formatted_response, parse_mode="HTML")
except telegram.error.BadRequest:
    # Fallback: send as plain text if HTML parsing fails
    await update.message.reply_text(response_text)
```

#### Step 5: Long Message Splitting
Telegram has a 4096 character limit per message. If formatted HTML exceeds this, split at safe boundaries (not mid-tag):

```python
def split_html_message(text: str, max_length: int = 4096) -> list[str]:
    """Split long HTML messages at paragraph boundaries."""
    ...
```

### Testing
- Test with various Claude responses (code blocks, nested formatting, links)
- Test edge cases: unmatched asterisks, code blocks with markdown inside, mixed formatting
- Test fallback when HTML is malformed

---

## Execution Order

1. **Task 2** (Remove message logging) — smallest, independent, immediate privacy win
2. **Task 3** (Telegram formatting) — medium, independent, improves user experience
3. **Task 1** (Admin Dashboard) — largest, depends on understanding the full codebase

Tasks 2 and 3 can be done in parallel as they touch different parts of the code. Task 1 is the largest effort and should be done last.

## Estimated Scope

| Task | Files Modified | Files Created | Complexity |
|------|---------------|---------------|------------|
| Task 2 | 2 | 0 | Low |
| Task 3 | 3 | 1 | Medium |
| Task 1 | 5 | ~10 | High |

## Dependencies to Add

```
# requirements.txt additions
Flask>=3.0.0
```
