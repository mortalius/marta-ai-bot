"""Simple session-based authentication for admin dashboard."""

from functools import wraps
from flask import session, redirect, url_for, request, current_app


def login_required(f):
    """Decorator to require authentication for a route."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get("admin_logged_in"):
            return redirect(url_for("admin.login", next=request.url))
        return f(*args, **kwargs)
    return decorated_function


def check_credentials(username: str, password: str) -> bool:
    """Verify admin credentials.

    Args:
        username: Submitted username.
        password: Submitted password.

    Returns:
        True if credentials are valid.
    """
    expected_user = current_app.config["ADMIN_USERNAME"]
    expected_pass = current_app.config["ADMIN_PASSWORD"]
    return username == expected_user and password == expected_pass
