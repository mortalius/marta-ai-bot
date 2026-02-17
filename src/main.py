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

from telegram import BotCommand, BotCommandScopeAllPrivateChats, Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler as TelegramMessageHandler,
    filters,
)

from .utils.config import init_config
from .utils.logger import setup_logger, get_logger
from .database.repository import (
    DatabaseManager,
    UserRepository,
    ConversationRepository,
    UserMemoryRepository,
    TriggerRepository,
    NoteRepository,
)
from .services.session_manager import SessionManager
from .services.agent_service import AgentService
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
        logger.info(f"  tavily_api_key:     {'***' + c.tavily_api_key[-4:] if c.tavily_api_key else 'not set'}")
        logger.info(f"  nexara_api_key:     {'***' + c.nexara_api_key[-4:] if c.nexara_api_key else 'not set (voice disabled)'}")
        logger.info(f"  web_fetch_max_length: {c.web_fetch_max_length}")
        logger.info(f"  message_buffer_delay_ms: {c.message_buffer_delay_ms}")
        logger.info(f"  agent_max_turns:    {c.agent_max_turns}")
        logger.info(f"  agent_max_budget:   {c.agent_max_budget_usd or 'unlimited'}")
        logger.info(f"  builtin_sdk_tools:  {c.allowed_builtin_sdk_tools or 'none (MCP only)'}")
        logger.info(f"  admin_enabled:      {c.admin_enabled}")
        logger.info(f"  trigger_scheduler:  {'enabled' if c.trigger_scheduler_enabled else 'disabled'}")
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

        # Initialize repositories
        user_repository = UserRepository(self.session)
        conversation_repository = ConversationRepository(self.session)
        memory_repository = UserMemoryRepository(self.session)
        trigger_repository = TriggerRepository(self.session)
        note_repository = NoteRepository(self.session)

        # Create SEPARATE DB session + repos for scheduler (avoids shared session race)
        self._scheduler_session = self.db_manager.get_session()
        scheduler_trigger_repo = TriggerRepository(self._scheduler_session)
        scheduler_user_repo = UserRepository(self._scheduler_session)
        scheduler_memory_repo = UserMemoryRepository(self._scheduler_session)
        scheduler_conversation_repo = ConversationRepository(self._scheduler_session)

        logger.info("All repositories initialized")

        # Initialize services
        try:
            # Session manager (replaces ClaudeClient + ToolRegistry + ContextManager)
            session_manager = SessionManager(
                config=self.config,
                user_repo=user_repository,
                memory_repo=memory_repository,
                trigger_repo=trigger_repository,
                note_repo=note_repository,
                conversation_repo=conversation_repository,
            )
            logger.info("Session manager initialized")

            # Agent service (replaces ConversationService)
            agent_service = AgentService(
                config=self.config,
                session_manager=session_manager,
                conversation_repo=conversation_repository,
                user_repo=user_repository,
            )
            logger.info("Agent service initialized")

            self._session_manager = session_manager

            # Store scheduler repos for TriggerScheduler (separate DB session)
            self._scheduler_trigger_repo = scheduler_trigger_repo
            self._scheduler_user_repo = scheduler_user_repo
            self._scheduler_memory_repo = scheduler_memory_repo
            self._scheduler_conversation_repo = scheduler_conversation_repo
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

            # Pass bot instance to session manager for direct-send tools (e.g. show_notes)
            session_manager.bot = self.application.bot
        except Exception as e:
            logger.error(f"Failed to create Telegram application: {e}")
            raise

        # Register command handlers
        try:
            command_handler = create_command_handler(
                user_repository=user_repository,
                memory_repo=memory_repository,
                conversation_repo=conversation_repository,
                config=self.config,
                session_manager=session_manager,
                trigger_repo=trigger_repository,
                note_repo=note_repository,
            )

            self.application.add_handler(
                CommandHandler("start", command_handler.start_command)
            )
            self.application.add_handler(
                CommandHandler("help", command_handler.help_command)
            )
            self.application.add_handler(
                CommandHandler("memory", command_handler.memory_command)
            )
            self.application.add_handler(
                CommandHandler("stats", command_handler.stats_command)
            )
            self.application.add_handler(
                CommandHandler("reset", command_handler.reset_command)
            )
            self.application.add_handler(
                CommandHandler("triggers", command_handler.triggers_command)
            )
            self.application.add_handler(
                CommandHandler("notes", command_handler.notes_command)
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
                agent_service=agent_service,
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
            self.application.add_handler(
                TelegramMessageHandler(
                    filters.PHOTO,
                    message_handler.handle_message,
                )
            )
            self.application.add_handler(
                TelegramMessageHandler(
                    filters.VOICE | filters.AUDIO,
                    message_handler.handle_voice,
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
                    "Произошла непредвиденная ошибка. Попробуй ещё раз чуть позже."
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

        # Set bot commands menu in Telegram UI
        await self.application.bot.set_my_commands(
            [
                BotCommand("start", "Начать общение"),
                BotCommand("help", "Список команд"),
                BotCommand("memory", "Что я о тебе помню"),
                BotCommand("stats", "Статистика общения"),
                BotCommand("reset", "Начать диалог заново"),
                BotCommand("triggers", "Управление триггерами"),
                BotCommand("notes", "Мои заметки"),
            ],
            scope=BotCommandScopeAllPrivateChats(),
        )

        # Start trigger scheduler if enabled
        if self.config.trigger_scheduler_enabled:
            from .services.trigger_scheduler import TriggerScheduler
            self._trigger_scheduler = TriggerScheduler(
                config=self.config,
                bot=self.application.bot,
                trigger_repo=self._scheduler_trigger_repo,
                user_repo=self._scheduler_user_repo,
                memory_repo=self._scheduler_memory_repo,
                conversation_repo=self._scheduler_conversation_repo,
            )
            await self._trigger_scheduler.start()

        logger.info("Bot is now running and polling for updates!")
        logger.info("Press Ctrl+C to stop the bot")

        # Wait for shutdown signal
        await self.shutdown_event.wait()

    async def shutdown(self):
        """Gracefully shutdown the bot."""
        logger.info("Shutting down bot...")

        try:
            # Stop trigger scheduler
            if hasattr(self, '_trigger_scheduler'):
                await self._trigger_scheduler.stop()

            # Close all Agent SDK sessions
            if hasattr(self, '_session_manager'):
                await self._session_manager.close_all()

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
                logger.info("Closing database sessions...")
                self.session.close()
                if hasattr(self, '_scheduler_session'):
                    self._scheduler_session.close()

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
