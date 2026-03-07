"""Tool progress tracker — shows emoji status in Telegram while agent runs tools."""

import asyncio
import time
from typing import Any, Optional

from ..utils.logger import get_logger

logger = get_logger(__name__)

# Mapping: tool_name -> (emoji, label)
TOOL_EMOJI_MAP: dict[str, tuple[str, str]] = {
    # Memory
    "remember_fact": ("\U0001f9e0", "ворошу память"),
    "get_memory": ("\U0001f9e0", "ворошу память"),
    "replace_memory": ("\U0001f9e0", "ворошу память"),
    # Web search
    "web_search": ("\U0001f50d", "шуршу по интернету"),
    # Web fetch
    "web_fetch": ("\U0001f310", "читаю страничку"),
    # Image search
    "search_images": ("\U0001f5bc", "ищу картинку"),
    # YouTube
    "youtube_transcript": ("\U0001f3ac", "смотрю видео"),
    # Weather
    "get_weather": ("\U0001f324", "гляжу в окно"),
    # Calendar — events
    "create_event": ("\U0001f4c5", "записываю в календарь"),
    "list_events": ("\U0001f4c5", "листаю календарь"),
    "update_event": ("\U0001f4c5", "правлю календарь"),
    "delete_event": ("\U0001f4c5", "чищу календарь"),
    # Calendar — reminders & tasks
    "create_reminder": ("\u23f0", "кручу будильник"),
    "create_task": ("\u23f0", "кручу будильник"),
    "list_schedule": ("\u23f0", "кручу будильник"),
    "cancel_reminder": ("\u23f0", "кручу будильник"),
    # Timezone
    "set_timezone": ("\U0001f550", "сверяю часы"),
    # Notes
    "create_note": ("\U0001f4dd", "черкаю в блокнот"),
    "edit_note": ("\U0001f4dd", "правлю заметку"),
    "list_notes": ("\U0001f4dd", "черкаю в блокнот"),
    "get_note": ("\U0001f4dd", "черкаю в блокнот"),
    "delete_note": ("\U0001f4dd", "черкаю в блокнот"),
    "add_note_label": ("\U0001f3f7", "клею стикер"),
    "delete_note_label": ("\U0001f3f7", "клею стикер"),
    "generate_note_link": ("\U0001f517", "собираю ссылку"),
    # Personas
    "list_personas": ("\U0001f3ad", "переодеваюсь"),
    "set_persona": ("\U0001f3ad", "переодеваюсь"),
}

DEFAULT_EMOJI = ("\U0001f527", "кручу шестерёнки")
MIN_EDIT_INTERVAL = 1.0  # seconds between Telegram edits


class ToolProgressTracker:
    """Tracks tool calls during agent execution and shows emoji progress in Telegram."""

    TYPING_INTERVAL = 4.0  # seconds between typing action refreshes

    def __init__(self, bot: Any, chat_id: int):
        self.bot = bot
        self.chat_id = chat_id
        self.message_id: Optional[int] = None
        self.emojis: list[str] = []
        self.last_label: str = ""
        self._last_edit_time: float = 0.0
        self._typing_task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        """Start typing indicator loop."""
        self._typing_task = asyncio.create_task(self._typing_loop())
        logger.debug(f"Progress tracker started for chat {self.chat_id}")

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

    def _stop_typing(self) -> None:
        """Cancel the typing indicator loop."""
        if self._typing_task and not self._typing_task.done():
            self._typing_task.cancel()
            self._typing_task = None

    async def track_tool(self, tool_name: str) -> None:
        """Add emoji for a tool call and update the status message."""
        emoji, label = TOOL_EMOJI_MAP.get(tool_name, DEFAULT_EMOJI)
        self.emojis.append(emoji)
        self.last_label = label

        text = "".join(self.emojis) + f" {self.last_label}..."

        if self.message_id is None:
            # First tool call — send a new status message
            try:
                msg = await self.bot.send_message(self.chat_id, text)
                self.message_id = msg.message_id
                self._last_edit_time = time.monotonic()
            except Exception as e:
                logger.warning(f"Failed to send progress message: {e}")
            return

        # Rate limit edits
        now = time.monotonic()
        elapsed = now - self._last_edit_time
        if elapsed < MIN_EDIT_INTERVAL:
            await asyncio.sleep(MIN_EDIT_INTERVAL - elapsed)

        try:
            await self.bot.edit_message_text(
                text,
                chat_id=self.chat_id,
                message_id=self.message_id,
            )
            self._last_edit_time = time.monotonic()
        except Exception as e:
            err_msg = str(e)
            if "message is not modified" not in err_msg.lower():
                logger.warning(f"Failed to edit progress message: {e}")

    async def finish(self) -> None:
        """Stop typing and delete the status message."""
        self._stop_typing()

        if self.message_id is None:
            return

        try:
            await self.bot.delete_message(
                chat_id=self.chat_id,
                message_id=self.message_id,
            )
            logger.debug(f"Progress tracker finished for chat {self.chat_id}")
        except Exception as e:
            logger.warning(f"Failed to delete progress message: {e}")
        finally:
            self.message_id = None
