"""Flask admin dashboard application factory."""

import secrets
from flask import Flask
from ..utils.config import Config


def create_app(config: Config) -> Flask:
    """Create and configure the Flask admin application.

    Args:
        config: Application configuration instance.

    Returns:
        Configured Flask application.
    """
    app = Flask(__name__, template_folder="templates")

    # Configure secret key for sessions
    app.secret_key = secrets.token_hex(32)

    # Store config and DB URL for use in routes
    app.config["DATABASE_URL"] = config.database_url
    app.config["ADMIN_USERNAME"] = config.admin_username
    app.config["ADMIN_PASSWORD"] = config.admin_password or secrets.token_urlsafe(16)

    if not config.admin_password:
        print(f"[Admin] Generated random password: {app.config['ADMIN_PASSWORD']}")

    # Register routes
    from .routes import admin_bp
    app.register_blueprint(admin_bp)

    return app
