"""Flask admin dashboard application factory."""

import secrets
from flask import Flask
from ..utils.config import Config


def create_app(config: Config, sync_session_factory=None, history_manager=None,
               bot=None, event_loop=None, agent_service=None) -> Flask:
    """Create and configure the Flask admin application.

    Args:
        config: Application configuration instance.
        sync_session_factory: SQLAlchemy sync sessionmaker for PG access.
            Created once via create_sync_db() and stored as singleton.
        history_manager: Optional HistoryManager for cache invalidation on history reset.
        bot: Telegram Bot instance (for menu button updates when webapp is embedded).
        event_loop: asyncio event loop (for running async calls from Flask threads).
        agent_service: AgentService instance (for persona switch context preservation).

    Returns:
        Configured Flask application.
    """
    app = Flask(__name__, template_folder="templates")

    # Configure secret key for sessions
    app.secret_key = secrets.token_hex(32)

    # Store sync session factory (singleton — NOT per-request engine creation)
    if sync_session_factory is not None:
        app.config["DB_SESSION_FACTORY"] = sync_session_factory

    app.config["ADMIN_USERNAME"] = config.admin_username
    app.config["ADMIN_PASSWORD"] = config.admin_password or secrets.token_urlsafe(16)

    app.config["TELEGRAM_BOT_TOKEN"] = config.telegram_bot_token

    app.config["REFLECTION_INTERVAL"] = config.memory_reflection_interval_messages
    app.config["REFLECTION_MAX_MESSAGES"] = config.memory_reflection_max_conversation_messages
    app.config["MEMORY_MAX_FACTS"] = config.memory_max_facts
    app.config["EPISODIC_MAX_IN_PROMPT"] = config.memory_episodic_max_in_prompt
    app.config["HISTORY_MAX_MESSAGES"] = config.history_max_messages
    app.config["CONSOLIDATION_ENABLED"] = config.memory_consolidation_enabled
    app.config["CONSOLIDATION_INTERVAL_HOURS"] = config.memory_consolidation_interval_hours
    app.config["CONSOLIDATION_EPISODE_AGE_DAYS"] = config.memory_consolidation_episode_age_days
    app.config["OPENROUTER_SUMMARY_MODEL"] = config.openrouter_summary_model
    app.config["OPENROUTER_MODEL"] = config.openrouter_model

    if history_manager is not None:
        app.config["HISTORY_MANAGER"] = history_manager

    if not config.admin_password:
        print(f"[Admin] Generated random password: {app.config['ADMIN_PASSWORD']}")

    # Register routes
    from .routes import admin_bp
    app.register_blueprint(admin_bp)

    # Store bot + event loop for async calls from Flask threads (approve welcome, etc.)
    if bot is not None:
        app.config["TELEGRAM_BOT"] = bot
    if event_loop is not None:
        app.config["EVENT_LOOP"] = event_loop

    # Register WebApp routes (only if webapp doesn't have its own port)
    if not config.webapp_port:
        app.config["WEBAPP_URL"] = config.webapp_url
        app.config["AGENT_SERVICE"] = agent_service
        from ..webapp.routes import webapp_bp
        app.register_blueprint(webapp_bp, url_prefix="/webapp")

    return app
