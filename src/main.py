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
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler as TelegramMessageHandler,
    filters,
)

from .utils.config import init_config
from .utils.logger import setup_logger, get_logger
from .database.engine import create_async_db, create_sync_db
from .database.repository import (
    DatabaseManager,
    UserRepository,
    ConversationRepository,
    UserMemoryRepository,
    TriggerRepository,
    EventRepository,
    NoteRepository,
    MessageHistoryRepository,
    NarrativeRepository,
    EpisodeRepository,
)
from .services.reflection_service import ReflectionService
from .ai.agent import create_agent
from .services.session_manager import HistoryManager
from .services.agent_service import AgentService
from .services.approval_manager import ToolApprovalManager
from .bot.commands import create_command_handler
from .bot.handlers import create_message_handler
from .bot.message_buffer import MessageBuffer

logger = get_logger(__name__)


class TelegramAIBot:
    """Main bot application class."""

    def __init__(self):
        """Initialize the bot application."""
        self.config = None
        self.application: Optional[Application] = None
        self.message_buffer: Optional[MessageBuffer] = None
        self.shutdown_event = asyncio.Event()
        self._async_engine = None
        self._sync_engine = None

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
        logger.info(f"  openrouter_api_key: ***{c.openrouter_api_key[-4:]}")
        logger.info(f"  openrouter_model:   {c.openrouter_model}")
        logger.info(f"  openrouter_summary_model: {c.openrouter_summary_model or '(uses main model)'}")
        logger.info(f"  openrouter_temperature: {c.openrouter_temperature}")
        logger.info(f"  database_url:       {c.database_url}")
        logger.info(f"  log_level:          {c.log_level}")
        logger.info(f"  log_file:           {c.log_file}")
        logger.info(f"  tavily_api_key:     {'***' + c.tavily_api_key[-4:] if c.tavily_api_key else 'not set'}")
        logger.info(f"  nexara_api_key:     {'***' + c.nexara_api_key[-4:] if c.nexara_api_key else 'not set (voice disabled)'}")
        logger.info(f"  web_fetch_max_length: {c.web_fetch_max_length}")
        logger.info(f"  message_buffer_delay_ms: {c.message_buffer_delay_ms}")
        logger.info(f"  agent_max_turns:    {c.agent_max_turns}")
        logger.info(f"  history_max_messages: {c.history_max_messages}")
        logger.info(f"  admin_enabled:      {c.admin_enabled}")
        logger.info(f"  trigger_scheduler:  {'enabled' if c.trigger_scheduler_enabled else 'disabled'}")
        logger.info(f"  tools_require_approval: {c.tools_require_approval}")
        logger.info(f"  tool_approval_timeout:  {c.tool_approval_timeout}s")
        logger.info("=" * 50)

        # Initialize async database engine + session factory
        try:
            self._async_engine, session_factory = create_async_db(self.config.database_url)
            db_manager = DatabaseManager(self._async_engine, session_factory)
            await db_manager.create_tables()
            logger.info("Database initialized successfully (async PostgreSQL)")
        except Exception as e:
            logger.error(f"Failed to initialize database: {e}")
            raise

        # Initialize repositories (all share the same async session factory)
        user_repository = UserRepository(session_factory)
        conversation_repository = ConversationRepository(session_factory)
        memory_repository = UserMemoryRepository(session_factory)
        trigger_repository = TriggerRepository(session_factory)
        event_repository = EventRepository(session_factory)
        note_repository = NoteRepository(session_factory)
        history_repository = MessageHistoryRepository(session_factory)
        narrative_repository = NarrativeRepository(session_factory)
        episode_repository = EpisodeRepository(session_factory)

        logger.info("All repositories initialized")

        # Initialize services
        try:
            # Create the shared pydantic-ai agent
            agent = create_agent(self.config)
            logger.info("Pydantic-AI agent created")

            # History manager
            history_manager = HistoryManager(
                config=self.config,
                user_repo=user_repository,
                memory_repo=memory_repository,
                history_repo=history_repository,
                conversation_repo=conversation_repository,
            )
            logger.info("History manager initialized")

            # Agent service
            agent_service = AgentService(
                config=self.config,
                agent=agent,
                history_manager=history_manager,
                conversation_repo=conversation_repository,
                user_repo=user_repository,
                session_factory=session_factory,
            )
            # Wire additional repos needed by deps builder
            agent_service._trigger_repo = trigger_repository
            agent_service._event_repo = event_repository
            agent_service._note_repo = note_repository
            agent_service._narrative_repo = narrative_repository
            agent_service._episode_repo = episode_repository

            # Wire reflection service
            reflection_service = ReflectionService(
                config=self.config,
                conversation_repo=conversation_repository,
                narrative_repo=narrative_repository,
                episode_repo=episode_repository,
                user_repo=user_repository,
                session_factory=session_factory,
            )
            agent_service._reflection_service = reflection_service

            # Wire tool approval manager
            if self.config.tools_require_approval:
                self._approval_manager = ToolApprovalManager(
                    timeout=self.config.tool_approval_timeout,
                )
                agent_service._approval_manager = self._approval_manager
                logger.info(
                    f"Tool approval manager initialized "
                    f"(tools={self.config.tools_require_approval}, timeout={self.config.tool_approval_timeout}s)"
                )

            logger.info("Agent service initialized")

            self._history_manager = history_manager
            self._agent = agent
            self._session_factory = session_factory

            # Store repos for scheduler/consolidation (same session_factory, no separate session needed)
            self._trigger_repo = trigger_repository
            self._event_repo = event_repository
            self._user_repo = user_repository
            self._memory_repo = memory_repository
            self._conversation_repo = conversation_repository
            self._note_repo = note_repository
            self._history_repo = history_repository
            self._narrative_repo = narrative_repository
            self._episode_repo = episode_repository
        except Exception as e:
            logger.error(f"Failed to initialize services: {e}")
            raise

        # Initialize Telegram bot application
        try:
            self.application = (
                Application.builder()
                .token(self.config.telegram_bot_token)
                .concurrent_updates(True)
                .build()
            )
            logger.info("Telegram bot application created")

            # Pass bot instance to agent service for direct-send tools (e.g. show_notes)
            agent_service._bot = self.application.bot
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
                history_manager=history_manager,
                trigger_repo=trigger_repository,
                note_repo=note_repository,
                event_repo=event_repository,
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
                CommandHandler("calendar", command_handler.calendar_command)
            )
            # Keep /triggers as alias for backward compatibility
            self.application.add_handler(
                CommandHandler("triggers", command_handler.calendar_command)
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

        # Register tool approval callback handler
        if hasattr(self, '_approval_manager'):
            async def _tool_approval_callback(update, context):
                query = update.callback_query
                data = query.data  # "tool_approve:<id>" or "tool_deny:<id>"
                parts = data.split(":", 1)
                if len(parts) != 2:
                    await query.answer()
                    return
                action, approval_id = parts
                approved = action == "tool_approve"
                resolved = self._approval_manager.resolve(approval_id, approved)
                if resolved:
                    await query.answer("Принято" if approved else "Отклонено")
                else:
                    await query.answer("Запрос устарел")

            self.application.add_handler(
                CallbackQueryHandler(_tool_approval_callback, pattern=r"^tool_(approve|deny):")
            )
            logger.info("Tool approval callback handler registered")

        # Register error handler
        self.application.add_error_handler(self._error_handler)
        logger.info("Error handler registered")

        # Start Flask web servers (admin dashboard and/or webapp)
        needs_sync_db = self.config.admin_enabled or self.config.webapp_port
        if needs_sync_db:
            try:
                self._sync_engine, sync_session_factory = create_sync_db(self.config.admin_database_url)
            except Exception as e:
                logger.error(f"Failed to create sync database engine: {e}")
                sync_session_factory = None

        # Start admin dashboard if enabled
        if self.config.admin_enabled and sync_session_factory:
            try:
                from .admin.app import create_app
                admin_app = create_app(
                    self.config,
                    sync_session_factory=sync_session_factory,
                    history_manager=self._history_manager,
                    bot=self.application.bot,
                    event_loop=asyncio.get_running_loop(),
                    agent_service=agent_service,
                )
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

        # Start standalone webapp server if WEBAPP_PORT is set
        if self.config.webapp_port and sync_session_factory:
            try:
                from .webapp import create_webapp_app
                webapp_app = create_webapp_app(
                    self.config,
                    sync_session_factory=sync_session_factory,
                    bot=self.application.bot,
                    event_loop=asyncio.get_running_loop(),
                    agent_service=agent_service,
                )
                webapp_thread = threading.Thread(
                    target=webapp_app.run,
                    kwargs={
                        "host": self.config.webapp_host,
                        "port": self.config.webapp_port,
                        "debug": False,
                        "use_reloader": False,
                    },
                    daemon=True,
                )
                webapp_thread.start()
                logger.info(
                    f"WebApp server started on {self.config.webapp_host}:{self.config.webapp_port}"
                )
            except Exception as e:
                logger.error(f"Failed to start webapp server: {e}")

        logger.info("Bot initialization complete!")

    async def _error_handler(self, update: Update, context) -> None:
        """Handle errors in the bot."""
        logger.error(f"Update {update} caused error: {context.error}", exc_info=context.error)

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
                BotCommand("calendar", "Календарь и напоминания"),
                BotCommand("notes", "Мои заметки"),
            ],
            scope=BotCommandScopeAllPrivateChats(),
        )

        # Register Menu Button for Mini App if configured
        if self.config.webapp_url:
            from telegram import MenuButtonWebApp, WebAppInfo
            try:
                await self.application.bot.set_chat_menu_button(
                    menu_button=MenuButtonWebApp(
                        text="✨",
                        web_app=WebAppInfo(url=self.config.webapp_url),
                    )
                )
                logger.info(f"Menu Button set to WebApp: {self.config.webapp_url}")
            except Exception as e:
                logger.error(f"Failed to set Menu Button: {e}")

        # Start trigger scheduler if enabled
        if self.config.trigger_scheduler_enabled:
            from .services.trigger_scheduler import TriggerScheduler
            self._trigger_scheduler = TriggerScheduler(
                config=self.config,
                bot=self.application.bot,
                agent=self._agent,
                trigger_repo=self._trigger_repo,
                user_repo=self._user_repo,
                memory_repo=self._memory_repo,
                conversation_repo=self._conversation_repo,
                note_repo=self._note_repo,
                history_repo=self._history_repo,
                history_manager=self._history_manager,
                narrative_repo=self._narrative_repo,
                episode_repo=self._episode_repo,
                session_factory=self._session_factory,
            )
            await self._trigger_scheduler.start()

        # Start consolidation service
        from .services.consolidation_service import ConsolidationService
        self._consolidation_service = ConsolidationService(
            config=self.config,
            episode_repo=self._episode_repo,
            memory_repo=self._memory_repo,
            user_repo=self._user_repo,
            session_factory=self._session_factory,
        )
        await self._consolidation_service.start()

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

            # Stop consolidation service
            if hasattr(self, '_consolidation_service'):
                await self._consolidation_service.stop()

            # Flush message histories to DB
            if hasattr(self, '_history_manager'):
                await self._history_manager.close_all()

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

            # Dispose async engine connection pool
            if self._async_engine:
                logger.info("Disposing async database engine...")
                await self._async_engine.dispose()

            # Dispose sync engine connection pool (admin)
            if self._sync_engine:
                logger.info("Disposing sync database engine...")
                self._sync_engine.dispose()

            logger.info("Bot shutdown complete")
        except Exception as e:
            logger.error(f"Error during shutdown: {e}", exc_info=True)

    def signal_handler(self, signum, frame):
        """Handle shutdown signals."""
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
