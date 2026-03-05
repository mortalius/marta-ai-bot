"""Admin dashboard route handlers."""

from datetime import datetime
from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    current_app,
)
from sqlalchemy import func, desc

from ..database.models import (
    User, Conversation, UserMemory, UserNote, ScheduledTrigger,
    UserNarrative, UserEpisode,
)
from ..services.reflection_service import REFLECTION_PROMPT
from ..services.consolidation_service import CONSOLIDATION_PROMPT
from .auth import login_required, check_credentials

# Cross-references: canonical prompt sources
#   REFLECTION_PROMPT  ← src/services/reflection_service.py:18
#   CONSOLIDATION_PROMPT ← src/services/consolidation_service.py:18
#   _SUMMARY_PROMPT    ← src/services/agent_service.py:253  (duplicated to avoid heavy import)
#   _*_INJECTION        ← src/ai/prompts.py:164-193  build_system_prompt()

_SUMMARY_PROMPT = (
    "Summarize this conversation in 2-3 sentences in the same language "
    "the conversation is in. Focus on key topics, decisions, and important context."
)

_NARRATIVE_INJECTION = (
    '<narrative>\n'
    'Summary of your recent conversation with this user:\n'
    '{narrative_text}\n'
    "Use this context naturally — don't reference it explicitly.\n"
    '</narrative>'
)

_EPISODES_INJECTION = (
    '<episodes>\n'
    "Significant moments from this user's life (recent history):\n"
    '{episode_lines}\n'
    'Refer to these naturally when relevant — show that you remember.\n'
    '</episodes>'
)

_MEMORY_INJECTION = (
    '<memory>\n'
    '{memory_text}\n'
    'Use these facts naturally to personalize your response.\n'
    '</memory>'
)

admin_bp = Blueprint("admin", __name__)

# Rate limiting: track login attempts
_login_attempts = {}
_MAX_ATTEMPTS = 5
_LOCKOUT_SECONDS = 300


def _get_db_session():
    """Get a database session from the singleton factory."""
    return current_app.config["DB_SESSION_FACTORY"]()


def _send_welcome_message(user_id: int, first_name: str | None) -> None:
    """Send a welcome message to a newly approved user via Telegram bot."""
    import asyncio

    bot = current_app.config.get("TELEGRAM_BOT")
    loop = current_app.config.get("EVENT_LOOP")
    if not bot or not loop:
        return

    name = first_name or "друг"
    text = (
        f"Привет, {name}! 🎉\n\n"
        "Доступ открыт — можешь начинать общаться!\n\n"
        "Кстати, загляни в мини-приложение — "
        "нажми кнопку ✨ слева от поля ввода. "
        "Там календарь, заметки и другие полезные штуки."
    )

    try:
        future = asyncio.run_coroutine_threadsafe(
            bot.send_message(chat_id=user_id, text=text),
            loop,
        )
        future.result(timeout=10)
    except Exception:
        # User may have blocked the bot or chat doesn't exist yet
        pass


@admin_bp.route("/")
@login_required
def index():
    """Redirect to users list."""
    return redirect(url_for("admin.users_list"))


@admin_bp.route("/login", methods=["GET", "POST"])
def login():
    """Admin login page."""
    if request.method == "POST":
        ip = request.remote_addr
        now = datetime.utcnow().timestamp()

        # Rate limiting
        attempts = _login_attempts.get(ip, [])
        # Clean old attempts
        attempts = [t for t in attempts if now - t < _LOCKOUT_SECONDS]
        if len(attempts) >= _MAX_ATTEMPTS:
            flash("Too many login attempts. Please try again later.", "danger")
            return render_template("login.html"), 429

        username = request.form.get("username", "")
        password = request.form.get("password", "")

        if check_credentials(username, password):
            session["admin_logged_in"] = True
            _login_attempts.pop(ip, None)
            next_url = request.args.get("next", url_for("admin.index"))
            return redirect(next_url)
        else:
            attempts.append(now)
            _login_attempts[ip] = attempts
            flash("Invalid credentials.", "danger")

    return render_template("login.html")


@admin_bp.route("/logout")
def logout():
    """Admin logout."""
    session.clear()
    flash("Logged out successfully.", "info")
    return redirect(url_for("admin.login"))


@admin_bp.route("/users")
@login_required
def users_list():
    """List all users with filtering."""
    db = _get_db_session()
    try:
        status_filter = request.args.get("status", "all")
        search_query = request.args.get("q", "").strip()

        query = db.query(User)

        # Apply status filter
        if status_filter == "approved":
            query = query.filter(User.is_approved == True, User.is_blocked == False)
        elif status_filter == "pending":
            query = query.filter(User.is_approved == False, User.is_blocked == False)
        elif status_filter == "blocked":
            query = query.filter(User.is_blocked == True)

        # Apply search
        if search_query:
            query = query.filter(
                (User.username.ilike(f"%{search_query}%"))
                | (User.first_name.ilike(f"%{search_query}%"))
                | (User.last_name.ilike(f"%{search_query}%"))
                | (User.user_id == int(search_query) if search_query.isdigit() else False)
            )

        users = query.order_by(desc(User.last_message_timestamp)).all()

        # Count by status
        total = db.query(func.count(User.user_id)).scalar()
        approved_count = db.query(func.count(User.user_id)).filter(
            User.is_approved == True, User.is_blocked == False
        ).scalar()
        pending_count = db.query(func.count(User.user_id)).filter(
            User.is_approved == False, User.is_blocked == False
        ).scalar()
        blocked_count = db.query(func.count(User.user_id)).filter(
            User.is_blocked == True
        ).scalar()

        return render_template(
            "users.html",
            users=users,
            status_filter=status_filter,
            search_query=search_query,
            total=total,
            approved_count=approved_count,
            pending_count=pending_count,
            blocked_count=blocked_count,
        )
    finally:
        db.close()


@admin_bp.route("/users/<int:user_id>")
@login_required
def user_detail(user_id):
    """User detail view."""
    db = _get_db_session()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        if not user:
            flash("User not found.", "danger")
            return redirect(url_for("admin.users_list"))

        # Get user statistics
        message_count = (
            db.query(func.count(Conversation.id))
            .filter(Conversation.user_id == user_id)
            .scalar()
        )

        # Get user memory (new system)
        user_memory = (
            db.query(UserMemory)
            .filter(UserMemory.user_id == user_id)
            .first()
        )
        memory_text = user_memory.memory_text if user_memory else ""
        memory_facts = [l for l in memory_text.split("\n") if l.strip()] if memory_text else []

        # Get notes count
        notes_count = (
            db.query(func.count(UserNote.id))
            .filter(UserNote.user_id == user_id)
            .scalar()
        )

        # Get user triggers
        triggers = (
            db.query(ScheduledTrigger)
            .filter(ScheduledTrigger.user_id == user_id)
            .order_by(desc(ScheduledTrigger.updated_at))
            .all()
        )

        # Get narrative memory
        narrative = (
            db.query(UserNarrative)
            .filter(UserNarrative.user_id == user_id)
            .first()
        )

        # Get episodic memory
        episodes = (
            db.query(UserEpisode)
            .filter(UserEpisode.user_id == user_id)
            .order_by(desc(UserEpisode.event_date))
            .all()
        )
        episodes_count = len(episodes)

        # Reflection status
        reflection_interval = current_app.config.get("REFLECTION_INTERVAL", 80)
        last_reflection_msg_count = narrative.message_count_at_update if narrative else 0
        msgs_since_reflection = user.total_messages - last_reflection_msg_count
        msgs_until_reflection = max(0, reflection_interval - msgs_since_reflection)

        # Prompts for display in Memory Architecture section
        prompts = {
            "reflection": REFLECTION_PROMPT.rstrip(),
            "consolidation": CONSOLIDATION_PROMPT.rstrip(),
            "summary": _SUMMARY_PROMPT,
            "narrative_injection": _NARRATIVE_INJECTION,
            "episodes_injection": _EPISODES_INJECTION,
            "memory_injection": _MEMORY_INJECTION,
        }

        memory_max_facts = current_app.config.get("MEMORY_MAX_FACTS", 200)

        # Config values for Memory Architecture display
        memory_config = {
            "history_max_messages": current_app.config.get("HISTORY_MAX_MESSAGES", 50),
            "reflection_interval": reflection_interval,
            "reflection_max_messages": current_app.config.get("REFLECTION_MAX_MESSAGES", 100),
            "episodic_max_in_prompt": current_app.config.get("EPISODIC_MAX_IN_PROMPT", 20),
            "memory_max_facts": memory_max_facts,
            "consolidation_enabled": current_app.config.get("CONSOLIDATION_ENABLED", True),
            "consolidation_interval_hours": current_app.config.get("CONSOLIDATION_INTERVAL_HOURS", 24),
            "consolidation_episode_age_days": current_app.config.get("CONSOLIDATION_EPISODE_AGE_DAYS", 90),
        }

        return render_template(
            "user_detail.html",
            user=user,
            message_count=message_count,
            memory_text=memory_text,
            memory_facts_count=len(memory_facts),
            memory_max_facts=memory_max_facts,
            memory_updated_at=user_memory.updated_at if user_memory else None,
            notes_count=notes_count,
            triggers=triggers,
            narrative=narrative,
            episodes=episodes,
            episodes_count=episodes_count,
            reflection_interval=reflection_interval,
            msgs_since_reflection=msgs_since_reflection,
            msgs_until_reflection=msgs_until_reflection,
            prompts=prompts,
            memory_config=memory_config,
        )
    finally:
        db.close()


@admin_bp.route("/users/<int:user_id>/approve", methods=["POST"])
@login_required
def approve_user(user_id):
    """Approve a user and send a welcome message via Telegram."""
    db = _get_db_session()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        if user:
            was_approved = user.is_approved
            user.is_approved = True
            db.commit()
            flash(f"User {user_id} approved.", "success")

            # Send welcome message if this is the first approval
            if not was_approved:
                _send_welcome_message(user_id, user.first_name)
        else:
            flash("User not found.", "danger")
    finally:
        db.close()
    return redirect(request.referrer or url_for("admin.users_list"))


@admin_bp.route("/users/<int:user_id>/block", methods=["POST"])
@login_required
def block_user(user_id):
    """Block a user."""
    db = _get_db_session()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        if user:
            user.is_blocked = True
            db.commit()
            flash(f"User {user_id} blocked.", "warning")
        else:
            flash("User not found.", "danger")
    finally:
        db.close()
    return redirect(request.referrer or url_for("admin.users_list"))


@admin_bp.route("/users/<int:user_id>/unblock", methods=["POST"])
@login_required
def unblock_user(user_id):
    """Unblock a user."""
    db = _get_db_session()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        if user:
            user.is_blocked = False
            db.commit()
            flash(f"User {user_id} unblocked.", "success")
        else:
            flash("User not found.", "danger")
    finally:
        db.close()
    return redirect(request.referrer or url_for("admin.users_list"))


@admin_bp.route("/users/<int:user_id>/memory/delete-fact", methods=["POST"])
@login_required
def delete_memory_fact(user_id):
    """Delete a single fact (line) from user memory."""
    db = _get_db_session()
    try:
        fact_index = request.form.get("fact_index", type=int)
        if fact_index is None:
            flash("Invalid fact index.", "danger")
            return redirect(url_for("admin.user_detail", user_id=user_id))

        user_memory = (
            db.query(UserMemory)
            .filter(UserMemory.user_id == user_id)
            .first()
        )
        if not user_memory or not user_memory.memory_text:
            flash("No memory found.", "danger")
            return redirect(url_for("admin.user_detail", user_id=user_id))

        lines = user_memory.memory_text.split("\n")
        # Build list of non-empty line indices for mapping
        non_empty_indices = [i for i, l in enumerate(lines) if l.strip()]
        if fact_index < 0 or fact_index >= len(non_empty_indices):
            flash("Fact not found.", "danger")
            return redirect(url_for("admin.user_detail", user_id=user_id))

        # Remove the line at the actual index
        del lines[non_empty_indices[fact_index]]
        user_memory.memory_text = "\n".join(lines)
        db.commit()
        flash("Memory fact deleted.", "success")
    finally:
        db.close()
    return redirect(url_for("admin.user_detail", user_id=user_id))


@admin_bp.route("/users/<int:user_id>/reset-history", methods=["POST"])
@login_required
def reset_history(user_id):
    """Delete all conversation history and agent message history for a user."""
    hm = current_app.config.get("HISTORY_MANAGER")
    if hm:
        hm.full_reset(user_id)
        flash(f"History reset for user {user_id}.", "success")
    else:
        flash("History manager not available.", "danger")
    return redirect(url_for("admin.user_detail", user_id=user_id))


@admin_bp.route("/users/<int:user_id>/delete", methods=["POST"])
@login_required
def delete_user(user_id):
    """Delete a user and all related data."""
    db = _get_db_session()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        if user:
            db.delete(user)
            db.commit()
            flash(f"User {user_id} deleted.", "success")
        else:
            flash("User not found.", "danger")
    finally:
        db.close()
    return redirect(url_for("admin.users_list"))
