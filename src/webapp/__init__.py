"""Telegram Mini App (WebApp) -- web UI for bot management."""

import secrets
from flask import Flask
from ..utils.config import Config


def create_webapp_app(config: Config, sync_session_factory=None, bot=None, event_loop=None, agent_service=None) -> Flask:
    """Create a standalone Flask app for the Mini App (separate from admin).

    Used when WEBAPP_PORT is set, so the Mini App runs on its own port.

    Args:
        config: Application configuration.
        sync_session_factory: SQLAlchemy sync sessionmaker for PG access.
        bot: Telegram Bot instance (for menu button updates).
        event_loop: asyncio event loop (for running async calls from Flask threads).
        agent_service: AgentService instance (for persona switch context preservation).

    Returns:
        Configured Flask application with webapp routes only.
    """
    app = Flask(__name__, template_folder="templates")
    app.secret_key = secrets.token_hex(32)

    if sync_session_factory is not None:
        app.config["DB_SESSION_FACTORY"] = sync_session_factory

    app.config["TELEGRAM_BOT_TOKEN"] = config.telegram_bot_token
    app.config["WEBAPP_URL"] = config.webapp_url
    app.config["TELEGRAM_BOT"] = bot
    app.config["EVENT_LOOP"] = event_loop
    app.config["AGENT_SERVICE"] = agent_service

    from .routes import webapp_bp
    app.register_blueprint(webapp_bp, url_prefix="/webapp")

    return app
