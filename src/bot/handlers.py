"""
Message handlers for the Telegram bot.

This module contains handlers for processing user messages and routing them
to the conversation service. Messages are buffered per-user with a debounce
timer to merge rapid-fire messages (e.g. forwarded message + caption) into
a single processing call.
"""

import asyncio
from typing import Dict, Optional

from telegram import Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from ..services.conversation_service import ConversationService
from ..database.repository import UserRepository
from ..utils.config import Config
from ..utils.formatter import markdown_to_telegram_html, split_html_message
from ..utils.logger import get_logger
from .message_buffer import MessageBuffer, BufferedMessage

logger = get_logger(__name__)


class MessageHandler:
    """Handler for processing user messages with per-user buffering."""

    def __init__(
        self,
        conversation_service: ConversationService,
        user_repository: UserRepository,
        config: Config,
        message_buffer: MessageBuffer,
    ):
        """
        Initialize the message handler.

        Args:
            conversation_service: ConversationService instance
            user_repository: UserRepository instance
            config: Configuration instance
            message_buffer: MessageBuffer instance for debouncing
        """
        self.conversation_service = conversation_service
        self.user_repository = user_repository
        self.config = config
        self.message_buffer = message_buffer
        self._processing_locks: Dict[int, asyncio.Lock] = {}

        # Wire the buffer callback
        self.message_buffer.process_callback = self._process_buffered

        logger.info("MessageHandler initialized with message buffering")

    def _get_processing_lock(self, user_id: int) -> asyncio.Lock:
        """Get or create a per-user processing lock."""
        if user_id not in self._processing_locks:
            self._processing_locks[user_id] = asyncio.Lock()
        return self._processing_locks[user_id]

    async def handle_message(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """
        Handle incoming text messages from users.

        Validates the user and adds the message to the per-user buffer.
        Actual processing happens when the buffer flushes (after the
        debounce delay expires with no new messages).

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
                f"Unauthorized access attempt from user {user_id} (@{username})"
            )
            await update.message.reply_text(
                "Access Denied\n\n"
                "This is a private bot. Your access request is pending approval."
            )
            return

        logger.info(f"Received message from user {user_id} (@{username})")

        # Extract forwarded message metadata (PTB v21 uses forward_origin)
        forward_origin = update.message.forward_origin
        is_forwarded = forward_origin is not None
        forward_from = None
        forward_date = None

        if forward_origin:
            forward_date = forward_origin.date.isoformat() if forward_origin.date else None

            origin_type = forward_origin.type
            if origin_type == "user":
                fwd_user = forward_origin.sender_user
                forward_from = f"@{fwd_user.username}" if fwd_user.username else fwd_user.first_name
            elif origin_type == "chat":
                fwd_chat = forward_origin.sender_chat
                forward_from = fwd_chat.title or f"@{fwd_chat.username}"
            elif origin_type == "channel":
                fwd_chat = forward_origin.chat
                forward_from = fwd_chat.title or f"@{fwd_chat.username}"
            elif origin_type == "hidden_user":
                forward_from = forward_origin.sender_user_name

        buffered_msg = BufferedMessage(
            text=message_text,
            is_forwarded=is_forwarded,
            forward_from=forward_from,
            forward_date=forward_date,
        )

        # If buffering is disabled (delay_ms == 0), process directly
        if self.config.message_buffer_delay_ms == 0:
            merged_text = MessageBuffer._merge_messages([buffered_msg])
            await self._process_buffered(
                merged_text=merged_text,
                update=update,
                context=context,
                message_count=1,
            )
        else:
            await self.message_buffer.add_message(
                user_id=user_id,
                message=buffered_msg,
                update=update,
                context=context,
            )

    async def _process_buffered(
        self,
        merged_text: str,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        message_count: int,
    ) -> None:
        """
        Process merged buffered messages through the conversation service.

        This is the callback invoked by MessageBuffer after the debounce
        timer expires. Uses a per-user lock to prevent concurrent processing
        for the same user.

        Args:
            merged_text: The merged text from all buffered messages.
            update: The first Telegram Update object (for replying).
            context: The first Telegram context object.
            message_count: Number of messages that were merged.
        """
        user = update.effective_user
        if not user:
            return

        user_id = user.id
        username = user.username

        async with self._get_processing_lock(user_id):
            try:
                # Show typing indicator (refresh in case buffer delay was long)
                await context.bot.send_chat_action(
                    chat_id=update.effective_chat.id, action="typing"
                )

                # Build user context
                user_context = {
                    "first_name": user.first_name,
                    "last_name": user.last_name,
                    "username": username,
                }

                # Notification callback for async tool tasks
                chat_id = update.effective_chat.id
                bot = context.bot

                async def _notify(text: str) -> None:
                    await bot.send_message(chat_id=chat_id, text=text)

                if message_count > 1:
                    logger.info(
                        f"Processing {message_count} merged messages "
                        f"for user {user_id} (@{username})"
                    )

                # Process message through conversation service
                result = await self.conversation_service.process_message(
                    user_id=user_id,
                    message=merged_text,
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
    message_buffer: MessageBuffer,
) -> MessageHandler:
    """
    Factory function to create a MessageHandler instance.

    Args:
        conversation_service: ConversationService instance
        user_repository: UserRepository instance
        config: Configuration instance
        message_buffer: MessageBuffer instance

    Returns:
        MessageHandler instance
    """
    return MessageHandler(conversation_service, user_repository, config, message_buffer)
