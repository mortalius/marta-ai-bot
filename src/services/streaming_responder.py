"""Streaming responder — streams LLM text to Telegram via sendMessageDraft.

Uses Telegram Bot API's sendMessageDraft for progressive text display with
animated transitions. Falls back to editMessageText if drafts are unavailable
(e.g. bot doesn't have forum topic mode enabled).

Phases: thinking → tools → streaming → done
"""

import asyncio
import random
import time
from typing import Any, Optional

from ..utils.formatter import (
    extract_image_markers,
    markdown_to_telegram_html,
    split_html_message,
)
from ..utils.logger import get_logger
from .progress_tracker import TOOL_EMOJI_MAP, DEFAULT_EMOJI

logger = get_logger(__name__)

# Rate limits for draft/edit updates
DRAFT_MIN_INTERVAL = 0.5  # 500ms between draft updates
EDIT_MIN_INTERVAL = 1.0  # 1s between editMessageText (Telegram is stricter)
CURSOR = "▌"


class StreamingResponder:
    """Manages streaming text to Telegram via sendMessageDraft with editMessageText fallback."""

    TYPING_INTERVAL = 4.0  # seconds between typing action refreshes

    def __init__(self, bot: Any, chat_id: int):
        self.bot = bot
        self.chat_id = chat_id
        self.draft_id: int = random.randint(1, 2**31 - 1)
        self._text_buffer: str = ""
        self._tool_message_id: Optional[int] = None
        self._stream_message_id: Optional[int] = None
        self._phase: str = "init"  # init → thinking → tools → streaming → done
        self._last_update_time: float = 0.0
        self._tool_emojis: list[str] = []
        self._tool_label: str = ""
        self._use_drafts: bool = True  # False after first draft failure → editMessageText
        self._pending_task: Optional[asyncio.Task] = None
        self._typing_task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        """Start typing indicator loop."""
        self._phase = "thinking"
        self._typing_task = asyncio.create_task(self._typing_loop())
        logger.debug(f"Streaming responder started for chat {self.chat_id}")

    async def _typing_loop(self) -> None:
        """Send 'typing' chat action periodically until cancelled."""
        try:
            while True:
                await self.bot.send_chat_action(chat_id=self.chat_id, action="typing")
                await asyncio.sleep(self.TYPING_INTERVAL)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.debug(f"Typing loop ended: {e}")

    async def track_tool(self, tool_name: str) -> None:
        """Add emoji for a tool call and update the status message."""
        self._phase = "tools"
        emoji, label = TOOL_EMOJI_MAP.get(tool_name, DEFAULT_EMOJI)
        self._tool_emojis.append(emoji)
        self._tool_label = label

        text = "".join(self._tool_emojis) + f" {self._tool_label}..."

        if self._tool_message_id is None:
            # First tool call — send a new status message
            try:
                msg = await self.bot.send_message(self.chat_id, text)
                self._tool_message_id = msg.message_id
                self._last_update_time = time.monotonic()
            except Exception as e:
                logger.warning(f"Failed to send tool progress: {e}")
            return

        # Rate limit edits
        now = time.monotonic()
        elapsed = now - self._last_update_time
        if elapsed < EDIT_MIN_INTERVAL:
            await asyncio.sleep(EDIT_MIN_INTERVAL - elapsed)

        try:
            await self.bot.edit_message_text(
                text,
                chat_id=self.chat_id,
                message_id=self._tool_message_id,
            )
            self._last_update_time = time.monotonic()
        except Exception as e:
            if "message is not modified" not in str(e).lower():
                logger.warning(f"Failed to edit tool progress: {e}")

    async def append_text_delta(self, delta: str) -> None:
        """Accumulate text and send rate-limited draft/edit updates."""
        self._text_buffer += delta

        # On first text delta: transition from tools→streaming phase
        if self._phase != "streaming":
            await self._transition_to_streaming()

        # Rate-limited updates
        interval = DRAFT_MIN_INTERVAL if self._use_drafts else EDIT_MIN_INTERVAL
        now = time.monotonic()
        if now - self._last_update_time < interval:
            return

        await self._send_text_update()

    def _stop_typing(self) -> None:
        """Cancel the typing indicator loop."""
        if self._typing_task and not self._typing_task.done():
            self._typing_task.cancel()
            self._typing_task = None

    async def _transition_to_streaming(self) -> None:
        """Delete tool message and start streaming phase."""
        self._phase = "streaming"
        self._stop_typing()

        # Delete the tool message
        if self._tool_message_id is not None:
            try:
                await self.bot.delete_message(
                    chat_id=self.chat_id,
                    message_id=self._tool_message_id,
                )
            except Exception as e:
                logger.debug(f"Failed to delete tool message: {e}")
            self._tool_message_id = None

        # Try draft first, fall back to regular message
        if self._use_drafts:
            try:
                await self.bot.send_message_draft(
                    chat_id=self.chat_id,
                    draft_id=self.draft_id,
                    text=self._text_buffer + CURSOR,
                )
                self._last_update_time = time.monotonic()
                return
            except Exception as e:
                logger.info(f"sendMessageDraft failed, falling back to editMessageText: {e}")
                self._use_drafts = False

        # Fallback: send a regular message and edit it
        try:
            msg = await self.bot.send_message(
                self.chat_id,
                self._text_buffer + CURSOR,
            )
            self._stream_message_id = msg.message_id
            self._last_update_time = time.monotonic()
        except Exception as e:
            logger.warning(f"Failed to send initial stream message: {e}")

    async def _send_text_update(self) -> None:
        """Send a text update via draft or edit."""
        display_text = self._text_buffer + CURSOR

        if self._use_drafts:
            try:
                await self.bot.send_message_draft(
                    chat_id=self.chat_id,
                    draft_id=self.draft_id,
                    text=display_text[:4096],
                )
                self._last_update_time = time.monotonic()
                return
            except Exception as e:
                logger.info(f"sendMessageDraft failed mid-stream, switching to editMessageText: {e}")
                self._use_drafts = False
                # Send a regular message to continue via edits
                if self._stream_message_id is None:
                    try:
                        msg = await self.bot.send_message(
                            self.chat_id,
                            display_text[:4096],
                        )
                        self._stream_message_id = msg.message_id
                        self._last_update_time = time.monotonic()
                        return
                    except Exception as e2:
                        logger.warning(f"Failed to send fallback message: {e2}")
                        return

        # editMessageText fallback
        if self._stream_message_id is not None:
            try:
                await self.bot.edit_message_text(
                    display_text[:4096],
                    chat_id=self.chat_id,
                    message_id=self._stream_message_id,
                )
                self._last_update_time = time.monotonic()
            except Exception as e:
                if "message is not modified" not in str(e).lower():
                    logger.warning(f"Failed to edit stream message: {e}")

    async def finalize(self, full_text: str) -> None:
        """Send the final formatted response, replacing the draft/stream message."""
        self._phase = "done"
        self._stop_typing()

        # Extract images before formatting
        cleaned_text, images = extract_image_markers(full_text)

        if cleaned_text.strip():
            formatted = markdown_to_telegram_html(cleaned_text)
            chunks = split_html_message(formatted)

            for i, chunk in enumerate(chunks):
                if i == 0:
                    # First chunk replaces the stream — send as regular message (clears draft)
                    await self._send_final_chunk(chunk, cleaned_text)
                else:
                    # Additional chunks as new messages
                    try:
                        await self.bot.send_message(
                            self.chat_id, chunk, parse_mode="HTML"
                        )
                    except Exception:
                        try:
                            await self.bot.send_message(self.chat_id, chunk)
                        except Exception as e:
                            logger.warning(f"Failed to send extra chunk: {e}")
        else:
            # No text content — just clean up
            await self._cleanup_stream_message()

        # Send images (3-tier fallback)
        for image in images:
            await self._send_image(image)

    async def _send_final_chunk(self, html_chunk: str, plain_text: str) -> None:
        """Send the first/final chunk, handling draft vs edit mode."""
        if self._use_drafts:
            # When using drafts: sending a regular message clears the draft bubble
            try:
                await self.bot.send_message(
                    self.chat_id, html_chunk, parse_mode="HTML"
                )
                return
            except Exception:
                # Fallback to plain text
                for plain in split_html_message(plain_text):
                    try:
                        await self.bot.send_message(self.chat_id, plain)
                    except Exception as e:
                        logger.warning(f"Failed to send plain final: {e}")
                return

        # editMessageText mode: edit the stream message to final HTML
        if self._stream_message_id is not None:
            try:
                await self.bot.edit_message_text(
                    html_chunk,
                    chat_id=self.chat_id,
                    message_id=self._stream_message_id,
                    parse_mode="HTML",
                )
                self._stream_message_id = None
                return
            except Exception:
                # Fallback: try editing as plain text
                try:
                    await self.bot.edit_message_text(
                        plain_text[:4096],
                        chat_id=self.chat_id,
                        message_id=self._stream_message_id,
                    )
                    self._stream_message_id = None
                    return
                except Exception as e:
                    logger.warning(f"Failed to edit final message: {e}")

        # Last resort: send as new message
        try:
            await self.bot.send_message(self.chat_id, html_chunk, parse_mode="HTML")
        except Exception:
            for plain in split_html_message(plain_text):
                try:
                    await self.bot.send_message(self.chat_id, plain)
                except Exception:
                    pass

    async def _cleanup_stream_message(self) -> None:
        """Delete the stream message if it exists (edit fallback mode)."""
        if self._stream_message_id is not None:
            try:
                await self.bot.delete_message(
                    chat_id=self.chat_id,
                    message_id=self._stream_message_id,
                )
            except Exception:
                pass
            self._stream_message_id = None

    async def _send_image(self, image) -> None:
        """Send an image with 3-tier fallback (URL → download → link)."""
        caption = image.caption[:1024] if image.caption else None

        try:
            await self.bot.send_photo(
                chat_id=self.chat_id, photo=image.url, caption=caption
            )
            return
        except Exception:
            pass

        try:
            import httpx

            async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
                resp = await client.get(image.url)
                resp.raise_for_status()
                await self.bot.send_photo(
                    chat_id=self.chat_id, photo=resp.content, caption=caption
                )
                return
        except Exception:
            pass

        link_text = f'<a href="{image.url}">{caption or "Image"}</a>'
        try:
            await self.bot.send_message(
                chat_id=self.chat_id, text=link_text, parse_mode="HTML"
            )
        except Exception:
            await self.bot.send_message(chat_id=self.chat_id, text=image.url)

    async def cancel(self) -> None:
        """Clean up on error: delete tool/stream messages."""
        self._stop_typing()
        if self._pending_task and not self._pending_task.done():
            self._pending_task.cancel()

        if self._tool_message_id is not None:
            try:
                await self.bot.delete_message(
                    chat_id=self.chat_id,
                    message_id=self._tool_message_id,
                )
            except Exception:
                pass

        await self._cleanup_stream_message()
        self._phase = "done"
