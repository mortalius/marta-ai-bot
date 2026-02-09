"""
Message handlers for the Telegram bot.

This module contains handlers for processing user messages and routing them
to the conversation service.
"""

from typing import Optional
from telegram import Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from ..services.conversation_service import ConversationService
from ..database.repository import UserRepository
from ..utils.config import Config
from ..utils.formatter import markdown_to_telegram_html, split_html_message
from ..utils.logger import get_logger

logger = get_logger(__name__)


class MessageHandler:
    """Handler for processing user messages."""

    def __init__(
        self,
        conversation_service: ConversationService,
        user_repository: UserRepository,
        config: Config,
    ):
        """
        Initialize the message handler.

        Args:
            conversation_service: ConversationService instance
            user_repository: UserRepository instance
            config: Configuration instance
        """
        self.conversation_service = conversation_service
        self.user_repository = user_repository
        self.config = config
        logger.info("MessageHandler initialized")

    async def handle_message(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """
        Handle incoming text messages from users.

        Args:
            update: Telegram update object
            context: Telegram context object
        """
        if not update.message or not update.message.text:
            return

        user = update.effective_user
        if not user:
            return

        user_id = user.id
        username = user.username
        message_text = update.message.text

        # Register user in DB so admin can see them (even if not yet approved)
        self.user_repository.get_or_create_user(
            user_id, username,
            first_name=user.first_name,
            last_name=user.last_name,
        )

        # Security: Check if user is allowed (DB-based approval + env whitelist)
        if not self.user_repository.is_user_allowed(user_id, self.config.allowed_user_ids):
            logger.warning(
                f"⛔ Unauthorized access attempt from user {user_id} (@{username})"
            )
            await update.message.reply_text(
                "⛔ Access Denied\n\n"
                "This is a private bot. Your access request is pending approval."
            )
            return

        logger.info(f"Received message from user {user_id} (@{username})")

        try:
            # Show typing indicator
            await context.bot.send_chat_action(
                chat_id=update.effective_chat.id, action="typing"
            )

            # Build user context
            user_context = {
                "first_name": user.first_name,
                "last_name": user.last_name,
                "username": username,
            }

            # Notification callback for async tool tasks (insight updates, etc.)
            chat_id = update.effective_chat.id
            bot = context.bot

            async def _notify(text: str) -> None:
                await bot.send_message(chat_id=chat_id, text=text)

            # Process message through conversation service (async)
            result = await self.conversation_service.process_message(
                user_id=user_id,
                message=message_text,
                username=username,
                user_context=user_context,
                notification_callback=_notify,
            )

            # Send response with Telegram HTML formatting
            response_text = result["response"]
            formatted_response = markdown_to_telegram_html(response_text)
            for chunk in split_html_message(formatted_response):
                try:
                    await update.message.reply_text(chunk, parse_mode="HTML")
                except BadRequest:
                    # Fallback: send as plain text if HTML parsing fails
                    for plain_chunk in split_html_message(response_text):
                        await update.message.reply_text(plain_chunk)
                    break

            # If insights were generated, notify user
            if result.get("insights_generated", False):
                insights_msg = (
                    "💡 I've updated my understanding of your preferences based on "
                    "our recent conversations. You can view your current insights "
                    "with /insights"
                )
                await update.message.reply_text(insights_msg)

            logger.info(
                f"Successfully processed message for user {user_id}: "
                f"tokens={result['tokens_used']}, "
                f"insights_generated={result.get('insights_generated', False)}"
            )

        except Exception as e:
            logger.error(
                f"Error handling message from user {user_id}: {e}", exc_info=True
            )
            error_message = (
                "I'm sorry, I encountered an error processing your message. "
                "Please try again in a moment."
            )
            await update.message.reply_text(error_message)


def create_message_handler(
    conversation_service: ConversationService,
    user_repository: UserRepository,
    config: Config,
) -> MessageHandler:
    """
    Factory function to create a MessageHandler instance.

    Args:
        conversation_service: ConversationService instance
        user_repository: UserRepository instance
        config: Configuration instance

    Returns:
        MessageHandler instance
    """
    return MessageHandler(conversation_service, user_repository, config)
