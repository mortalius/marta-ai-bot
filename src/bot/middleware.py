"""
Middleware for error handling and request processing in the Telegram bot.

This module provides error handlers and middleware for the bot to handle
exceptions gracefully and log errors appropriately.
"""

import traceback
from telegram import Update
from telegram.ext import ContextTypes

from ..utils.logger import get_logger

logger = get_logger(__name__)


class ErrorHandler:
    """Error handler middleware for the Telegram bot."""

    def __init__(self):
        """Initialize the error handler."""
        logger.info("ErrorHandler initialized")

    async def handle_error(
        self, update: object, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """
        Handle errors that occur during update processing.

        This is the main error handler that catches all exceptions that
        occur during message or command processing.

        Args:
            update: Telegram update object (may be None)
            context: Telegram context object containing the error
        """
        # Log the error
        logger.error(
            f"Exception while handling an update: {context.error}",
            exc_info=context.error,
        )

        # Get traceback
        tb_list = traceback.format_exception(
            None, context.error, context.error.__traceback__
        )
        tb_string = "".join(tb_list)
        logger.error(f"Traceback:\n{tb_string}")

        # Try to send an error message to the user
        if update and isinstance(update, Update):
            try:
                # Determine error type and craft appropriate message
                error_message = self._get_user_error_message(context.error)

                if update.effective_message:
                    await update.effective_message.reply_text(error_message)
                elif update.callback_query:
                    await update.callback_query.answer(
                        text="An error occurred. Please try again.", show_alert=True
                    )

            except Exception as send_error:
                logger.error(
                    f"Failed to send error message to user: {send_error}",
                    exc_info=True,
                )

    def _get_user_error_message(self, error: Exception) -> str:
        """
        Get an appropriate user-facing error message based on the error type.

        Args:
            error: The exception that occurred

        Returns:
            User-friendly error message
        """
        error_type = type(error).__name__

        # Map specific errors to user-friendly messages
        error_messages = {
            "NetworkError": (
                "🌐 Network error - I'm having trouble connecting. "
                "Please try again in a moment."
            ),
            "TimedOut": (
                "⏱️ Request timed out - Please try again."
            ),
            "Unauthorized": (
                "🔒 Bot authentication error - Please contact the administrator."
            ),
            "BadRequest": (
                "⚠️ Invalid request - Please check your input and try again."
            ),
            "Forbidden": (
                "🚫 I don't have permission to perform this action."
            ),
            "ChatMigrated": (
                "📦 This chat has been migrated. Please restart the bot."
            ),
            "RetryAfter": (
                "⏸️ Too many requests - Please wait a moment and try again."
            ),
        }

        # Return specific message if available, otherwise generic message
        return error_messages.get(
            error_type,
            "❌ An unexpected error occurred. Please try again later.",
        )


class LoggingMiddleware:
    """Middleware for logging bot requests and responses."""

    def __init__(self):
        """Initialize the logging middleware."""
        logger.info("LoggingMiddleware initialized")

    async def log_update(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """
        Log incoming updates for monitoring and debugging.

        Args:
            update: Telegram update object
            context: Telegram context object
        """
        if not update:
            return

        # Extract update information
        update_id = update.update_id
        user_id = update.effective_user.id if update.effective_user else None
        chat_id = update.effective_chat.id if update.effective_chat else None

        # Log different types of updates
        if update.message:
            message_text = update.message.text or "[non-text message]"
            logger.debug(
                f"Update {update_id} - Message from user {user_id} "
                f"in chat {chat_id}: {message_text[:50]}"
            )
        elif update.callback_query:
            callback_data = update.callback_query.data
            logger.debug(
                f"Update {update_id} - Callback query from user {user_id}: "
                f"{callback_data}"
            )
        elif update.edited_message:
            logger.debug(
                f"Update {update_id} - Edited message from user {user_id}"
            )
        else:
            logger.debug(f"Update {update_id} - Other update type")


class RateLimitMiddleware:
    """Middleware for basic rate limiting."""

    def __init__(self, max_requests_per_minute: int = 30):
        """
        Initialize the rate limit middleware.

        Args:
            max_requests_per_minute: Maximum requests allowed per user per minute
        """
        self.max_requests = max_requests_per_minute
        self.user_requests = {}  # user_id -> list of timestamps
        logger.info(
            f"RateLimitMiddleware initialized with limit: "
            f"{max_requests_per_minute} requests/minute"
        )

    async def check_rate_limit(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> bool:
        """
        Check if user has exceeded rate limit.

        Args:
            update: Telegram update object
            context: Telegram context object

        Returns:
            True if request should be processed, False if rate limited
        """
        if not update.effective_user:
            return True

        user_id = update.effective_user.id
        current_time = context.application.bot_data.get("current_time", 0)

        # Initialize or clean up old requests
        if user_id not in self.user_requests:
            self.user_requests[user_id] = []

        # Remove requests older than 1 minute
        cutoff_time = current_time - 60
        self.user_requests[user_id] = [
            req_time
            for req_time in self.user_requests[user_id]
            if req_time > cutoff_time
        ]

        # Check rate limit
        if len(self.user_requests[user_id]) >= self.max_requests:
            logger.warning(
                f"Rate limit exceeded for user {user_id}: "
                f"{len(self.user_requests[user_id])} requests in last minute"
            )

            if update.effective_message:
                await update.effective_message.reply_text(
                    "⏸️ You're sending messages too quickly. "
                    "Please wait a moment and try again."
                )

            return False

        # Add current request
        self.user_requests[user_id].append(current_time)
        return True


def create_error_handler() -> ErrorHandler:
    """
    Factory function to create an ErrorHandler instance.

    Returns:
        ErrorHandler instance
    """
    return ErrorHandler()


def create_logging_middleware() -> LoggingMiddleware:
    """
    Factory function to create a LoggingMiddleware instance.

    Returns:
        LoggingMiddleware instance
    """
    return LoggingMiddleware()


def create_rate_limit_middleware(
    max_requests_per_minute: int = 30,
) -> RateLimitMiddleware:
    """
    Factory function to create a RateLimitMiddleware instance.

    Args:
        max_requests_per_minute: Maximum requests allowed per user per minute

    Returns:
        RateLimitMiddleware instance
    """
    return RateLimitMiddleware(max_requests_per_minute)
