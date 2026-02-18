"""Tool approval manager — inline Telegram buttons for tool confirmation."""

import asyncio
import uuid
from typing import Dict

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from ..utils.logger import get_logger

logger = get_logger(__name__)


class ToolApprovalManager:
    """Manages pending tool approval requests via Telegram inline buttons."""

    def __init__(self, timeout: int = 60):
        self._pending: Dict[str, asyncio.Future] = {}
        self._message_ids: Dict[str, tuple] = {}  # approval_id -> (bot, chat_id, message_id)
        self._timeout = timeout

    async def request_approval(self, bot, chat_id: int, description: str) -> bool:
        """Send inline buttons and wait for user response.

        Args:
            bot: Telegram Bot instance.
            chat_id: Telegram chat ID.
            description: Human-readable description of the action.

        Returns:
            True if approved, False if denied or timed out.
        """
        approval_id = uuid.uuid4().hex[:12]
        future: asyncio.Future[bool] = asyncio.get_event_loop().create_future()
        self._pending[approval_id] = future

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("Да", callback_data=f"tool_approve:{approval_id}"),
                InlineKeyboardButton("Нет", callback_data=f"tool_deny:{approval_id}"),
            ]
        ])

        msg = await bot.send_message(
            chat_id=chat_id,
            text=f"Подтверждаете: {description}?",
            reply_markup=keyboard,
        )
        self._message_ids[approval_id] = (bot, chat_id, msg.message_id)

        logger.info(f"Approval requested: id={approval_id}, chat={chat_id}, desc={description!r}")

        try:
            return await asyncio.wait_for(future, timeout=self._timeout)
        except asyncio.TimeoutError:
            logger.info(f"Approval timed out: id={approval_id}")
            return False
        finally:
            self._pending.pop(approval_id, None)
            await self._delete_message(approval_id)

    def resolve(self, approval_id: str, approved: bool) -> bool:
        """Resolve a pending approval.

        Args:
            approval_id: The approval request ID.
            approved: True to approve, False to deny.

        Returns:
            True if the approval was found and resolved, False otherwise.
        """
        future = self._pending.get(approval_id)
        if future is None or future.done():
            return False
        future.set_result(approved)
        logger.info(f"Approval resolved: id={approval_id}, approved={approved}")
        return True

    async def _delete_message(self, approval_id: str) -> None:
        """Delete the inline-button message after resolution."""
        entry = self._message_ids.pop(approval_id, None)
        if not entry:
            return
        bot, chat_id, message_id = entry
        try:
            await bot.delete_message(chat_id=chat_id, message_id=message_id)
        except Exception as e:
            logger.debug(f"Failed to delete approval message: {e}")
