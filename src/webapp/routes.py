"""Telegram Mini App WebApp API routes."""

import json
import os
from datetime import datetime

from flask import Blueprint, g, jsonify, request, current_app, render_template, send_from_directory
from sqlalchemy import desc, func

from ..ai.prompts import PERSONAS
from ..database.models import User, UserMemory, ScheduledTrigger, UserNote, Event
from ..utils.logger import get_logger
from .auth import validate_init_data

logger = get_logger(__name__)

webapp_bp = Blueprint("webapp", __name__, template_folder="templates", static_folder="static", static_url_path="/static")

# Directory containing persona avatar images (_512.png files).
_PERSONAS_DIR = os.path.join(os.path.dirname(__file__), "..", "ai", "personas")


def _get_db():
    """Get the request-scoped database session, creating one if needed."""
    if "db" not in g:
        g.db = current_app.config["DB_SESSION_FACTORY"]()
    return g.db


# ── Hooks ────────────────────────────────────────────────────────


@webapp_bp.before_request
def authenticate_and_check_approval():
    """Authenticate via initData and check user approval for all API routes.

    Skips the SPA index route, static assets, and public endpoints.
    For API routes: validates X-Init-Data header, extracts user_id,
    then verifies the user is approved and not blocked.

    Stores the DB user object in g.db_user so endpoints can reuse it
    without a redundant query.
    """
    if request.endpoint in ("webapp.index", "webapp.persona_image", "webapp.api_changelog", "webapp.static"):
        return None

    # 1. Validate initData from header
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

    # 2. Check user is approved (reuse session for entire request)
    db = _get_db()
    db_user = db.query(User).filter(User.user_id == g.webapp_user_id).first()
    if not db_user or not db_user.is_approved or db_user.is_blocked:
        return jsonify({"error": "User not authorized"}), 403

    g.db_user = db_user
    return None


@webapp_bp.teardown_request
def close_db_session(exc):
    """Close the request-scoped DB session."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


@webapp_bp.after_request
def add_security_headers(response):
    """Add Content Security Policy headers."""
    response.headers["Content-Security-Policy"] = (
        "script-src 'self' https://telegram.org https://cdn.tailwindcss.com 'unsafe-inline'; "
        "style-src 'self' https://fonts.googleapis.com 'unsafe-inline'; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data:; "
        "connect-src 'self'"
    )
    return response


# ── SPA entry point ──────────────────────────────────────────────


@webapp_bp.after_request
def add_static_cache_headers(response):
    """Prevent aggressive caching of static JS/CSS files."""
    if request.path.startswith("/webapp/static/"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response


@webapp_bp.route("/")
def index():
    """Serve the Mini App single-page application."""
    return render_template("webapp.html")


@webapp_bp.route("/img/persona/<persona_key>.png")
def persona_image(persona_key):
    """Serve persona avatar image (no auth required)."""
    if persona_key not in PERSONAS:
        return jsonify({"error": "Unknown persona"}), 404
    filename = f"{persona_key}_512.png"
    return send_from_directory(
        os.path.normpath(_PERSONAS_DIR), filename, mimetype="image/png"
    )


# ── API: User info ───────────────────────────────────────────────


@webapp_bp.route("/api/me")
def api_me():
    """Get current user info (persona, timezone, stats)."""
    user = g.db_user
    return jsonify({
        "user_id": user.user_id,
        "username": user.username,
        "first_name": user.first_name,
        "persona": user.persona or "marta",
        "timezone": user.timezone,
        "total_messages": user.total_messages,
    })


# ── API: Personas ────────────────────────────────────────────────


@webapp_bp.route("/api/personas")
def api_list_personas():
    """List available personas with current selection."""
    current = g.db_user.persona or "marta"
    personas = []
    for key, p in PERSONAS.items():
        personas.append({
            "key": key,
            "name": p.name,
            "emoji": p.emoji,
            "description": p.description,
            "is_current": key == current,
        })
    return jsonify({"personas": personas, "current": current})


@webapp_bp.route("/api/personas", methods=["POST"])
def api_set_persona():
    """Switch user's persona."""
    data = request.get_json(silent=True) or {}
    persona_key = data.get("persona", "").strip().lower()
    if persona_key not in PERSONAS:
        return jsonify({"error": f"Unknown persona: {persona_key}"}), 400

    user = g.db_user
    old = user.persona
    user.persona = persona_key
    _get_db().commit()
    display_name = PERSONAS[persona_key].name

    # Update menu button emoji (fire-and-forget via bot's event loop)
    _update_menu_button_async(g.webapp_user_id, persona_key)

    # Trigger context preservation (summary → clear history → init with new persona)
    _trigger_context_preservation(g.webapp_user_id, old or "marta", persona_key)

    return jsonify({
        "ok": True,
        "old_persona": old,
        "new_persona": persona_key,
        "display_name": display_name,
    })


def _update_menu_button_async(chat_id: int, persona: str) -> None:
    """Update the Telegram menu button emoji from a sync Flask context.

    Schedules the async update on the bot's event loop and waits up to 5s for
    the result so errors are not silently swallowed.
    """
    import asyncio
    bot = current_app.config.get("TELEGRAM_BOT")
    loop = current_app.config.get("EVENT_LOOP")
    webapp_url = current_app.config.get("WEBAPP_URL")
    if not bot or not loop or not webapp_url:
        logger.warning(
            "Cannot update menu button: bot=%s, loop=%s, webapp_url=%s",
            bool(bot), bool(loop), bool(webapp_url),
        )
        return
    from ..utils.telegram import update_menu_button_emoji
    try:
        asyncio.run_coroutine_threadsafe(
            update_menu_button_emoji(bot, chat_id, persona, webapp_url),
            loop,
        )
        logger.debug("Menu button update scheduled for chat %s → %s", chat_id, persona)
    except Exception as e:
        logger.error("Failed to schedule menu button update for chat %s: %s", chat_id, e)


def _trigger_context_preservation(user_id: int, old_persona: str, new_persona: str) -> None:
    """Mark user for context preservation and schedule it on the bot's event loop.

    Same flow as the in-chat set_persona tool: summarize old conversation,
    clear history, initialize new persona session, send transformation message.
    """
    import asyncio
    agent_service = current_app.config.get("AGENT_SERVICE")
    bot = current_app.config.get("TELEGRAM_BOT")
    loop = current_app.config.get("EVENT_LOOP")
    if not agent_service or not bot or not loop:
        logger.warning(
            "Cannot trigger context preservation: agent_service=%s, bot=%s, loop=%s",
            bool(agent_service), bool(bot), bool(loop),
        )
        return
    agent_service.history_manager.mark_context_init(user_id, old_persona, new_persona)
    try:
        asyncio.run_coroutine_threadsafe(
            agent_service.initialize_session_with_context(user_id, bot),
            loop,
        )
        logger.debug("Context preservation scheduled for user %s", user_id)
    except Exception as e:
        logger.error("Failed to schedule context preservation for user %s: %s", user_id, e)


# ── API: Triggers ────────────────────────────────────────────────


@webapp_bp.route("/api/triggers")
def api_list_triggers():
    """List user's active triggers."""
    db = _get_db()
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
            "next_fire_at": t.next_fire_at.isoformat() if t.next_fire_at else None,
            "fire_count": t.fire_count,
            "is_recurring": bool(t.cron_expression),
            "event_id": t.event_id,
        })
    return jsonify({"triggers": result})


@webapp_bp.route("/api/triggers/<int:trigger_id>", methods=["DELETE"])
def api_cancel_trigger(trigger_id):
    """Cancel a trigger by ID."""
    db = _get_db()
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


# ── API: Events ──────────────────────────────────────────────


@webapp_bp.route("/api/events")
def api_list_events():
    """List user's events with optional date range filtering."""
    from_str = request.args.get("from")
    to_str = request.args.get("to")
    db = _get_db()
    q = db.query(Event).filter(Event.user_id == g.webapp_user_id).order_by(Event.start_at)
    try:
        if from_str:
            q = q.filter(Event.start_at >= datetime.fromisoformat(from_str))
        if to_str:
            q = q.filter(Event.start_at < datetime.fromisoformat(to_str))
    except ValueError:
        return jsonify({"error": "Invalid date format"}), 400
    events = q.all()
    return jsonify([{
        "id": e.id, "title": e.title,
        "description": e.description[:200] if e.description else "",
        "start_at": e.start_at.isoformat(), "end_at": e.end_at.isoformat() if e.end_at else None,
        "all_day": e.all_day, "location": e.location,
    } for e in events])


@webapp_bp.route("/api/events", methods=["POST"])
def api_create_event():
    data = request.get_json()
    title = (data.get("title") or "").strip()
    if not title or len(title) > 255:
        return jsonify({"error": "Title required (1-255 chars)"}), 400
    if "start_at" not in data:
        return jsonify({"error": "start_at required"}), 400
    try:
        start_at = datetime.fromisoformat(data["start_at"])
        end_at = datetime.fromisoformat(data["end_at"]) if data.get("end_at") else None
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid date format"}), 400
    db = _get_db()
    event = Event(user_id=g.webapp_user_id, title=title, start_at=start_at, end_at=end_at,
                  all_day=data.get("all_day", False),
                  location=(data.get("location") or "").strip() or None,
                  description=(data.get("description") or "").strip())
    db.add(event)
    db.commit()
    return jsonify({"ok": True, "id": event.id}), 201


@webapp_bp.route("/api/events/<int:event_id>", methods=["PUT"])
def api_update_event(event_id):
    db = _get_db()
    event = db.query(Event).filter(Event.id == event_id, Event.user_id == g.webapp_user_id).first()
    if not event:
        return jsonify({"error": "Not found"}), 404
    data = request.get_json()
    for field in ("title", "description", "location", "all_day"):
        if field in data:
            setattr(event, field, data[field])
    try:
        if "start_at" in data:
            event.start_at = datetime.fromisoformat(data["start_at"])
        if "end_at" in data:
            event.end_at = datetime.fromisoformat(data["end_at"]) if data["end_at"] else None
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid date format"}), 400
    db.commit()
    return jsonify({"ok": True})


@webapp_bp.route("/api/events/<int:event_id>", methods=["DELETE"])
def api_delete_event(event_id):
    db = _get_db()
    event = db.query(Event).filter(Event.id == event_id, Event.user_id == g.webapp_user_id).first()
    if not event:
        return jsonify({"error": "Not found"}), 404
    db.delete(event)
    db.commit()
    return jsonify({"ok": True})


# ── API: Notes ───────────────────────────────────────────────────


@webapp_bp.route("/api/notes")
def api_list_notes():
    """List user's notes."""
    db = _get_db()
    notes = (
        db.query(UserNote)
        .filter(UserNote.user_id == g.webapp_user_id)
        .order_by(desc(UserNote.updated_at))
        .all()
    )
    result = []
    for n in notes:
        result.append({
            "id": n.id,
            "title": n.title,
            "preview": n.content[:100],
            "labels": n.labels or [],
            "updated_at": n.updated_at.isoformat() if n.updated_at else None,
        })
    return jsonify({"notes": result})


@webapp_bp.route("/api/notes/<int:note_id>")
def api_get_note(note_id):
    """Get full note content."""
    db = _get_db()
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
        "labels": note.labels or [],
        "created_at": note.created_at.isoformat() if note.created_at else None,
        "updated_at": note.updated_at.isoformat() if note.updated_at else None,
    })


@webapp_bp.route("/api/notes/<int:note_id>", methods=["PUT"])
def api_update_note(note_id):
    """Update a note's title and/or content."""
    db = _get_db()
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
        if not title or len(title) > 100:
            return jsonify({"error": "Title must be 1-100 chars"}), 400
        note.title = title
    if "content" in data:
        content = data["content"].strip()
        if len(content) > 2000:
            return jsonify({"error": "Content too long (max 2000 chars)"}), 400
        note.content = content
    if "labels" in data:
        labels = data["labels"]
        if not isinstance(labels, list) or len(labels) > 5:
            return jsonify({"error": "Labels must be a list (max 5)"}), 400
        labels = [str(l).strip().lower() for l in labels if str(l).strip()]
        note.labels = labels
    db.commit()
    return jsonify({"ok": True, "id": note.id})


@webapp_bp.route("/api/notes", methods=["POST"])
def api_create_note():
    """Create a new note."""
    db = _get_db()
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    content = (data.get("content") or "").strip()
    labels = data.get("labels", [])

    if not title:
        return jsonify({"error": "Title is required"}), 400
    if len(title) > 100:
        return jsonify({"error": "Title too long (max 100 chars)"}), 400
    if len(content) > 2000:
        return jsonify({"error": "Content too long (max 2000 chars)"}), 400
    if not isinstance(labels, list) or len(labels) > 5:
        return jsonify({"error": "Labels must be a list (max 5)"}), 400

    # Check note count limit
    count = db.query(func.count()).select_from(UserNote).filter(
        UserNote.user_id == g.webapp_user_id
    ).scalar()
    if count >= 50:
        return jsonify({"error": "Note limit reached (max 50)"}), 400

    # Check duplicate title
    existing = db.query(UserNote).filter(
        UserNote.user_id == g.webapp_user_id, UserNote.title == title
    ).first()
    if existing:
        return jsonify({"error": "Note with this title already exists"}), 409

    labels = [str(l).strip().lower() for l in labels if str(l).strip()]
    note = UserNote(
        user_id=g.webapp_user_id, title=title, content=content, labels=labels
    )
    db.add(note)
    db.commit()
    return jsonify({"ok": True, "id": note.id}), 201


@webapp_bp.route("/api/labels")
def api_list_labels():
    """List all unique labels used by this user."""
    db = _get_db()
    notes = db.query(UserNote).filter(UserNote.user_id == g.webapp_user_id).all()
    labels = set()
    for n in notes:
        for label in (n.labels or []):
            labels.add(label)
    return jsonify({"labels": sorted(labels)})


@webapp_bp.route("/api/notes/<int:note_id>", methods=["DELETE"])
def api_delete_note(note_id):
    """Delete a note."""
    db = _get_db()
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


# ── API: Memory ──────────────────────────────────────────────────


@webapp_bp.route("/api/memory")
def api_get_memory():
    """Get user's memory facts."""
    db = _get_db()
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
        "updated_at": memory.updated_at.isoformat() if memory and memory.updated_at else None,
    })


@webapp_bp.route("/api/memory/<int:fact_index>", methods=["DELETE"])
def api_delete_memory_fact(fact_index):
    """Delete a specific memory fact by index."""
    db = _get_db()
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


@webapp_bp.route("/api/memory", methods=["DELETE"])
def api_clear_memory():
    """Clear all memory facts."""
    db = _get_db()
    memory = (
        db.query(UserMemory)
        .filter(UserMemory.user_id == g.webapp_user_id)
        .first()
    )
    if memory:
        memory.memory_text = ""
        db.commit()
    return jsonify({"ok": True})


# ── API: Settings ────────────────────────────────────────────────


# ── API: Changelog ────────────────────────────────────────────


# Path to the build-time generated changelog file.
_CHANGELOG_PATH = os.path.join(os.path.dirname(__file__), "changelog.json")


@webapp_bp.route("/api/changelog")
def api_changelog():
    """Return the build-time generated changelog (public, no auth)."""
    try:
        with open(_CHANGELOG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        data = []
    return jsonify(data)


# ── API: Settings ────────────────────────────────────────────────


@webapp_bp.route("/api/settings/timezone", methods=["POST"])
def api_set_timezone():
    """Set user's timezone."""
    import zoneinfo

    data = request.get_json(silent=True) or {}
    tz_str = data.get("timezone", "").strip()
    if not tz_str:
        return jsonify({"error": "timezone is required"}), 400
    try:
        zoneinfo.ZoneInfo(tz_str)
    except (KeyError, zoneinfo.ZoneInfoNotFoundError):
        return jsonify({"error": f"Unknown timezone: {tz_str}"}), 400

    user = g.db_user
    user.timezone = tz_str
    _get_db().commit()
    return jsonify({"ok": True, "timezone": tz_str})
