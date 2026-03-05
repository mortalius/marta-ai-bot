"""Dependency injection container for pydantic-ai agent tools."""

from dataclasses import dataclass
from typing import Any, Optional

from ..utils.config import Config


@dataclass
class BotDeps:
    """Dependencies injected into every agent tool via RunContext[BotDeps]."""

    user_id: int
    username: Optional[str]
    first_name: Optional[str]

    # Async session factory (async_sessionmaker) for batch transactions in tools
    session_factory: Any

    # Repositories (async, session-per-operation)
    memory_repo: Any
    trigger_repo: Any
    user_repo: Any
    note_repo: Any

    # Config
    config: Config

    # History manager (for persona switch flow)
    history_manager: Any

    # Memory architecture repos (optional)
    event_repo: Any = None
    narrative_repo: Any = None
    episode_repo: Any = None

    # Telegram bot + chat_id (for show_note direct send)
    bot: Any = None
    chat_id: Any = None

    # Tool approval manager
    approval_manager: Any = None

    # Runtime context
    user_timezone: Optional[str] = None
    tavily_api_key: Optional[str] = None
    web_fetch_max_length: int = 25000
    web_search_snippet_length: int = 300
