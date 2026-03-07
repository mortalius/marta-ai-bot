"""
Message handlers for the Telegram bot.

This module contains handlers for processing user messages and routing them
to the agent service. Messages are buffered per-user with a debounce
timer to merge rapid-fire messages (e.g. forwarded message + caption) into
a single processing call. Image messages bypass the buffer and are processed
directly.
"""

import asyncio
import base64
from typing import Dict

import httpx
from telegram import Update
from telegram.error import BadRequest
from telegram.ext import ContextTypes

from ..services.agent_service import AgentService
from ..database.repository import UserRepository
from ..utils.config import Config
from ..utils.formatter import markdown_to_telegram_html, split_html_message, extract_image_markers, ImageMarker
from ..utils.logger import get_logger
from .message_buffer import MessageBuffer, BufferedMessage

logger = get_logger(__name__)


class MessageHandler:
    """Handler for processing user messages with per-user buffering."""

    def __init__(
        self,
        agent_service: AgentService,
        user_repository: UserRepository,
        config: Config,
        message_buffer: MessageBuffer,
    ):
        """
        Initialize the message handler.

        Args:
            agent_service: AgentService instance
            user_repository: UserRepository instance
            config: Configuration instance
            message_buffer: MessageBuffer instance for debouncing
        """
        self.agent_service = agent_service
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
        Handle incoming text and photo messages from users.

        Validates the user and routes the message: photo messages are processed
        directly (bypassing the buffer), while text-only messages go through
        the per-user debounce buffer.

        Args:
            update: Telegram update object
            context: Telegram context object
        """
        if not update.message:
            return

        # Must have text or photo
        if not update.message.text and not update.message.caption and not update.message.photo:
            return

        user = update.effective_user
        if not user:
            return

        user_id = user.id
        username = user.username

        # Register user in DB so admin can see them (even if not yet approved)
        await self.user_repository.get_or_create_user(
            user_id, username,
            first_name=user.first_name,
            last_name=user.last_name,
        )

        # Security: Check if user is allowed (DB-based approval + env whitelist)
        if not await self.user_repository.is_user_allowed(user_id):
            logger.warning(
                f"Unauthorized access attempt from user {user_id} (@{username})"
            )
            await update.message.reply_text(
                "Доступ закрыт.\n\n"
                "Это приватный бот. Запрос на доступ отправлен администратору."
            )
            return

        logger.info(f"Received message from user {user_id} (@{username})")

        # Extract text and/or photo
        message_text = update.message.text or update.message.caption or ""
        photo_data = None
        photo_media_type = "image/jpeg"

        if update.message.photo:
            # Download highest-resolution photo
            photo = update.message.photo[-1]  # Largest size
            file = await context.bot.get_file(photo.file_id)
            photo_bytes = await file.download_as_bytearray()
            photo_data = bytes(photo_bytes)
            photo_media_type = "image/jpeg"

        # Photos bypass the buffer — process directly
        if photo_data is not None:
            await self._process_direct(
                text=message_text,
                image_data=photo_data,
                image_media_type=photo_media_type,
                update=update,
                context=context,
            )
            return

        # Text-only messages go through the buffer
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

    async def handle_voice(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle incoming voice and audio messages.

        Downloads the audio file, transcribes it via OpenRouter (same model),
        and processes the transcribed text as a regular message.
        """
        if not update.message:
            return

        user = update.effective_user
        if not user:
            return

        user_id = user.id
        username = user.username

        # Register user
        await self.user_repository.get_or_create_user(
            user_id, username,
            first_name=user.first_name,
            last_name=user.last_name,
        )

        # Auth check
        if not await self.user_repository.is_user_allowed(user_id):
            logger.warning(f"Unauthorized voice message from user {user_id} (@{username})")
            await update.message.reply_text(
                "Доступ закрыт.\n\n"
                "Это приватный бот. Запрос на доступ отправлен администратору."
            )
            return

        voice = update.message.voice or update.message.audio
        if not voice:
            return

        logger.info(f"Received voice message from user {user_id} (@{username}), duration={voice.duration}s")

        # Show typing while we transcribe
        await context.bot.send_chat_action(
            chat_id=update.effective_chat.id, action="typing"
        )

        # Download audio file
        file = await context.bot.get_file(voice.file_id)
        audio_bytes = await file.download_as_bytearray()

        # Transcribe via OpenRouter
        try:
            transcribed_text = await self._transcribe_audio(bytes(audio_bytes))
        except Exception as e:
            logger.error(f"Transcription failed for user {user_id}: {e}", exc_info=True)
            await update.message.reply_text(
                "Не удалось распознать голосовое сообщение. Попробуй ещё раз или отправь текстом."
            )
            return

        if not transcribed_text or not transcribed_text.strip():
            await update.message.reply_text("Не удалось распознать речь в голосовом сообщении.")
            return

        logger.info(f"Transcribed voice for user {user_id}: {len(transcribed_text)} chars")

        # Process transcribed text through agent (direct, no buffer)
        async with self._get_processing_lock(user_id):
            try:
                await context.bot.send_chat_action(
                    chat_id=update.effective_chat.id, action="typing"
                )

                result = await self.agent_service.process_message(
                    user_id=user_id,
                    text=f"[Голосовое сообщение]: {transcribed_text}",
                    username=username,
                    first_name=user.first_name,
                    bot=context.bot,
                    chat_id=update.effective_chat.id,
                )

                if not result.get("streamed", False):
                    await self._send_response_with_images(result["response"], update, context)

                # Launch context preservation if persona was switched during this query
                self._maybe_launch_context_init(user_id, context)

            except Exception as e:
                logger.error(f"Error processing voice message from user {user_id}: {e}", exc_info=True)
                await update.message.reply_text(
                    "Произошла ошибка. Попробуй ещё раз."
                )

    async def _transcribe_audio(self, audio_bytes: bytes) -> str:
        """Transcribe audio bytes via OpenRouter (main model).

        Sends audio as base64-encoded content part to the chat completions API.

        Args:
            audio_bytes: Raw audio file bytes (ogg/opus from Telegram).

        Returns:
            Transcribed text string.
        """
        audio_b64 = base64.b64encode(audio_bytes).decode()
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.config.openrouter_api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.config.openrouter_model,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "input_audio",
                                    "input_audio": {
                                        "data": audio_b64,
                                        "format": "ogg",
                                    },
                                },
                                {
                                    "type": "text",
                                    "text": "Transcribe this audio exactly as spoken. Output only the transcription text, nothing else.",
                                },
                            ],
                        }
                    ],
                },
            )
            response.raise_for_status()
            return response.json()["choices"][0]["message"]["content"]

    async def _send_response_with_images(
        self,
        response_text: str,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Send response text with any embedded images as Telegram photos."""
        chat_id = update.effective_chat.id

        # Extract image markers before formatting
        cleaned_text, images = extract_image_markers(response_text)

        # Send text portion
        if cleaned_text.strip():
            formatted = markdown_to_telegram_html(cleaned_text)
            for chunk in split_html_message(formatted):
                try:
                    await update.message.reply_text(chunk, parse_mode="HTML")
                except (BadRequest, Exception):
                    for plain_chunk in split_html_message(cleaned_text):
                        await update.message.reply_text(plain_chunk)
                    break

        # Send each image
        for image in images:
            await self._send_image(chat_id, context, image)

    async def _send_image(
        self,
        chat_id: int,
        context: ContextTypes.DEFAULT_TYPE,
        image: ImageMarker,
    ) -> None:
        """Send an image to chat with 3-tier fallback."""
        caption = image.caption[:1024] if image.caption else None  # Telegram caption limit

        # Tier 1: Let Telegram fetch the URL directly
        try:
            await context.bot.send_photo(chat_id=chat_id, photo=image.url, caption=caption)
            return
        except Exception as e:
            logger.debug(f"Telegram couldn't fetch image URL directly: {e}")

        # Tier 2: Download bytes ourselves, send as upload
        try:
            import httpx
            async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
                resp = await client.get(image.url)
                resp.raise_for_status()
                await context.bot.send_photo(chat_id=chat_id, photo=resp.content, caption=caption)
                return
        except Exception as e:
            logger.debug(f"Failed to download and send image bytes: {e}")

        # Tier 3: Send as clickable link (guaranteed fallback)
        link_text = f'<a href="{image.url}">{caption or "Image"}</a>'
        try:
            await context.bot.send_message(chat_id=chat_id, text=link_text, parse_mode="HTML")
        except Exception:
            await context.bot.send_message(chat_id=chat_id, text=image.url)

    def _maybe_launch_context_init(self, user_id: int, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Launch background context initialization if pending for this user."""
        if user_id in self.agent_service.history_manager._pending_context_init:
            asyncio.create_task(
                self.agent_service.initialize_session_with_context(user_id, context.bot)
            )

    async def _process_direct(
        self,
        text: str,
        image_data: bytes,
        image_media_type: str,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
    ) -> None:
        """Process a message with image directly (no buffering)."""
        user = update.effective_user
        user_id = user.id

        async with self._get_processing_lock(user_id):
            try:
                await context.bot.send_chat_action(
                    chat_id=update.effective_chat.id, action="typing"
                )

                result = await self.agent_service.process_message(
                    user_id=user_id,
                    text=text,
                    image_data=image_data,
                    image_media_type=image_media_type,
                    username=user.username,
                    first_name=user.first_name,
                    bot=context.bot,
                    chat_id=update.effective_chat.id,
                )

                if not result.get("streamed", False):
                    await self._send_response_with_images(result["response"], update, context)

                # Launch context preservation if persona was switched during this query
                self._maybe_launch_context_init(user_id, context)

            except Exception as e:
                logger.error(f"Error processing message with image: {e}", exc_info=True)
                await update.message.reply_text(
                    "Произошла ошибка. Попробуй ещё раз."
                )

    async def _process_buffered(
        self,
        merged_text: str,
        update: Update,
        context: ContextTypes.DEFAULT_TYPE,
        message_count: int,
    ) -> None:
        """
        Process merged buffered messages through the agent service.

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

                if message_count > 1:
                    logger.info(
                        f"Processing {message_count} merged messages "
                        f"for user {user_id} (@{username})"
                    )

                # Process message through agent service
                result = await self.agent_service.process_message(
                    user_id=user_id,
                    text=merged_text,
                    username=username,
                    first_name=user.first_name,
                    bot=context.bot,
                    chat_id=update.effective_chat.id,
                )

                # Send response with Telegram HTML formatting + images (skip if streamed)
                if not result.get("streamed", False):
                    await self._send_response_with_images(result["response"], update, context)

                # Launch context preservation if persona was switched during this query
                self._maybe_launch_context_init(user_id, context)

                logger.info(
                    f"Successfully processed message for user {user_id}"
                )

            except Exception as e:
                logger.error(
                    f"Error handling message from user {user_id}: {e}", exc_info=True
                )
                error_message = (
                    "Произошла ошибка при обработке сообщения. "
                    "Попробуй ещё раз чуть позже."
                )
                await update.message.reply_text(error_message)


def create_message_handler(
    agent_service: AgentService,
    user_repository: UserRepository,
    config: Config,
    message_buffer: MessageBuffer,
) -> MessageHandler:
    """
    Factory function to create a MessageHandler instance.

    Args:
        agent_service: AgentService instance
        user_repository: UserRepository instance
        config: Configuration instance
        message_buffer: MessageBuffer instance

    Returns:
        MessageHandler instance
    """
    return MessageHandler(agent_service, user_repository, config, message_buffer)
