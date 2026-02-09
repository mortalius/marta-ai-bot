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
from sqlalchemy import create_engine, func, desc
from sqlalchemy.orm import sessionmaker

from ..database.models import User, Conversation, Insight
from ..utils.config import get_config
from .auth import login_required, check_credentials

admin_bp = Blueprint("admin", __name__)

# Rate limiting: track login attempts
_login_attempts = {}
_MAX_ATTEMPTS = 5
_LOCKOUT_SECONDS = 300


def _get_db_session():
    """Create a new database session for the admin panel."""
    engine = create_engine(current_app.config["DATABASE_URL"], echo=False)
    Session = sessionmaker(bind=engine)
    return Session()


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

        insight_count = (
            db.query(func.count(Insight.id))
            .filter(Insight.user_id == user_id, Insight.is_active == True)
            .scalar()
        )

        # Get insights grouped by category
        insights = (
            db.query(Insight)
            .filter(Insight.user_id == user_id, Insight.is_active == True)
            .order_by(Insight.category, desc(Insight.confidence_score))
            .all()
        )

        insights_by_category = {}
        for insight in insights:
            if insight.category not in insights_by_category:
                insights_by_category[insight.category] = []
            insights_by_category[insight.category].append(insight)

        try:
            config = get_config()
            default_freq = config.insight_generation_frequency
        except RuntimeError:
            default_freq = 10
        effective_frequency = (
            user.insight_generation_frequency
            if user.insight_generation_frequency is not None
            else default_freq
        )

        return render_template(
            "user_detail.html",
            user=user,
            message_count=message_count,
            insight_count=insight_count,
            insights_by_category=insights_by_category,
            effective_frequency=effective_frequency,
        )
    finally:
        db.close()


@admin_bp.route("/users/<int:user_id>/approve", methods=["POST"])
@login_required
def approve_user(user_id):
    """Approve a user."""
    db = _get_db_session()
    try:
        user = db.query(User).filter(User.user_id == user_id).first()
        if user:
            user.is_approved = True
            db.commit()
            flash(f"User {user_id} approved.", "success")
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
            user.is_active = False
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
            user.is_active = True
            db.commit()
            flash(f"User {user_id} unblocked.", "success")
        else:
            flash("User not found.", "danger")
    finally:
        db.close()
    return redirect(request.referrer or url_for("admin.users_list"))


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
