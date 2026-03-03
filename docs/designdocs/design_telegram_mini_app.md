# Design Doc: Telegram Mini App

> **Status**: Implemented
> **Date**: 2026-02-28
> **Related spec**: [docs/backlog/ideas/telegram-mini-app.md](backlog/ideas/telegram-mini-app.md)

---

## 1. Problem Statement

Сейчас все функции бота управляются через текстовые команды и сообщения в чат: `/triggers`, `/notes`, `/memory`, смена персоны через просьбу в чате, настройка таймзоны через разговор с ботом. Это работает, но имеет ряд недостатков:

- **Discoverability**: пользователи не знают обо всех возможностях. Персоны, триггеры, заметки — всё скрыто за текстовым интерфейсом. Нужно помнить команды или вызывать `/help`.
- **Эффективность**: для простых действий (отменить триггер, удалить заметку, сменить персону) требуется несколько шагов: команда → чтение списка → ещё одно сообщение/команда. Кнопочный UI делает это в 1-2 тапа.
- **Стоимость**: смена персоны через чат вызывает `agent.run()` → LLM-вызов. Через Mini App это прямой API-вызов к бэкенду, без расхода токенов.
- **Управление памятью**: сейчас пользователь не может удалить конкретный факт из памяти — только просить бота. Через UI можно точечно удалять записи.

Telegram Mini Apps — встроенный механизм WebApp внутри Telegram, открывается через Menu Button рядом с полем ввода. Не требует установки, аутентификация через `initData` с HMAC-верификацией.

---

## 2. Current Architecture Analysis

### Relevant Flow (as-is)

```
┌─────────────┐     ┌──────────────┐     ┌──────────────┐
│  Telegram    │────▶│  Bot Handlers │────▶│ AgentService │
│  (User)      │     │  (commands.py │     │ (agent_service│
│              │     │   handlers.py)│     │    .py)       │
└─────────────┘     └──────────────┘     └──────┬───────┘
                                                 │
                                    ┌────────────▼────────────┐
                                    │  pydantic-ai Agent       │
                                    │  (@agent.tool tools)     │
                                    │  set_persona, list_triggers│
                                    │  save_note, etc.         │
                                    └────────────┬────────────┘
                                                 │
                                    ┌────────────▼────────────┐
                                    │  Database (SQLAlchemy)   │
                                    │  Users, Triggers, Notes, │
                                    │  Memory, History         │
                                    └─────────────────────────┘

┌─────────────┐     ┌──────────────┐
│  Browser     │────▶│ Flask Admin   │  (runs on admin_port, separate thread)
│  (Admin)     │     │ (admin/       │
│              │     │  routes.py)   │
└─────────────┘     └──────────────┘
```

### Proposed Flow (to-be)

```
┌─────────────┐     ┌──────────────┐     ┌──────────────┐
│  Telegram    │────▶│  Bot Handlers │────▶│ AgentService │
│  (User msg)  │     │              │     │              │
└─────────────┘     └──────────────┘     └──────────────┘

┌─────────────┐     ┌──────────────┐     ┌──────────────┐
│  Telegram    │────▶│ Flask WebApp  │────▶│  Database    │
│  Mini App    │     │ Blueprint     │     │  (direct)    │
│  (WebApp JS) │     │ (webapp/      │     │              │
│              │     │  routes.py)   │     │              │
└─────────────┘     └──────┬───────┘     └──────────────┘
                           │
                    HMAC validation
                    of initData
```

### Key Files Involved

| File | Role | Relevance to This Change |
|------|------|--------------------------|
| `src/admin/app.py` | Flask app factory | Extend to register WebApp blueprint |
| `src/admin/routes.py` | Admin routes | Pattern to follow for new routes |
| `src/main.py` | Entry point, bot init | Register Menu Button on startup |
| `src/utils/config.py` | Config dataclass | Add `WEBAPP_URL` env var |
| `src/database/repository.py` | All repositories | Reuse for WebApp API endpoints |
| `src/database/models.py` | ORM models | Read-only, no schema changes |
| `src/ai/prompts.py` | `AVAILABLE_PERSONAS` dict | Import for persona list |
| `src/tools/mcp_tools.py` | Agent tools | Pattern reference (no modification) |
| `src/bot/commands.py` | `/start`, `/help` | Update `/help` text |

### Relevant Code Patterns

Existing Flask admin app factory — pattern to follow:

```python
# From src/admin/app.py:8-38
def create_app(config: Config, history_manager=None) -> Flask:
    app = Flask(__name__, template_folder="templates")
    app.secret_key = secrets.token_hex(32)
    app.config["DATABASE_URL"] = config.database_url
    # ... register blueprint
    from .routes import admin_bp
    app.register_blueprint(admin_bp)
    return app
```

DB session creation in admin routes — reuse pattern:

```python
# From src/admin/routes.py:28-32
def _get_db_session():
    engine = create_engine(current_app.config["DATABASE_URL"], echo=False)
    Session = sessionmaker(bind=engine)
    return Session()
```

User persona in DB — stored per-user:

```python
# From src/database/models.py:43
persona = Column(String(50), default="marta", nullable=False)
```

Available personas — importable dict:

```python
# From src/ai/prompts.py:14-21
AVAILABLE_PERSONAS = {
    "marta": ("Марта", "Тёплая, дружелюбная..."),
    "professional": ("Профессионал", "Точная, пунктуальная..."),
    # ...
}
```

Flask admin runs in a daemon thread alongside the async bot:

```python
# From src/main.py:307-318
admin_thread = threading.Thread(
    target=admin_app.run,
    kwargs={"host": "0.0.0.0", "port": self.config.admin_port, ...},
    daemon=True,
)
admin_thread.start()
```

---

## 3. Proposed Solution

### Approach

Добавить новый Flask Blueprint (`webapp_bp`) в существующее Flask-приложение (`src/admin/app.py`). Blueprint предоставляет:
1. **HTML-страницу** Mini App (SPA на vanilla JS + Telegram WebApp JS SDK)
2. **JSON API** для CRUD-операций (персоны, триггеры, заметки, память, настройки)
3. **HMAC-аутентификацию** через `initData` от Telegram — каждый API-запрос проверяет подпись

Фронтенд — single-page HTML файл с встроенным CSS/JS, использующий Telegram WebApp SDK для:
- Получения `initData` (user_id, hash) для аутентификации API-запросов
- Адаптации под тему Telegram (тёмная/светлая)
- Закрытия Mini App после действий

Menu Button регистрируется через `set_chat_menu_button` при старте бота в `main.py`.

### Concept Diagram

```
┌──────────────────────────────────────────────┐
│  Telegram Mini App (WebApp)                   │
│                                               │
│  ┌─────────┐ ┌─────────┐ ┌─────────┐        │
│  │ Personas│ │Triggers │ │  Notes  │        │
│  │  (tab)  │ │  (tab)  │ │  (tab)  │        │
│  └────┬────┘ └────┬────┘ └────┬────┘        │
│       │           │           │              │
│  ┌────┴────┐ ┌────┴────┐ ┌────┴────┐        │
│  │ Memory │ │Settings │ │         │        │
│  │  (tab)  │ │  (tab)  │ │         │        │
│  └────┬────┘ └────┬────┘ └─────────┘        │
│       │           │                          │
│       └─────┬─────┘                          │
│             │ fetch('/webapp/api/...',        │
│             │   headers: {X-Init-Data: ...}) │
└─────────────┼────────────────────────────────┘
              │
              ▼
┌─────────────────────────────────────────────┐
│  Flask Server (same process as admin)        │
│                                              │
│  webapp_bp Blueprint                         │
│  ├── GET  /webapp/           → SPA HTML      │
│  ├── GET  /webapp/api/me     → user info     │
│  ├── GET  /webapp/api/personas → list        │
│  ├── POST /webapp/api/personas → switch      │
│  ├── GET  /webapp/api/triggers → list        │
│  ├── POST /webapp/api/triggers → create      │
│  ├── DELETE /webapp/api/triggers/<id>         │
│  ├── GET  /webapp/api/notes    → list        │
│  ├── GET  /webapp/api/notes/<id> → detail    │
│  ├── PUT  /webapp/api/notes/<id> → update    │
│  ├── DELETE /webapp/api/notes/<id>            │
│  ├── GET  /webapp/api/memory   → facts       │
│  ├── DELETE /webapp/api/memory/<idx>          │
│  ├── POST /webapp/api/settings/timezone       │
│  ├── GET  /webapp/api/changelog → releases   │
│  └── middleware: validate_initdata()          │
│                                              │
│  ┌─────────────────────────────────────────┐ │
│  │ @validate_webapp decorator              │ │
│  │ 1. Parse X-Init-Data header             │ │
│  │ 2. HMAC-SHA256(bot_token, "WebAppData") │ │
│  │ 3. Compare hash                         │ │
│  │ 4. Check auth_date freshness            │ │
│  │ 5. Extract user_id → g.webapp_user_id   │ │
│  └─────────────────────────────────────────┘ │
└──────────────────────────────────────────────┘
```

### Alternatives Considered

| Approach | Pros | Cons | Verdict |
|----------|------|------|---------|
| Flask Blueprint в существующем app (vanilla HTML+JS) | Нулевой build step, переиспользует Flask инфраструктуру, быстрая разработка | Ограниченные возможности UI, нет компонентной модели | **Selected** — простота, минимум зависимостей, переиспользование |
| Отдельный React SPA + API | Богатый UI, компонентная модель, лучший DX | Отдельный build step (Vite), два деплоя, CDN/статика | Rejected — избыточная сложность для 5 экранов |
| Inline Keyboards в Telegram (без Mini App) | Нулевой бэкенд, нативный UI | Очень ограниченный UX, нет форм, нет списков | Rejected — не подходит для CRUD-интерфейсов |

### Key Design Decisions

- **Аутентификация через `X-Init-Data` header**: каждый API-запрос передаёт `Telegram.WebApp.initData` в header. Сервер проверяет HMAC-подпись и извлекает `user_id`. Не нужны сессии, куки или токены.
- **Single HTML file с inline CSS/JS**: всё в одном файле, обслуживается Flask. Telegram WebApp SDK подключается через CDN. Минимизирует количество HTTP-запросов при открытии.
- **Переиспользование Flask app**: WebApp Blueprint регистрируется в том же `create_app()`, что и admin. Общий порт, общий процесс. Не нужен отдельный сервер.
- **Проверка `is_approved`**: Mini App проверяет, что пользователь одобрен в БД (аналогично `is_user_allowed` в `handlers.py`). Неодобренные пользователи видят сообщение об ошибке.

---

## 4. Implementation Plan

### Step 1: Add `WEBAPP_URL` config variable

**File(s)**: `src/utils/config.py` (MODIFY), `.env.example` (MODIFY)

Добавить URL для Mini App, который будет использоваться при регистрации Menu Button и в HTML-шаблоне.

```python
# In Config dataclass, after admin_password field:
webapp_url: Optional[str] = None  # Full HTTPS URL where Mini App is hosted

# In Config.from_env():
webapp_url=os.getenv("WEBAPP_URL"),
```

```bash
# In .env.example:
# Telegram Mini App (WebApp)
# Full HTTPS URL where the bot's web server is accessible
# Required for Mini App Menu Button (e.g. https://your-domain.com/webapp/)
# WEBAPP_URL=https://your-domain.com/webapp/
```

### Step 2: Create WebApp auth module

**File(s)**: `src/webapp/auth.py` (NEW)

HMAC-валидация `initData` по спецификации Telegram. Декоратор `@validate_webapp` для защиты API-роутов.

```python
"""Telegram WebApp initData HMAC validation."""

import hashlib
import hmac
import json
import time
from functools import wraps
from urllib.parse import parse_qs

from flask import current_app, g, jsonify, request


def validate_init_data(init_data_raw: str, bot_token: str, max_age_seconds: int = 3600) -> dict | None:
    """Validate Telegram WebApp initData string.

    Args:
        init_data_raw: Raw initData query string from Telegram.WebApp.initData.
        bot_token: Bot token for HMAC verification.
        max_age_seconds: Maximum allowed age of auth_date.

    Returns:
        Parsed data dict if valid, None if invalid.
    """
    parsed = parse_qs(init_data_raw, keep_blank_values=True)
    # Flatten single-value lists
    data = {k: v[0] for k, v in parsed.items()}

    received_hash = data.pop("hash", None)
    if not received_hash:
        return None

    # Build data-check-string: sorted key=value pairs joined by \n
    check_string = "\n".join(
        f"{k}={v}" for k, v in sorted(data.items())
    )

    # Secret key = HMAC-SHA256("WebAppData", bot_token)
    secret_key = hmac.new(
        b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256
    ).digest()

    # Computed hash = HMAC-SHA256(secret_key, data_check_string)
    computed_hash = hmac.new(
        secret_key, check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(computed_hash, received_hash):
        return None

    # Check freshness
    auth_date = data.get("auth_date")
    if auth_date and max_age_seconds > 0:
        try:
            if time.time() - int(auth_date) > max_age_seconds:
                return None
        except (ValueError, TypeError):
            return None

    # Parse user JSON
    user_str = data.get("user")
    if user_str:
        try:
            data["user"] = json.loads(user_str)
        except (json.JSONDecodeError, TypeError):
            pass

    return data


def validate_webapp(f):
    """Decorator to require valid Telegram WebApp initData on API endpoints.

    Reads initData from X-Init-Data header.
    Sets g.webapp_user_id and g.webapp_user on success.
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        init_data_raw = request.headers.get("X-Init-Data", "")
        if not init_data_raw:
            return jsonify({"error": "Missing X-Init-Data header"}), 401

        bot_token = current_app.config.get("TELEGRAM_BOT_TOKEN", "")
        data = validate_init_data(init_data_raw, bot_token)
        if data is None:
            return jsonify({"error": "Invalid or expired initData"}), 401

        user = data.get("user", {})
        user_id = user.get("id") if isinstance(user, dict) else None
        if not user_id:
            return jsonify({"error": "No user in initData"}), 401

        g.webapp_user_id = int(user_id)
        g.webapp_user = user
        return f(*args, **kwargs)

    return decorated
```

### Step 3: Create WebApp API routes

**File(s)**: `src/webapp/routes.py` (NEW)

JSON API blueprint with endpoints for all features.

```python
"""Telegram Mini App WebApp API routes."""

from datetime import datetime as dt, timezone as tz

from flask import Blueprint, g, jsonify, request, current_app, render_template
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from ..database.models import User, UserMemory, ScheduledTrigger, UserNote
from .auth import validate_webapp

webapp_bp = Blueprint("webapp", __name__, template_folder="templates")


def _get_db_session():
    """Create a new database session for the webapp."""
    engine = create_engine(current_app.config["DATABASE_URL"], echo=False)
    Session = sessionmaker(bind=engine)
    return Session()


def _check_user_approved(db, user_id: int) -> bool:
    """Check if user is approved in DB."""
    user = db.query(User).filter(User.user_id == user_id).first()
    if not user:
        return False
    return user.is_approved and not user.is_blocked


# ── SPA entry point ──────────────────────────────────────────────

@webapp_bp.route("/")
def index():
    """Serve the Mini App single-page application."""
    return render_template("webapp.html")


# ── API: User info ───────────────────────────────────────────────

@webapp_bp.route("/api/me")
@validate_webapp
def api_me():
    """Get current user info (persona, timezone, stats)."""
    db = _get_db_session()
    try:
        user = db.query(User).filter(User.user_id == g.webapp_user_id).first()
        if not user or not user.is_approved or user.is_blocked:
            return jsonify({"error": "User not authorized"}), 403
        return jsonify({
            "user_id": user.user_id,
            "username": user.username,
            "first_name": user.first_name,
            "persona": user.persona or "marta",
            "timezone": user.timezone,
            "total_messages": user.total_messages,
        })
    finally:
        db.close()


# ── API: Personas ────────────────────────────────────────────────

@webapp_bp.route("/api/personas")
@validate_webapp
def api_list_personas():
    """List available personas with current selection."""
    from ..ai.prompts import AVAILABLE_PERSONAS
    db = _get_db_session()
    try:
        if not _check_user_approved(db, g.webapp_user_id):
            return jsonify({"error": "User not authorized"}), 403
        user = db.query(User).filter(User.user_id == g.webapp_user_id).first()
        current = user.persona if user else "marta"
        personas = []
        for key, (display_name, description) in AVAILABLE_PERSONAS.items():
            personas.append({
                "key": key,
                "name": display_name,
                "description": description,
                "is_current": key == current,
            })
        return jsonify({"personas": personas, "current": current})
    finally:
        db.close()


@webapp_bp.route("/api/personas", methods=["POST"])
@validate_webapp
def api_set_persona():
    """Switch user's persona."""
    from ..ai.prompts import AVAILABLE_PERSONAS
    data = request.get_json(silent=True) or {}
    persona_key = data.get("persona", "").strip().lower()
    if persona_key not in AVAILABLE_PERSONAS:
        return jsonify({"error": f"Unknown persona: {persona_key}"}), 400

    db = _get_db_session()
    try:
        if not _check_user_approved(db, g.webapp_user_id):
            return jsonify({"error": "User not authorized"}), 403
        user = db.query(User).filter(User.user_id == g.webapp_user_id).first()
        if not user:
            return jsonify({"error": "User not found"}), 404
        old = user.persona
        user.persona = persona_key
        db.commit()
        display_name = AVAILABLE_PERSONAS[persona_key][0]
        return jsonify({
            "ok": True,
            "old_persona": old,
            "new_persona": persona_key,
            "display_name": display_name,
        })
    finally:
        db.close()


# ── API: Triggers ────────────────────────────────────────────────

@webapp_bp.route("/api/triggers")
@validate_webapp
def api_list_triggers():
    """List user's active triggers."""
    db = _get_db_session()
    try:
        if not _check_user_approved(db, g.webapp_user_id):
            return jsonify({"error": "User not authorized"}), 403
        triggers = (
            db.query(ScheduledTrigger)
            .filter(
                ScheduledTrigger.user_id == g.webapp_user_id,
                ScheduledTrigger.is_active == True,
            )
            .order_by(ScheduledTrigger.next_fire_at)
            .all()
        )
        result = []
        for t in triggers:
            result.append({
                "id": t.id,
                "name": t.name,
                "action_type": t.action_type,
                "action_payload": t.action_payload[:200],
                "cron_expression": t.cron_expression,
                "next_fire_at": t.next_fire_at.isoformat() + "Z" if t.next_fire_at else None,
                "fire_count": t.fire_count,
                "is_recurring": bool(t.cron_expression),
            })
        return jsonify({"triggers": result})
    finally:
        db.close()


@webapp_bp.route("/api/triggers/<int:trigger_id>", methods=["DELETE"])
@validate_webapp
def api_cancel_trigger(trigger_id):
    """Cancel a trigger by ID."""
    db = _get_db_session()
    try:
        if not _check_user_approved(db, g.webapp_user_id):
            return jsonify({"error": "User not authorized"}), 403
        trigger = (
            db.query(ScheduledTrigger)
            .filter(
                ScheduledTrigger.id == trigger_id,
                ScheduledTrigger.user_id == g.webapp_user_id,
                ScheduledTrigger.is_active == True,
            )
            .first()
        )
        if not trigger:
            return jsonify({"error": "Trigger not found"}), 404
        trigger.is_active = False
        db.commit()
        return jsonify({"ok": True, "id": trigger_id})
    finally:
        db.close()


# ── API: Notes ───────────────────────────────────────────────────

@webapp_bp.route("/api/notes")
@validate_webapp
def api_list_notes():
    """List user's notes."""
    db = _get_db_session()
    try:
        if not _check_user_approved(db, g.webapp_user_id):
            return jsonify({"error": "User not authorized"}), 403
        notes = (
            db.query(UserNote)
            .filter(UserNote.user_id == g.webapp_user_id)
            .order_by(UserNote.updated_at.desc())
            .all()
        )
        result = []
        for n in notes:
            result.append({
                "id": n.id,
                "title": n.title,
                "preview": n.content[:100],
                "updated_at": n.updated_at.isoformat() + "Z" if n.updated_at else None,
            })
        return jsonify({"notes": result})
    finally:
        db.close()


@webapp_bp.route("/api/notes/<int:note_id>")
@validate_webapp
def api_get_note(note_id):
    """Get full note content."""
    db = _get_db_session()
    try:
        if not _check_user_approved(db, g.webapp_user_id):
            return jsonify({"error": "User not authorized"}), 403
        note = (
            db.query(UserNote)
            .filter(UserNote.id == note_id, UserNote.user_id == g.webapp_user_id)
            .first()
        )
        if not note:
            return jsonify({"error": "Note not found"}), 404
        return jsonify({
            "id": note.id,
            "title": note.title,
            "content": note.content,
            "created_at": note.created_at.isoformat() + "Z" if note.created_at else None,
            "updated_at": note.updated_at.isoformat() + "Z" if note.updated_at else None,
        })
    finally:
        db.close()


@webapp_bp.route("/api/notes/<int:note_id>", methods=["PUT"])
@validate_webapp
def api_update_note(note_id):
    """Update a note's content."""
    db = _get_db_session()
    try:
        if not _check_user_approved(db, g.webapp_user_id):
            return jsonify({"error": "User not authorized"}), 403
        note = (
            db.query(UserNote)
            .filter(UserNote.id == note_id, UserNote.user_id == g.webapp_user_id)
            .first()
        )
        if not note:
            return jsonify({"error": "Note not found"}), 404
        data = request.get_json(silent=True) or {}
        if "title" in data:
            title = data["title"].strip()
            if not title or len(title) > 200:
                return jsonify({"error": "Title must be 1-200 chars"}), 400
            note.title = title
        if "content" in data:
            content = data["content"].strip()
            if len(content) > 50000:
                return jsonify({"error": "Content too long (max 50KB)"}), 400
            note.content = content
        note.updated_at = dt.utcnow()
        db.commit()
        return jsonify({"ok": True, "id": note.id})
    finally:
        db.close()


@webapp_bp.route("/api/notes/<int:note_id>", methods=["DELETE"])
@validate_webapp
def api_delete_note(note_id):
    """Delete a note."""
    db = _get_db_session()
    try:
        if not _check_user_approved(db, g.webapp_user_id):
            return jsonify({"error": "User not authorized"}), 403
        note = (
            db.query(UserNote)
            .filter(UserNote.id == note_id, UserNote.user_id == g.webapp_user_id)
            .first()
        )
        if not note:
            return jsonify({"error": "Note not found"}), 404
        db.delete(note)
        db.commit()
        return jsonify({"ok": True})
    finally:
        db.close()


# ── API: Memory ──────────────────────────────────────────────────

@webapp_bp.route("/api/memory")
@validate_webapp
def api_get_memory():
    """Get user's memory facts."""
    db = _get_db_session()
    try:
        if not _check_user_approved(db, g.webapp_user_id):
            return jsonify({"error": "User not authorized"}), 403
        memory = (
            db.query(UserMemory)
            .filter(UserMemory.user_id == g.webapp_user_id)
            .first()
        )
        text = memory.memory_text if memory else ""
        facts = [line.strip() for line in text.split("\n") if line.strip()]
        return jsonify({
            "facts": facts,
            "count": len(facts),
            "updated_at": memory.updated_at.isoformat() + "Z" if memory and memory.updated_at else None,
        })
    finally:
        db.close()


@webapp_bp.route("/api/memory/<int:fact_index>", methods=["DELETE"])
@validate_webapp
def api_delete_memory_fact(fact_index):
    """Delete a specific memory fact by index."""
    db = _get_db_session()
    try:
        if not _check_user_approved(db, g.webapp_user_id):
            return jsonify({"error": "User not authorized"}), 403
        memory = (
            db.query(UserMemory)
            .filter(UserMemory.user_id == g.webapp_user_id)
            .first()
        )
        if not memory or not memory.memory_text:
            return jsonify({"error": "No memory found"}), 404

        lines = memory.memory_text.split("\n")
        non_empty = [(i, line) for i, line in enumerate(lines) if line.strip()]
        if fact_index < 0 or fact_index >= len(non_empty):
            return jsonify({"error": "Fact index out of range"}), 400

        actual_index = non_empty[fact_index][0]
        del lines[actual_index]
        memory.memory_text = "\n".join(lines)
        db.commit()
        return jsonify({"ok": True, "remaining": len([l for l in lines if l.strip()])})
    finally:
        db.close()


@webapp_bp.route("/api/memory", methods=["DELETE"])
@validate_webapp
def api_clear_memory():
    """Clear all memory facts."""
    db = _get_db_session()
    try:
        if not _check_user_approved(db, g.webapp_user_id):
            return jsonify({"error": "User not authorized"}), 403
        memory = (
            db.query(UserMemory)
            .filter(UserMemory.user_id == g.webapp_user_id)
            .first()
        )
        if memory:
            memory.memory_text = ""
            db.commit()
        return jsonify({"ok": True})
    finally:
        db.close()


# ── API: Settings ────────────────────────────────────────────────

@webapp_bp.route("/api/settings/timezone", methods=["POST"])
@validate_webapp
def api_set_timezone():
    """Set user's timezone."""
    import pytz
    data = request.get_json(silent=True) or {}
    tz_str = data.get("timezone", "").strip()
    if not tz_str:
        return jsonify({"error": "timezone is required"}), 400
    try:
        pytz.timezone(tz_str)
    except pytz.exceptions.UnknownTimeZoneError:
        return jsonify({"error": f"Unknown timezone: {tz_str}"}), 400

    db = _get_db_session()
    try:
        if not _check_user_approved(db, g.webapp_user_id):
            return jsonify({"error": "User not authorized"}), 403
        user = db.query(User).filter(User.user_id == g.webapp_user_id).first()
        if not user:
            return jsonify({"error": "User not found"}), 404
        user.timezone = tz_str
        db.commit()
        return jsonify({"ok": True, "timezone": tz_str})
    finally:
        db.close()
```

### Step 4: Create the Mini App HTML template

**File(s)**: `src/webapp/templates/webapp.html` (NEW)

Single-page app с «Cyber Flat» дизайном. Использует Telegram WebApp JS SDK для `initData`, собственную тёмную тему вместо Telegram Theme vars.

#### Visual Concept: Cyber Flat

Тёмный минималистичный UI с фиксированной цветовой схемой:
- Background: `#0F0F13`
- Cards/Surfaces: `#1A1A20` с `1px border #2a2a35`
- Accent: Indigo/Purple `#818cf8`
- Text: white, secondary `text-gray-400`
- Rounded corners: `rounded-sm` / `rounded-md` (sharp look)
- Transitions: 150-200ms

#### CDN Dependencies

- **Tailwind CSS** via CDN play script: `<script src="https://cdn.tailwindcss.com"></script>`
- **Google Fonts**: Inter (UI text) + JetBrains Mono (memory terminal) via `<link>`
- **Icons**: inline SVGs (Lucide-style, `stroke-width="1.5"`)
- **Telegram WebApp SDK**: `telegram-web-app.js`

#### Navigation

Fixed **bottom** tab bar with icons + labels (5 tabs):
1. **Главная** (Home) — default tab, dashboard view
2. **Напоминания** (Clock) — trigger/reminder management
3. **Заметки** (FileText) — notes CRUD
4. **Память** (Brain) — memory facts
5. **Профиль** (User) — persona switcher, timezone, stats

Active tab: accent colored icon + text + subtle top highlight bar. No header bar — content starts immediately below Telegram's native header.

Menu Button in Telegram: emoji changes per-user based on active persona (🌸 Marta, 💼 Professional, 🔥 Rebel, 🦉 Philosopher, ⚡ Chaos, 🎩 Marti). Global default at startup: "✨".

#### Screens

**Главная (Dashboard)**:
- Greeting: "Привет, {first_name}" + subtitle
- "Ближайшие события" section: next 1-2 triggers as compact cards with bell icon
- "Последние заметки" section: latest 2 note previews (clickable → opens note)
- Quick action chips: "Все напоминания", "Все заметки", "Память" (no "Персоны" button)
- Loads triggers + notes data in parallel on mount

**Напоминания (formerly Триггеры)**:
- Vertical card list, new 3-row layout per card:
  - Row 1: name + "повтор" badge + three-dot menu ⋮ (no toggle switch)
  - Row 2: calendar date + fire count (small gray text)
  - Row 3: action_payload full width
- Three-dot menu → "Выключить" (replaces "Удалить") via `tg.showConfirm`
- Empty state: "Нет активных напоминаний"

**Заметки**:
- List view with flat dark cards: title, preview text, date (muted)
- Copy button (clipboard SVG) top-right — copies full note content, shows checkmark feedback
- Click card → detail view: back button (ChevronLeft), title input, content textarea, save/delete buttons

**Память**:
- Entries with `›` prefix in Inter font (`font-sans`, `text-xs` — not monospace)
- Leading `- ` stripped from facts on the client via `fact.replace(/^-\s*/, '')`
- Facts clamped to 2 lines (`-webkit-line-clamp: 2`) by default
- Tap on a fact toggles expand/collapse (full text vs 2-line clamp)
- X icon for individual fact deletion
- "Очистить память" subtle text link at bottom

**Профиль (formerly Персоны + Settings)**:
- Header: persona avatar (64px round) + user first name + persona emoji + message count
- **Секция "Персона"**: collapsible card showing current persona
  - First tap on card → expands: larger avatar, full description text, shows list of other personas below
  - First tap on other persona card → expands that card (larger avatar, full description)
  - Second tap on expanded persona card → switches to that persona
- **Секция "Часовой пояс"**: collapsible card showing current timezone
  - Tap → expands timezone picker with search input + grouped list (~35 zones)
  - Groups: Популярные, Россия, Европа, Азия, Америка
  - Search filters by city name, UTC offset, IANA id
  - Tap on a zone → saves immediately and collapses picker
- **Секция "О боте"**: 2x2 grid with stats (facts, reminders, notes, messages)
- No settings overlay — all settings integrated into Profile screen

#### Key Implementation Details

Файл содержит:
- `<script src="https://cdn.tailwindcss.com">` + custom `tailwind.config` with project colors
- Google Fonts link for Inter + JetBrains Mono
- Minimal `<style>` block for animations, menu popups, fact clamp/expand, profile sections, timezone picker, persona card states
- `api()` wrapper function (fetch with `X-Init-Data` header)
- `tg.ready()`, `tg.expand()`
- Loading screen + access denied screen
- State variables: `expandedPersonaKey`, `expandedFactIndices`, `profileTimezoneExpanded`, `profilePersonaExpanded`
- Static data: `PERSONA_EMOJIS` (key→emoji map), `TIMEZONE_DATA` (~35 zones in 5 groups)
- All render functions: `loadDashboard`, `loadProfile`, `loadTriggers`, `loadNotes`, `loadMemory`
- Profile helpers: `buildPersonaCardContent`, `toggleProfilePersona`, `handlePersonaTap`, `toggleProfileTimezone`, `renderTimezoneList`, `filterTimezones`, `selectTimezone`
- Memory helpers: `toggleFact` (expand/collapse)
- Utilities: `escapeHtml`, `escapeAttr`, `formatDate`
- Confirmation dialogs via `tg.showConfirm` and `tg.showAlert`

### Step 5: Register WebApp blueprint in Flask app

**File(s)**: `src/admin/app.py` (MODIFY)

```python
# After existing admin_bp registration, add:
def create_app(config: Config, history_manager=None) -> Flask:
    # ... existing code ...

    # Store bot token for WebApp initData validation
    app.config["TELEGRAM_BOT_TOKEN"] = config.telegram_bot_token

    # Register admin routes
    from .routes import admin_bp
    app.register_blueprint(admin_bp)

    # Register WebApp routes
    from ..webapp.routes import webapp_bp
    app.register_blueprint(webapp_bp, url_prefix="/webapp")

    return app
```

### Step 6: Create `__init__.py` for webapp package

**File(s)**: `src/webapp/__init__.py` (NEW)

```python
"""Telegram Mini App (WebApp) — web UI for bot management."""
```

### Step 7: Register Menu Button on bot startup

**File(s)**: `src/main.py` (MODIFY)

В методе `start()`, после `set_my_commands`, добавить регистрацию Menu Button:

```python
# In TelegramAIBot.start(), after set_my_commands:
if self.config.webapp_url:
    from telegram import MenuButtonWebApp, WebAppInfo
    try:
        await self.application.bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(
                text="Управление",
                web_app=WebAppInfo(url=self.config.webapp_url),
            )
        )
        logger.info(f"Menu Button set to WebApp: {self.config.webapp_url}")
    except Exception as e:
        logger.error(f"Failed to set Menu Button: {e}")
```

### Step 8: Update documentation

**File(s)**: `docs/config.md` (MODIFY), `docs/mcp-tools.md` — no changes needed, `CLAUDE.md` (MODIFY)

Обновить:
- `docs/config.md` — добавить `WEBAPP_URL`
- `CLAUDE.md` — добавить `src/webapp/` в Project Structure
- `docs/backlog/ideas/telegram-mini-app.md` — обновить статус на `in-progress`

---

## 5. File Change Summary

| File | Change | Description |
|------|--------|-------------|
| `src/webapp/__init__.py` | **NEW** | Package init |
| `src/webapp/auth.py` | **NEW** | HMAC validation of Telegram initData |
| `src/webapp/routes.py` | **NEW** | Flask Blueprint with JSON API (13 endpoints) |
| `src/webapp/templates/webapp.html` | **NEW** | Single-page Mini App (HTML + CSS + JS) |
| `src/admin/app.py` | **MODIFY** | Register webapp_bp, store bot_token in config |
| `src/main.py` | **MODIFY** | Register Menu Button via `set_chat_menu_button` |
| `src/utils/config.py` | **MODIFY** | Add `webapp_url` field |
| `.env.example` | **MODIFY** | Add `WEBAPP_URL` variable |
| `CLAUDE.md` | **MODIFY** | Add `src/webapp/` to project structure |
| `docs/config.md` | **MODIFY** | Document `WEBAPP_URL` |
| `docs/backlog/ideas/telegram-mini-app.md` | **MODIFY** | Update status |

---

## 6. Configuration Changes

| Variable | Default | Description |
|----------|---------|-------------|
| `WEBAPP_URL` | `None` (disabled) | Full HTTPS URL where Mini App is served (e.g. `https://bot.example.com/webapp/`). Required for Menu Button. If not set, Menu Button is not registered and WebApp blueprint is still available but won't be discoverable. |

---

## 7. Edge Cases and Race Conditions

1. **Concurrent persona switch (chat + Mini App)**: Пользователь меняет персону через Mini App одновременно с запросом в чат. Mini App напрямую обновляет `user.persona` в БД, а agent читает персону через `@agent.instructions` при каждом `agent.run()`. Поскольку agent использует динамические инструкции (`build_system_prompt`), следующий `agent.run()` уже подхватит новую персону. Однако Mini App не вызывает `history_manager.mark_context_init()`, поэтому не будет context preservation (summary + re-init). Это приемлемый trade-off: Mini App предназначен для быстрого переключения без LLM-оверхеда.

2. **initData expiry**: `auth_date` в initData проверяется на свежесть (1 час по умолчанию). Если пользователь оставил Mini App открытым надолго, API-вызовы начнут возвращать 401. Фронтенд должен показать сообщение и предложить переоткрыть Mini App (`tg.close()`).

3. **Удаление факта из памяти по индексу**: Индексы факторов основаны на позиции непустых строк. Если два запроса на удаление пришли одновременно, второй может удалить неправильный факт. Маловероятно (один пользователь, sequential UI), но можно митигировать через optimistic locking в будущем.

4. **Неодобренный пользователь**: Telegram не ограничивает открытие Mini App для неодобренных пользователей. Каждый API-вызов проверяет `is_approved`, неодобренные видят 403. Фронтенд показывает сообщение «Доступ закрыт» при первом `/api/me` вызове.

5. **Bot token в Flask config**: Token хранится в `app.config["TELEGRAM_BOT_TOKEN"]` для HMAC-валидации. Flask config доступен только серверному коду, не отдаётся клиенту. Это безопасно.

6. **DB session per request**: Каждый API-запрос создаёт новую DB session через `_get_db_session()` (аналогично admin panel). Нет shared state, нет race conditions между запросами.

---

## 8. Testing Plan

### Unit Tests
- [ ] `validate_init_data()` с валидным HMAC — возвращает parsed data
- [ ] `validate_init_data()` с невалидным hash — возвращает None
- [ ] `validate_init_data()` с истёкшим auth_date — возвращает None
- [ ] `validate_init_data()` без hash — возвращает None
- [ ] `@validate_webapp` decorator: запрос без header → 401
- [ ] `@validate_webapp` decorator: запрос с валидным header → sets `g.webapp_user_id`

### Integration Tests
- [ ] API `/webapp/api/personas` — возвращает список с `is_current`
- [ ] API `POST /webapp/api/personas` — обновляет персону в БД
- [ ] API `/webapp/api/triggers` — возвращает только active триггеры текущего пользователя
- [ ] API `DELETE /webapp/api/triggers/<id>` — деактивирует триггер
- [ ] API `/webapp/api/notes` — CRUD lifecycle (list, get, update, delete)
- [ ] API `/webapp/api/memory` — get facts, delete fact by index, clear all
- [ ] API `POST /webapp/api/settings/timezone` — валидная IANA timezone
- [ ] API `POST /webapp/api/settings/timezone` — невалидная timezone → 400
- [ ] Cross-user isolation: user A не может удалить триггер/заметку user B

### Manual Testing
- [ ] Открыть Mini App через Menu Button в Telegram → видна страница с табами
- [ ] Переключить персону → в следующем сообщении бот отвечает в новом стиле
- [ ] Посмотреть список триггеров → отображаются активные
- [ ] Отменить триггер → исчезает из списка, бот не напоминает
- [ ] Открыть заметку → полный контент виден
- [ ] Отредактировать заметку → изменения сохраняются, видны в `/notes`
- [ ] Удалить факт из памяти → исчезает из списка, `/memory` подтверждает
- [ ] Очистить всю память → подтверждение → `/memory` пуст
- [ ] Установить таймзону → бот использует при создании триггеров
- [ ] Тёмная тема Telegram → Mini App адаптируется
- [ ] Оставить Mini App открытым > 1 часа → при действии показывает ошибку

---

## 9. Risks and Mitigations

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| HTTPS requirement — Mini App требует HTTPS | High | High | Нужен TLS-сертификат (Let's Encrypt). Документировать в README. Для dev можно использовать ngrok. |
| Flask в daemon thread — не production-ready | Medium | Medium | Для production заменить на gunicorn/uvicorn за nginx. Для текущего масштаба (single-user bot) достаточно. |
| Persona switch без context preservation | Low | Low | Осознанный trade-off. Пользователь может `/reset` если контекст устарел. В будущем можно добавить webhook к боту. |
| initData expiry при долгом использовании | Medium | Low | Фронтенд обрабатывает 401 и предлагает переоткрыть. |
| Memory fact deletion by index — index shift | Low | Low | UI sequential, один пользователь. В будущем — UUID для фактов. |

---

## 10. Backward Compatibility

Полностью обратно-совместимо:

- **Новый env var `WEBAPP_URL`**: опциональный, по умолчанию `None`. Если не задан, Menu Button не регистрируется, всё работает как раньше.
- **Новый Flask blueprint**: добавляется к существующему Flask app под `/webapp/` prefix. Не конфликтует с admin routes (которые живут на `/`).
- **Нет изменений DB schema**: все API-эндпоинты читают/пишут существующие таблицы.
- **Нет изменений в bot handlers**: текстовые команды и чат продолжают работать.
- **Config dataclass**: новое поле с `Optional[str] = None` — не ломает существующие деплои.

---

## 11. Future Enhancements (Out of Scope)

- **Создание триггеров через Mini App**: сложный UX (cron builder, timezone-aware datetime picker). Лучше оставить в чате, где бот сам конвертирует время.
- **Создание заметок через Mini App**: можно добавить, но основной use case — создание через чат (бот сохраняет текст как есть).
- **WebSocket для real-time обновлений**: обновлять список триггеров при срабатывании. Избыточно для текущего масштаба.
- **Отдельный production-ready web server**: gunicorn + nginx вместо Flask dev server в daemon thread.
- **Theme customization**: выбор акцентного цвета, кастомизация UI.
- **Webhook уведомление бота при смене персоны**: чтобы бот знал о смене и мог сделать context preservation.
- **Inline mode**: открытие Mini App через inline button в сообщении бота (не только Menu Button).

---

## 12. Brainstorm Insights

> Analyzed by 4-agent brainstorm team on 2026-02-28

### Critical

- **[Architect]** `_get_db_session()` creates a new `create_engine()` on every API request. This is expensive and can leak connections. The existing codebase uses `DatabaseManager` with a shared engine in `src/database/repository.py`. The WebApp routes should reuse the shared engine (passed via `app.config` or `g`) rather than creating one per request. This is a must-fix — under load, connection exhaustion will crash the app.

- **[Security]** No rate limiting on any API endpoint. A malicious or buggy client can spam DELETE `/api/memory/<idx>` or POST `/api/personas` at high frequency. At minimum, add per-user rate limiting (e.g., 30 requests/minute) via a simple in-memory counter or Flask-Limiter.

- **[Critic]** HTTPS is listed as a risk but not solved. Telegram Mini Apps **require** HTTPS — this is a hard deployment blocker, not a "risk". The design doc should include a concrete HTTPS setup plan (e.g., nginx reverse proxy + Let's Encrypt, or Cloudflare tunnel) as part of implementation, not as a future consideration.

- **[Critic]** Flask dev server in a daemon thread is not appropriate for serving a user-facing web application. The admin panel is acceptable (single admin user, infrequent access), but the Mini App will be used by end users with real-time expectations. This needs at minimum a production WSGI server (gunicorn) or the design should acknowledge this limitation with a concrete migration path in Step 1.

### Important

- **[Architect]** The design doesn't reuse existing `DatabaseManager` or repository classes from `src/database/repository.py`. The codebase has `UserRepository`, `ScheduledTriggerRepository`, `NoteRepository`, `MemoryRepository` with well-tested methods. The WebApp routes duplicate this logic with raw SQLAlchemy queries. Should import and use existing repositories for consistency, DRY, and to avoid divergent bug fixes.

- **[Security]** Memory deletion by index has a TOCTOU (time-of-check-to-time-of-use) race condition. If two DELETE requests arrive concurrently, the second may delete the wrong fact because indices shift after the first deletion. While unlikely (single user, sequential UI), it's architecturally fragile. Consider using fact content hash or adding stable IDs to memory facts.

- **[Security]** ~~No Content-Security-Policy (CSP) headers.~~ **RESOLVED**: CSP headers added in `routes.py`. Current policy: `script-src 'self' https://telegram.org https://cdn.tailwindcss.com 'unsafe-inline'; style-src 'self' https://fonts.googleapis.com 'unsafe-inline'; font-src 'self' https://fonts.gstatic.com; img-src 'self' https://i.pravatar.cc data:; connect-src 'self'`.

- **[UX]** ~~No empty states designed.~~ **RESOLVED**: All tabs now show SVG icon + descriptive text in Russian for empty states (e.g., "Нет активных триггеров. Создайте через чат с Мартой!").

- **[UX]** ~~No loading/spinner states described.~~ **RESOLVED**: All tabs show an accent-colored spinner while loading data. Actions use `tg.showAlert` / `tg.showConfirm` for feedback.

- **[UX]** No success feedback after actions. After switching persona, canceling a trigger, or deleting a note — what does the user see? Design should specify toast/snackbar notifications (e.g., "Persona switched to Professional") or use `Telegram.WebApp.showAlert()`.

- **[Critic]** MVP scope is too large. 5 tabs + 13 API endpoints for a first version is over-scoped. Recommend shipping MVP with 2-3 tabs: **Personas** (highest value: saves LLM tokens, most frequent action) + **Memory** (unique capability not available via commands) + optionally **Triggers** (view/cancel only). Notes editing and Settings can be added later.

### Nice-to-have

- **[Architect]** Consider adding a `webapp_bp.before_request` hook that runs `_check_user_approved()` once, instead of repeating the check in every endpoint. This reduces boilerplate and ensures consistency.

- **[Architect]** The `api_set_persona()` endpoint imports `AVAILABLE_PERSONAS` inside the function body (lazy import). This is inconsistent — some imports are at module level, some are lazy. Pick one pattern.

- **[Security]** Error messages like "User not found" (404) vs "User not authorized" (403) could reveal whether a user exists in the system. For external-facing APIs, consider unified error messages. However, since this is behind Telegram's initData auth, the risk is minimal.

- **[UX]** Menu Button text "Управление" (Management) is functional but not inviting. Consider "Настройки" (Settings) or "Марта" (the bot's name) — something more personal and aligned with the bot's persona.

- **[UX]** Note editing UX is underspecified. Does tapping a note open inline editing? A modal? A separate view? The design says "full content with editing capability" but doesn't specify the interaction pattern. Recommend a separate detail view with an edit button that toggles to edit mode.

- **[Critic]** Persona switching could be 80% solved with inline keyboards on a `/persona` command — zero new infrastructure, native Telegram UI. Consider this as Phase 0 before building the Mini App.

- **[Critic]** The single-file HTML approach (300-400 lines of mixed HTML/CSS/JS) will be difficult to maintain and debug. If proceeding, consider splitting into separate CSS and JS files served as static assets — Flask supports this natively with `static_folder`.

### Conflicting Views

- **Scope (Critic vs Architect/UX)**: Critic argues for radical MVP reduction (2 tabs), while Architect and UX analyzed all 5 tabs as designed. **Recommendation**: Start with 3-tab MVP (Personas, Memory, Triggers read-only). Notes and Settings are lower priority and can be Phase 2. This reduces initial API endpoints from 13 to ~7.

- **Inline Keyboards vs Mini App (Critic vs Design)**: Critic suggests inline keyboards could solve persona switching without a Mini App. The design rejected this. **Recommendation**: Both approaches have merit. Implement persona inline keyboard as a quick win (/persona command), then build Mini App for the richer features (memory management, trigger overview) that truly need a web UI.

- **DB Access Pattern (Architect vs Design)**: Design proposes raw SQLAlchemy queries in routes; Architect recommends reusing existing repositories. **Recommendation**: Use existing repositories. They're tested, consistent, and any future bug fix applies to both bot and WebApp.

### Recommended Next Steps

1. **Fix DB session management**: Replace per-request `create_engine()` with shared engine. Reuse existing repository classes from `src/database/repository.py`.
2. **Solve HTTPS deployment**: Add concrete HTTPS setup instructions (nginx + certbot or cloudflare tunnel) to the implementation plan. This is a prerequisite, not a risk.
3. **Reduce MVP scope**: Start with 3 tabs (Personas, Memory, Triggers). Add Notes and Settings in Phase 2.
4. **Add CSP headers and rate limiting**: Security essentials before serving to end users.
5. **Design empty states and loading UX**: Specify what users see when data is loading or empty.
6. **Consider inline keyboards as Phase 0**: Quick `/persona` command with inline keyboard buttons before building the full Mini App.
