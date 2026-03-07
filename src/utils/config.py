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
    openrouter_api_key: str
    openrouter_model: str

    # OpenRouter settings (optional)
    openrouter_summary_model: Optional[str] = None
    openrouter_default_temperature: float = 0.7
    openrouter_reasoning_effort: str = "medium"

    # Database settings
    database_url: str = "postgresql+asyncpg://marta:password@localhost:5432/marta"
    admin_database_url: str = "postgresql+psycopg2://marta:password@localhost:5432/marta"

    # Application settings
    log_level: str = "INFO"
    log_file: str = "logs/telegram_bot.log"

    # Message buffering
    message_buffer_delay_ms: int = 500

    # Tool settings
    tavily_api_key: Optional[str] = None
    web_fetch_max_length: int = 25000
    web_search_snippet_length: int = 300

    # Admin dashboard settings
    admin_enabled: bool = False
    admin_port: int = 8080
    admin_username: str = "admin"
    admin_password: Optional[str] = None

    # Telegram Mini App (WebApp)
    webapp_url: Optional[str] = None
    webapp_host: str = "0.0.0.0"
    webapp_port: Optional[int] = None

    # Agent settings
    agent_max_turns: int = 25
    history_max_messages: int = 100

    # Trigger scheduler settings
    trigger_scheduler_enabled: bool = True
    trigger_scheduler_interval_seconds: int = 30
    trigger_agent_max_turns: int = 10
    trigger_agent_max_budget_usd: float = 0.10
    trigger_max_per_user: int = 20
    trigger_min_cron_interval_minutes: int = 5
    trigger_daily_budget_usd: float = 2.0
    trigger_history_messages: int = 30

    # Memory settings
    memory_max_facts: int = 200

    # Memory: Reflection settings (Narrative + Episodic memory generation)
    memory_reflection_interval_messages: int = 80
    memory_reflection_max_conversation_messages: int = 100
    memory_episodic_max_in_prompt: int = 20

    # Memory: Consolidation settings (Episodic → Semantic)
    memory_consolidation_enabled: bool = True
    memory_consolidation_interval_hours: int = 24
    memory_consolidation_episode_age_days: int = 90

    # Notes settings
    note_max_per_user: int = 50
    note_max_content_length: int = 2000
    note_max_title_length: int = 100
    note_max_labels_per_note: int = 5
    note_max_labels_per_user: int = 20

    # Voice transcription
    voice_transcription_prompt: str = "Transcribe this audio exactly as spoken. The primary language is Russian, but the speaker may mix in English words or phrases. Output only the transcription text, nothing else."

    # Streaming settings
    streaming_enabled: bool = False

    # Tool approval settings
    tools_require_approval: Optional[List[str]] = None
    tool_approval_timeout: int = 60

    @classmethod
    def _parse_str_list(cls, value: str) -> Optional[List[str]]:
        """Parse a comma-separated string into a list of stripped strings."""
        value = value.strip()
        if not value:
            return None
        return [s.strip() for s in value.split(",") if s.strip()]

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

        openrouter_key = os.getenv("OPENROUTER_API_KEY")
        if not openrouter_key:
            raise ValueError("OPENROUTER_API_KEY environment variable is required")

        openrouter_model = os.getenv("OPENROUTER_MODEL")
        if not openrouter_model:
            raise ValueError("OPENROUTER_MODEL environment variable is required")

        return cls(
            telegram_bot_token=telegram_token,
            openrouter_api_key=openrouter_key,
            openrouter_model=openrouter_model,
            openrouter_summary_model=os.getenv("OPENROUTER_SUMMARY_MODEL"),
            openrouter_default_temperature=float(os.getenv("OPENROUTER_DEFAULT_TEMPERATURE", "0.7")),
            openrouter_reasoning_effort=os.getenv("OPENROUTER_REASONING_EFFORT", "medium").lower(),
            database_url=os.getenv("DATABASE_URL", "postgresql+asyncpg://marta:password@localhost:5432/marta"),
            admin_database_url=os.getenv("ADMIN_DATABASE_URL", "postgresql+psycopg2://marta:password@localhost:5432/marta"),
            log_level=os.getenv("LOG_LEVEL", "INFO"),
            log_file=os.getenv("LOG_FILE", "logs/telegram_bot.log"),
            tavily_api_key=os.getenv("TAVILY_API_KEY"),
            web_fetch_max_length=int(os.getenv("WEB_FETCH_MAX_LENGTH", "25000")),
            web_search_snippet_length=int(os.getenv("WEB_SEARCH_SNIPPET_LENGTH", "300")),
            message_buffer_delay_ms=int(os.getenv("MESSAGE_BUFFER_DELAY_MS", "500")),
            admin_enabled=os.getenv("ADMIN_ENABLED", "false").lower() in ("true", "1", "yes"),
            admin_port=int(os.getenv("ADMIN_PORT", "8080")),
            admin_username=os.getenv("ADMIN_USERNAME", "admin"),
            admin_password=os.getenv("ADMIN_PASSWORD"),
            webapp_url=os.getenv("WEBAPP_URL"),
            webapp_host=os.getenv("WEBAPP_HOST", "0.0.0.0"),
            webapp_port=int(os.getenv("WEBAPP_PORT")) if os.getenv("WEBAPP_PORT") else None,
            agent_max_turns=int(os.getenv("AGENT_MAX_TURNS", "25")),
            history_max_messages=int(os.getenv("HISTORY_MAX_MESSAGES", "100")),
            trigger_scheduler_enabled=os.getenv("TRIGGER_SCHEDULER_ENABLED", "true").lower() in ("true", "1", "yes"),
            trigger_scheduler_interval_seconds=int(os.getenv("TRIGGER_SCHEDULER_INTERVAL_SECONDS", "30")),
            trigger_agent_max_turns=int(os.getenv("TRIGGER_AGENT_MAX_TURNS", "10")),
            trigger_agent_max_budget_usd=float(os.getenv("TRIGGER_AGENT_MAX_BUDGET_USD", "0.10")),
            trigger_max_per_user=int(os.getenv("TRIGGER_MAX_PER_USER", "20")),
            trigger_min_cron_interval_minutes=int(os.getenv("TRIGGER_MIN_CRON_INTERVAL_MINUTES", "5")),
            trigger_daily_budget_usd=float(os.getenv("TRIGGER_DAILY_BUDGET_USD", "2.0")),
            trigger_history_messages=int(os.getenv("TRIGGER_HISTORY_MESSAGES", "30")),
            memory_max_facts=int(os.getenv("MEMORY_MAX_FACTS", "200")),
            memory_reflection_interval_messages=int(os.getenv("MEMORY_REFLECTION_INTERVAL_MESSAGES", "80")),
            memory_reflection_max_conversation_messages=int(os.getenv("MEMORY_REFLECTION_MAX_CONVERSATION_MESSAGES", "100")),
            memory_episodic_max_in_prompt=int(os.getenv("MEMORY_EPISODIC_MAX_IN_PROMPT", "20")),
            memory_consolidation_enabled=os.getenv("MEMORY_CONSOLIDATION_ENABLED", "true").lower() in ("true", "1", "yes"),
            memory_consolidation_interval_hours=int(os.getenv("MEMORY_CONSOLIDATION_INTERVAL_HOURS", "24")),
            memory_consolidation_episode_age_days=int(os.getenv("MEMORY_CONSOLIDATION_EPISODE_AGE_DAYS", "90")),
            note_max_per_user=int(os.getenv("NOTE_MAX_PER_USER", "50")),
            note_max_content_length=int(os.getenv("NOTE_MAX_CONTENT_LENGTH", "2000")),
            note_max_title_length=int(os.getenv("NOTE_MAX_TITLE_LENGTH", "100")),
            note_max_labels_per_note=int(os.getenv("NOTE_MAX_LABELS_PER_NOTE", "5")),
            note_max_labels_per_user=int(os.getenv("NOTE_MAX_LABELS_PER_USER", "30")),
            voice_transcription_prompt=os.getenv("VOICE_TRANSCRIPTION_PROMPT", cls.voice_transcription_prompt),
            streaming_enabled=os.getenv("STREAMING_ENABLED", "false").lower() in ("true", "1", "yes"),
            tools_require_approval=cls._parse_str_list(os.getenv("TOOLS_REQUIRE_APPROVAL", "")),
            tool_approval_timeout=int(os.getenv("TOOL_APPROVAL_TIMEOUT", "60")),
        )

    def validate(self) -> None:
        """Validate configuration values.

        Raises:
            ValueError: If configuration values are invalid.
        """
        if not self.telegram_bot_token:
            raise ValueError("Telegram bot token cannot be empty")

        if not self.openrouter_api_key:
            raise ValueError("OpenRouter API key cannot be empty")

        if not self.openrouter_model:
            raise ValueError("OpenRouter model cannot be empty")

        if not 0.0 <= self.openrouter_default_temperature <= 2.0:
            raise ValueError("OpenRouter default temperature must be between 0.0 and 2.0")

        if self.message_buffer_delay_ms < 0:
            raise ValueError("Message buffer delay must be >= 0 (0 disables buffering)")

        valid_log_levels = ["TRACE", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
        if self.log_level.upper() not in valid_log_levels:
            raise ValueError(f"Log level must be one of {valid_log_levels}")

        valid_reasoning_efforts = ["none", "minimal", "low", "medium", "high", "xhigh"]
        if self.openrouter_reasoning_effort not in valid_reasoning_efforts:
            raise ValueError(f"OPENROUTER_REASONING_EFFORT must be one of {valid_reasoning_efforts}")

        if self.history_max_messages < 10:
            raise ValueError("HISTORY_MAX_MESSAGES must be >= 10")

        if self.memory_reflection_max_conversation_messages < self.memory_reflection_interval_messages:
            raise ValueError(
                "MEMORY_REFLECTION_MAX_CONVERSATION_MESSAGES must be >= MEMORY_REFLECTION_INTERVAL_MESSAGES "
                f"(got {self.memory_reflection_max_conversation_messages} < {self.memory_reflection_interval_messages})"
            )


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
