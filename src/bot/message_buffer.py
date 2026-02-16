"""
Per-user message buffer with debounce timer.

Collects rapid-fire messages from the same user and processes them as a
single merged message after a configurable delay. This handles the common
case of forwarded messages with captions arriving as two separate updates,
as well as users typing in quick fragments.
"""

import asyncio
from typing import Dict, Optional, Callable, Any, List
from dataclasses import dataclass, field

from ..utils.logger import get_logger

logger = get_logger(__name__)

DEFAULT_DEBOUNCE_MS = 500


@dataclass
class BufferedMessage:
    """A single message waiting in the buffer."""

    text: str
    is_forwarded: bool = False
    forward_from: Optional[str] = None
    forward_date: Optional[str] = None


@dataclass
class UserBuffer:
    """Buffer state for a single user."""

    messages: List[BufferedMessage] = field(default_factory=list)
    timer: Optional[asyncio.Task] = None
    update: Any = None
    context: Any = None
    typing_started: bool = False


class MessageBuffer:
    """
    Per-user message buffer with debounce timer.

    Collects rapid-fire messages from the same user and processes
    them as a single merged message after a configurable delay.
    """

    def __init__(
        self,
        delay_ms: int = DEFAULT_DEBOUNCE_MS,
        process_callback: Optional[Callable] = None,
    ):
        """
        Initialize the message buffer.

        Args:
            delay_ms: Debounce delay in milliseconds. Messages arriving
                within this window from the same user are merged.
            process_callback: Async callable invoked with merged messages.
                Signature: (merged_text, update, context, message_count) -> None
        """
        self.delay_ms = delay_ms
        self.process_callback = process_callback
        self._buffers: Dict[int, UserBuffer] = {}
        self._locks: Dict[int, asyncio.Lock] = {}

    def _get_lock(self, user_id: int) -> asyncio.Lock:
        """Get or create a per-user lock for buffer access."""
        if user_id not in self._locks:
            self._locks[user_id] = asyncio.Lock()
        return self._locks[user_id]

    async def add_message(
        self,
        user_id: int,
        message: BufferedMessage,
        update: Any,
        context: Any,
    ) -> None:
        """
        Add a message to the user's buffer and (re)start the debounce timer.

        Args:
            user_id: Telegram user ID.
            message: The buffered message to add.
            update: Telegram Update object (kept from first message for reply).
            context: Telegram context object (kept from first message).
        """
        async with self._get_lock(user_id):
            buf = self._buffers.get(user_id)
            if buf is None:
                buf = UserBuffer(update=update, context=context)
                self._buffers[user_id] = buf

            buf.messages.append(message)
            logger.debug(
                f"Buffered message for user {user_id} "
                f"(total: {len(buf.messages)}, forwarded: {message.is_forwarded})"
            )

            # Show typing indicator on first message
            if not buf.typing_started:
                try:
                    await context.bot.send_chat_action(
                        chat_id=update.effective_chat.id, action="typing"
                    )
                    buf.typing_started = True
                except Exception:
                    pass

            # Cancel existing timer and start a new one
            if buf.timer and not buf.timer.done():
                buf.timer.cancel()

            buf.timer = asyncio.create_task(
                self._flush_after_delay(user_id)
            )

    async def _flush_after_delay(self, user_id: int) -> None:
        """Wait for the debounce delay, then flush the buffer."""
        await asyncio.sleep(self.delay_ms / 1000.0)
        await self._flush(user_id)

    async def _flush(self, user_id: int) -> None:
        """Merge and process all buffered messages for a user."""
        async with self._get_lock(user_id):
            buf = self._buffers.pop(user_id, None)
            if not buf or not buf.messages:
                return

        merged_text = self._merge_messages(buf.messages)
        message_count = len(buf.messages)

        logger.info(
            f"Flushing buffer for user {user_id}: "
            f"{message_count} message(s) merged"
        )

        if self.process_callback:
            await self.process_callback(
                merged_text=merged_text,
                update=buf.update,
                context=buf.context,
                message_count=message_count,
            )

    @staticmethod
    def _merge_messages(messages: List[BufferedMessage]) -> str:
        """
        Merge buffered messages into a single text.

        Regular messages are concatenated with double newlines.
        Forwarded messages include a "[Forwarded from ...]:" prefix.

        Args:
            messages: List of buffered messages to merge.

        Returns:
            Merged text string.
        """
        parts = []
        for msg in messages:
            if msg.is_forwarded and msg.forward_from:
                parts.append(f"[Forwarded from {msg.forward_from}:]\n{msg.text}")
            else:
                parts.append(msg.text)
        return "\n\n".join(parts)

    async def cancel_all(self) -> None:
        """Cancel all pending timers. Call during bot shutdown."""
        cancelled = 0
        for user_id, buf in list(self._buffers.items()):
            if buf.timer and not buf.timer.done():
                buf.timer.cancel()
                cancelled += 1
        self._buffers.clear()
        if cancelled:
            logger.info(f"Cancelled {cancelled} pending buffer timer(s) during shutdown")
