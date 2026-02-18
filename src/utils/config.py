"""Configuration management for the Telegram AI Bot."""

import os
from typing import Optional, List
from dataclasses import dataclass
from dotenv import load_dotenv


@dataclass
class Config:
    """Application configuration."""

    # Required fields (must come first)
    telegram_bot_token: str
    anthropic_api_key: str

    # Optional Telegram settings
    allowed_user_ids: Optional[List[int]] = None

    # Claude API settings
    claude_model: str = "claude-sonnet-4-5-20250929"
    claude_max_tokens: int = 4096
    claude_temperature: float = 0.7

    # Database settings
    database_url: str = "sqlite:///telegram_bot.db"

    # Application settings
    log_level: str = "INFO"
    log_file: str = "logs/telegram_bot.log"

    # Message buffering
    message_buffer_delay_ms: int = 500

    # Tool settings
    tavily_api_key: Optional[str] = None
    web_fetch_max_length: int = 5000

    # Voice transcription (Nexara API)
    nexara_api_key: Optional[str] = None

    # Admin dashboard settings
    admin_enabled: bool = False
    admin_port: int = 8080
    admin_username: str = "admin"
    admin_password: Optional[str] = None

    # Agent settings
    agent_max_turns: int = 25
    history_max_messages: int = 100

    # Trigger scheduler settings
    trigger_scheduler_enabled: bool = True
    trigger_scheduler_interval_seconds: int = 30
    trigger_agent_max_turns: int = 5
    trigger_agent_max_budget_usd: float = 0.10
    trigger_max_per_user: int = 20
    trigger_min_cron_interval_minutes: int = 30
    trigger_daily_budget_usd: float = 2.0
    trigger_history_messages: int = 30

    # Memory settings
    memory_max_facts: int = 200

    # Notes settings
    note_max_per_user: int = 50

    # Tool approval settings
    tools_require_approval: Optional[List[str]] = None
    tool_approval_timeout: int = 60

    # Hidden persona settings
    marti_user_ids: Optional[List[int]] = None

    @classmethod
    def _parse_str_list(cls, value: str) -> Optional[List[str]]:
        """Parse a comma-separated string into a list of stripped strings."""
        value = value.strip()
        if not value:
            return None
        return [s.strip() for s in value.split(",") if s.strip()]

    @classmethod
    def _parse_int_list(cls, value: str) -> Optional[List[int]]:
        """Parse a comma-separated string of integers into a list."""
        value = value.strip()
        if not value:
            return None
        try:
            return [int(uid.strip()) for uid in value.split(",") if uid.strip()]
        except ValueError:
            return None

    @classmethod
    def from_env(cls) -> "Config":
        """Load configuration from environment variables.

        Returns:
            Config: Configuration instance populated from environment.

        Raises:
            ValueError: If required environment variables are missing.
        """
        # Load environment variables from .env file
        load_dotenv()

        telegram_token = os.getenv("TELEGRAM_BOT_TOKEN")
        if not telegram_token:
            raise ValueError("TELEGRAM_BOT_TOKEN environment variable is required")

        # Support both ANTHROPIC_API_KEY (preferred) and CLAUDE_API_KEY (legacy)
        claude_key = os.getenv("ANTHROPIC_API_KEY") or os.getenv("CLAUDE_API_KEY")
        if not claude_key:
            raise ValueError("ANTHROPIC_API_KEY environment variable is required")

        # Parse allowed user IDs
        allowed_ids = None
        allowed_ids_str = os.getenv("ALLOWED_USER_IDS", "")
        if allowed_ids_str.strip():
            try:
                allowed_ids = [int(uid.strip()) for uid in allowed_ids_str.split(",") if uid.strip()]
            except ValueError as e:
                raise ValueError(f"Invalid ALLOWED_USER_IDS format: {e}")

        return cls(
            telegram_bot_token=telegram_token,
            anthropic_api_key=claude_key,
            allowed_user_ids=allowed_ids,
            # Support both ANTHROPIC_* (preferred) and CLAUDE_* (legacy) prefixes
            claude_model=os.getenv("ANTHROPIC_MODEL") or os.getenv("CLAUDE_MODEL", "claude-sonnet-4-5-20250929"),
            claude_max_tokens=int(os.getenv("ANTHROPIC_MAX_TOKENS") or os.getenv("CLAUDE_MAX_TOKENS", "4096")),
            claude_temperature=float(os.getenv("ANTHROPIC_TEMPERATURE") or os.getenv("CLAUDE_TEMPERATURE", "0.7")),
            database_url=os.getenv("DATABASE_URL") or f"sqlite:///{os.getenv('DATABASE_PATH', 'data/bot_database.db')}",
            log_level=os.getenv("LOG_LEVEL", "INFO"),
            log_file=os.getenv("LOG_FILE", "logs/telegram_bot.log"),
            tavily_api_key=os.getenv("TAVILY_API_KEY"),
            nexara_api_key=os.getenv("NEXARA_API_KEY"),
            web_fetch_max_length=int(os.getenv("WEB_FETCH_MAX_LENGTH", "5000")),
            message_buffer_delay_ms=int(os.getenv("MESSAGE_BUFFER_DELAY_MS", "500")),
            admin_enabled=os.getenv("ADMIN_ENABLED", "false").lower() in ("true", "1", "yes"),
            admin_port=int(os.getenv("ADMIN_PORT", "8080")),
            admin_username=os.getenv("ADMIN_USERNAME", "admin"),
            admin_password=os.getenv("ADMIN_PASSWORD"),
            agent_max_turns=int(os.getenv("AGENT_MAX_TURNS", "25")),
            history_max_messages=int(os.getenv("HISTORY_MAX_MESSAGES", "100")),
            trigger_scheduler_enabled=os.getenv("TRIGGER_SCHEDULER_ENABLED", "true").lower() in ("true", "1", "yes"),
            trigger_scheduler_interval_seconds=int(os.getenv("TRIGGER_SCHEDULER_INTERVAL_SECONDS", "30")),
            trigger_agent_max_turns=int(os.getenv("TRIGGER_AGENT_MAX_TURNS", "5")),
            trigger_agent_max_budget_usd=float(os.getenv("TRIGGER_AGENT_MAX_BUDGET_USD", "0.10")),
            trigger_max_per_user=int(os.getenv("TRIGGER_MAX_PER_USER", "20")),
            trigger_min_cron_interval_minutes=int(os.getenv("TRIGGER_MIN_CRON_INTERVAL_MINUTES", "30")),
            trigger_daily_budget_usd=float(os.getenv("TRIGGER_DAILY_BUDGET_USD", "2.0")),
            trigger_history_messages=int(os.getenv("TRIGGER_HISTORY_MESSAGES", "30")),
            memory_max_facts=int(os.getenv("MEMORY_MAX_FACTS", "200")),
            note_max_per_user=int(os.getenv("NOTE_MAX_PER_USER", "50")),
            tools_require_approval=cls._parse_str_list(os.getenv("TOOLS_REQUIRE_APPROVAL", "")),
            tool_approval_timeout=int(os.getenv("TOOL_APPROVAL_TIMEOUT", "60")),
            marti_user_ids=cls._parse_int_list(os.getenv("MARTI_USER_IDS", "")),
        )

    def validate(self) -> None:
        """Validate configuration values.

        Raises:
            ValueError: If configuration values are invalid.
        """
        if not self.telegram_bot_token:
            raise ValueError("Telegram bot token cannot be empty")

        if not self.anthropic_api_key:
            raise ValueError("Anthropic API key cannot be empty")

        if self.claude_max_tokens <= 0:
            raise ValueError("Claude max tokens must be positive")

        if not 0.0 <= self.claude_temperature <= 1.0:
            raise ValueError("Claude temperature must be between 0.0 and 1.0")

        if self.message_buffer_delay_ms < 0:
            raise ValueError("Message buffer delay must be >= 0 (0 disables buffering)")

        valid_log_levels = ["TRACE", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
        if self.log_level.upper() not in valid_log_levels:
            raise ValueError(f"Log level must be one of {valid_log_levels}")

        if self.history_max_messages < 10:
            raise ValueError("HISTORY_MAX_MESSAGES must be >= 10")


# Global configuration instance
_config: Optional[Config] = None


def get_config() -> Config:
    """Get the global configuration instance.

    Returns:
        Config: The global configuration instance.

    Raises:
        RuntimeError: If configuration has not been initialized.
    """
    global _config
    if _config is None:
        raise RuntimeError("Configuration not initialized. Call init_config() first.")
    return _config


def init_config() -> Config:
    """Initialize the global configuration from environment variables.

    Returns:
        Config: The initialized configuration instance.
    """
    global _config
    _config = Config.from_env()
    _config.validate()
    return _config


def reset_config() -> None:
    """Reset the global configuration (mainly for testing)."""
    global _config
    _config = None
