"""
Main entry point for the Telegram AI Bot.

This module initializes all components, sets up the Telegram bot with handlers,
and starts the bot with graceful shutdown handling.
"""

import asyncio
import signal
import sys
import threading
from typing import Optional

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler as TelegramMessageHandler,
    filters,
)

from .utils.config import init_config, get_config
from .utils.logger import setup_logger, get_logger
from .database.repository import (
    DatabaseManager,
    UserRepository,
    ConversationRepository,
    InsightRepository,
    InsightGenerationLogRepository,
)
from .ai.claude_client import ClaudeClient
from .ai.context_manager import ContextManager
from .ai.insight_generator import InsightGenerator
from .services.memory_service import MemoryService
from .services.insight_service import InsightService
from .services.conversation_service import ConversationService
from .tools import ToolRegistry, WeatherTool, WebSearchTool, WebFetchTool, UpdateInsightsTool, ForgetInsightTool
from .bot.commands import create_command_handler
from .bot.handlers import create_message_handler
from .bot.message_buffer import MessageBuffer

logger = get_logger(__name__)


class TelegramAIBot:
    """Main bot application class."""

    def __init__(self):
        """Initialize the bot application."""
        self.config = None
        self.db_manager = None
        self.application: Optional[Application] = None
        self.session = None
        self.message_buffer: Optional[MessageBuffer] = None
        self.shutdown_event = asyncio.Event()

    async def initialize(self):
        """Initialize all bot components."""
        # Load configuration first
        try:
            self.config = init_config()
        except Exception as e:
            print(f"Fatal: Failed to load configuration: {e}")
            raise

        # Setup logging immediately so all subsequent logs work
        setup_logger(
            level=self.config.log_level,
            log_file=self.config.log_file,
            enable_colors=True,
        )

        logger.info("=" * 50)
        logger.info("Telegram AI Bot starting up")
        logger.info("=" * 50)
        c = self.config
        logger.info(f"  telegram_bot_token: {c.telegram_bot_token[:8]}...{c.telegram_bot_token[-4:]}")
        logger.info(f"  anthropic_api_key:  {c.anthropic_api_key[:12]}...{c.anthropic_api_key[-4:]}")
        logger.info(f"  allowed_user_ids:   {c.allowed_user_ids}")
        logger.info(f"  claude_model:       {c.claude_model}")
        logger.info(f"  claude_max_tokens:  {c.claude_max_tokens}")
        logger.info(f"  claude_temperature: {c.claude_temperature}")
        logger.info(f"  database_url:       {c.database_url}")
        logger.info(f"  log_level:          {c.log_level}")
        logger.info(f"  log_file:           {c.log_file}")
        logger.info(f"  max_conversation_history: {c.max_conversation_history}")
        logger.info(f"  insight_generation_frequency: {c.insight_generation_frequency}")
        logger.info(f"  min_confidence_score: {c.min_confidence_score}")
        logger.info(f"  tavily_api_key:     {'***' + c.tavily_api_key[-4:] if c.tavily_api_key else 'not set'}")
        logger.info(f"  web_fetch_max_length: {c.web_fetch_max_length}")
        logger.info(f"  haiku_model:        {c.haiku_model}")
        logger.info(f"  message_buffer_delay_ms: {c.message_buffer_delay_ms}")
        logger.info("=" * 50)

        # Initialize database
        try:
            self.db_manager = DatabaseManager(self.config.database_url)
            self.db_manager.create_tables()
            self.db_manager.run_migrations()
            self.session = self.db_manager.get_session()
            logger.info("Database initialized successfully")
        except Exception as e:
            logger.error(f"Failed to initialize database: {e}")
            raise

        # Initialize AI client
        try:
            claude_client = ClaudeClient(self.config)
            logger.info(f"Claude AI client initialized with model: {self.config.claude_model}")
        except Exception as e:
            logger.error(f"Failed to initialize Claude client: {e}")
            raise

        # Initialize repositories
        user_repository = UserRepository(self.session)
        conversation_repository = ConversationRepository(self.session)
        insight_repository = InsightRepository(self.session)
        insight_log_repository = InsightGenerationLogRepository(self.session)
        logger.info("All repositories initialized")

        # Initialize services
        try:
            context_manager = ContextManager(
                max_context_messages=self.config.max_conversation_history
            )
            logger.info("Context manager initialized")

            memory_service = MemoryService(session=self.session)
            logger.info("Memory service initialized")

            # Create insight generator
            insight_generator = InsightGenerator(claude_client=claude_client)
            logger.info("Insight generator initialized")

            insight_service = InsightService(
                insight_generator=insight_generator,
                user_repo=user_repository,
                conversation_repo=conversation_repository,
                insight_repo=insight_repository,
                log_repo=insight_log_repository,
            )
            logger.info("Insight service initialized")

            # Initialize tool registry (after insight_service so we can wire GenerateInsightsTool)
            tool_registry = ToolRegistry()
            tool_registry.register(WeatherTool())
            if self.config.tavily_api_key:
                tool_registry.register(WebSearchTool(api_key=self.config.tavily_api_key))
            tool_registry.register(WebFetchTool(max_length=self.config.web_fetch_max_length))
            tool_registry.register(UpdateInsightsTool(
                insight_service=insight_service, claude_client=claude_client,
                haiku_model=self.config.haiku_model,
            ))
            tool_registry.register(ForgetInsightTool(
                insight_service=insight_service, claude_client=claude_client,
                haiku_model=self.config.haiku_model,
            ))
            logger.info(f"Tool registry initialized with tools: {tool_registry.get_tool_names()}")

            conversation_service = ConversationService(
                session=self.session,
                config=self.config,
                claude_client=claude_client,
                memory_service=memory_service,
                insight_service=insight_service,
                context_manager=context_manager,
                tool_registry=tool_registry,
            )
            logger.info("Conversation service initialized")
        except Exception as e:
            logger.error(f"Failed to initialize services: {e}")
            raise

        # Initialize Telegram bot application
        try:
            self.application = (
                Application.builder()
                .token(self.config.telegram_bot_token)
                .build()
            )
            logger.info("Telegram bot application created")
        except Exception as e:
            logger.error(f"Failed to create Telegram application: {e}")
            raise

        # Register command handlers
        try:
            command_handler = create_command_handler(
                conversation_service=conversation_service,
                user_repository=user_repository,
                config=self.config,
            )

            self.application.add_handler(
                CommandHandler("start", command_handler.start_command)
            )
            self.application.add_handler(
                CommandHandler("help", command_handler.help_command)
            )
            self.application.add_handler(
                CommandHandler("insights", command_handler.insights_command)
            )
            self.application.add_handler(
                CommandHandler("stats", command_handler.stats_command)
            )
            self.application.add_handler(
                CommandHandler("set_frequency", command_handler.set_frequency_command)
            )
            logger.info("Command handlers registered")
        except Exception as e:
            logger.error(f"Failed to register command handlers: {e}")
            raise

        # Register message handler with buffering
        try:
            self.message_buffer = MessageBuffer(
                delay_ms=self.config.message_buffer_delay_ms,
            )
            logger.info(
                f"Message buffer initialized (delay={self.config.message_buffer_delay_ms}ms)"
            )

            message_handler = create_message_handler(
                conversation_service=conversation_service,
                user_repository=user_repository,
                config=self.config,
                message_buffer=self.message_buffer,
            )

            self.application.add_handler(
                TelegramMessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    message_handler.handle_message,
                )
            )
            logger.info("Message handler registered")
        except Exception as e:
            logger.error(f"Failed to register message handler: {e}")
            raise

        # Register error handler
        self.application.add_error_handler(self._error_handler)
        logger.info("Error handler registered")

        # Start admin dashboard if enabled
        if self.config.admin_enabled:
            try:
                from .admin.app import create_app
                admin_app = create_app(self.config)
                admin_thread = threading.Thread(
                    target=admin_app.run,
                    kwargs={
                        "host": "0.0.0.0",
                        "port": self.config.admin_port,
                        "debug": False,
                        "use_reloader": False,
                    },
                    daemon=True,
                )
                admin_thread.start()
                logger.info(f"Admin dashboard started on port {self.config.admin_port}")
            except Exception as e:
                logger.error(f"Failed to start admin dashboard: {e}")

        logger.info("Bot initialization complete!")

    async def _error_handler(self, update: Update, context) -> None:
        """Handle errors in the bot.

        Args:
            update: Telegram update object
            context: Telegram context object
        """
        logger.error(f"Update {update} caused error: {context.error}", exc_info=context.error)

        # Notify user of error if possible
        if update and update.effective_message:
            try:
                await update.effective_message.reply_text(
                    "An unexpected error occurred. The issue has been logged. "
                    "Please try again in a moment."
                )
            except Exception as e:
                logger.error(f"Failed to send error message to user: {e}")

    async def start(self):
        """Start the bot with polling."""
        if not self.application:
            raise RuntimeError("Bot not initialized. Call initialize() first.")

        logger.info("Starting bot polling...")

        # Initialize the application
        await self.application.initialize()
        await self.application.start()

        # Start polling
        await self.application.updater.start_polling(
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=True,
        )

        logger.info("Bot is now running and polling for updates!")
        logger.info("Press Ctrl+C to stop the bot")

        # Wait for shutdown signal
        await self.shutdown_event.wait()

    async def shutdown(self):
        """Gracefully shutdown the bot."""
        logger.info("Shutting down bot...")

        try:
            # Cancel pending message buffer timers
            if self.message_buffer:
                await self.message_buffer.cancel_all()

            if self.application:
                logger.info("Stopping updater...")
                if self.application.updater and self.application.updater.running:
                    await self.application.updater.stop()

                logger.info("Stopping application...")
                await self.application.stop()
                await self.application.shutdown()

            if self.session:
                logger.info("Closing database session...")
                self.session.close()

            logger.info("Bot shutdown complete")
        except Exception as e:
            logger.error(f"Error during shutdown: {e}", exc_info=True)

    def signal_handler(self, signum, frame):
        """Handle shutdown signals.

        Args:
            signum: Signal number
            frame: Current stack frame
        """
        signal_name = signal.Signals(signum).name
        logger.info(f"Received signal {signal_name}, initiating shutdown...")
        self.shutdown_event.set()


async def main():
    """Main entry point for the bot."""
    bot = TelegramAIBot()

    # Setup signal handlers for graceful shutdown
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, bot.signal_handler)

    try:
        # Initialize and start the bot
        await bot.initialize()
        await bot.start()

    except KeyboardInterrupt:
        logger.info("Received keyboard interrupt")
    except Exception as e:
        logger.error(f"Fatal error in main: {e}", exc_info=True)
        sys.exit(1)
    finally:
        # Graceful shutdown
        await bot.shutdown()


if __name__ == "__main__":
    """Entry point when running the module directly."""
    try:
        # Run the async main function
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user")
    except Exception as e:
        logger.error(f"Unhandled exception: {e}", exc_info=True)
        sys.exit(1)
