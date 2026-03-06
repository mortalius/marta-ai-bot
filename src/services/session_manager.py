"""History manager for pydantic-ai — per-user message history with DB persistence."""

from typing import Any, Dict, List, Optional

from pydantic_ai.messages import (
    ModelMessage, ModelMessagesTypeAdapter,
    ModelRequest, ModelResponse, UserPromptPart,
    ToolCallPart, ToolReturnPart, TextPart,
)
from pydantic_core import to_json

from ..database.repository import (
    UserRepository, UserMemoryRepository, MessageHistoryRepository,
    ConversationRepository,
)
from ..utils.config import Config
from ..utils.logger import get_logger

logger = get_logger(__name__)

# Number of recent messages to keep tool data in (the rest get cleaned)
TOOL_CLEAN_KEEP_RECENT = 20


class HistoryManager:
    """Manages per-user message history (in-memory cache + DB persistence).

    Replaces SessionManager — no more subprocess management.
    """

    def __init__(
        self,
        config: Config,
        user_repo: UserRepository,
        memory_repo: UserMemoryRepository,
        history_repo: MessageHistoryRepository,
        conversation_repo: ConversationRepository = None,
    ):
        self.config = config
        self.user_repo = user_repo
        self.memory_repo = memory_repo
        self.history_repo = history_repo
        self.conversation_repo = conversation_repo
        self._cache: Dict[int, List[ModelMessage]] = {}
        self._pending_context_init: Dict[int, Dict[str, Any]] = {}

    async def get_message_history(self, user_id: int) -> List[ModelMessage]:
        """Load message history from cache or DB."""
        if user_id in self._cache:
            return self._cache[user_id]

        # Load from DB
        json_str = await self.history_repo.get_history_json(user_id)
        try:
            messages = ModelMessagesTypeAdapter.validate_json(json_str)
        except Exception as e:
            logger.warning(f"Failed to deserialize history for user {user_id}: {e}, starting fresh")
            messages = []

        # Sanitize: ensure history starts at a valid boundary (no orphaned tool results)
        if messages and not self._is_valid_start(messages[0]):
            start = self._find_valid_start(messages, 0)
            if start > 0:
                logger.warning(f"Skipped {start} orphaned messages at start of history for user {user_id}")
                messages = messages[start:]

        self._cache[user_id] = messages
        return messages

    @staticmethod
    def _is_valid_start(msg: ModelMessage) -> bool:
        """Check if a message is a valid conversation start point.

        A valid start is a ModelRequest containing a UserPromptPart —
        i.e. a genuine user message, not an orphaned tool result.
        """
        return isinstance(msg, ModelRequest) and any(
            isinstance(p, UserPromptPart) for p in msg.parts
        )

    @classmethod
    def _find_valid_start(cls, messages: List[ModelMessage], ideal_start: int) -> int:
        """Find the nearest valid start index by scanning backward from ideal_start.

        Scans backward to include the full tool exchange, preserving maximum
        context. Falls back to scanning forward if no clean boundary is found
        behind (shouldn't happen in practice).
        """
        # Already a valid start?
        if ideal_start < len(messages) and cls._is_valid_start(messages[ideal_start]):
            return ideal_start

        # Scan backward — keeps MORE messages to land on clean boundary
        for i in range(ideal_start - 1, -1, -1):
            if cls._is_valid_start(messages[i]):
                return i

        # Fallback: scan forward — drops orphaned prefix
        for i in range(ideal_start + 1, len(messages)):
            if cls._is_valid_start(messages[i]):
                return i

        return ideal_start

    @staticmethod
    def _clean_tool_parts(messages: List[ModelMessage]) -> List[ModelMessage]:
        """Remove ToolCallPart/ToolReturnPart from old messages to save tokens.

        Keeps tool parts in the most recent TOOL_CLEAN_KEEP_RECENT messages.
        For older messages:
        - ModelResponse: remove ToolCallPart, keep TextPart/ThinkingPart
        - ModelRequest: remove ToolReturnPart/RetryPromptPart, keep UserPromptPart
        Drops messages that become empty after cleaning.
        """
        if len(messages) <= TOOL_CLEAN_KEEP_RECENT:
            return messages

        boundary = len(messages) - TOOL_CLEAN_KEEP_RECENT
        cleaned = []

        for i, msg in enumerate(messages):
            if i >= boundary:
                cleaned.append(msg)
                continue

            if isinstance(msg, ModelResponse):
                text_parts = [p for p in msg.parts if isinstance(p, TextPart) and p.content.strip()]
                if text_parts:
                    cleaned_msg = ModelResponse(
                        parts=text_parts,
                        usage=msg.usage,
                        model_name=msg.model_name,
                        timestamp=msg.timestamp,
                    )
                    cleaned.append(cleaned_msg)

            elif isinstance(msg, ModelRequest):
                kept_parts = [
                    p for p in msg.parts
                    if isinstance(p, UserPromptPart)
                ]
                if kept_parts:
                    cleaned_msg = ModelRequest(parts=kept_parts, instructions=msg.instructions)
                    cleaned.append(cleaned_msg)

            else:
                cleaned.append(msg)

        return cleaned

    async def save_message_history(self, user_id: int, messages: List[ModelMessage]) -> None:
        """Save message history with windowing (keep last N messages).

        Cleans tool parts from old messages first, then trims from the beginning,
        adjusting the cut point to land on a clean boundary (a ModelRequest with
        UserPromptPart) so that no orphaned tool_result blocks are left.
        """
        # Clean tool parts from old messages first
        messages = self._clean_tool_parts(messages)

        max_messages = self.config.history_max_messages
        if len(messages) > max_messages:
            ideal_start = len(messages) - max_messages
            start = self._find_valid_start(messages, ideal_start)
            messages = messages[start:]

        self._cache[user_id] = messages

        # Serialize and persist to DB
        try:
            json_bytes = to_json(messages)
            await self.history_repo.save_history_json(user_id, json_bytes.decode("utf-8"))
        except Exception as e:
            logger.error(f"Failed to persist history for user {user_id}: {e}", exc_info=True)

    async def clear_history(self, user_id: int) -> None:
        """Clear agent message history only (cache + agent_message_history table)."""
        self._cache.pop(user_id, None)
        await self.history_repo.clear_history(user_id)
        logger.info(f"Cleared agent message history for user {user_id}")

    async def full_reset(self, user_id: int) -> None:
        """Full history reset: agent message history + conversation log.

        Used by /reset command and admin panel. Clears everything so
        context preservation on persona switch won't resurrect old context.
        """
        await self.clear_history(user_id)
        if self.conversation_repo:
            await self.conversation_repo.delete_user_conversations(user_id)
        logger.info(f"Full history reset for user {user_id}")

    def mark_context_init(self, user_id: int, old_persona: str = "marta", new_persona: str = "marta") -> None:
        """Mark user for context preservation with persona transition info."""
        self._pending_context_init[user_id] = {
            "old_persona": old_persona,
            "new_persona": new_persona,
        }
        logger.info(f"Marked user {user_id} for context preservation: {old_persona} → {new_persona}")

    def pop_context_init(self, user_id: int) -> Optional[Dict[str, Any]]:
        """Check and clear context init flag. Returns transition info or None."""
        return self._pending_context_init.pop(user_id, None)

    async def close_all(self) -> None:
        """Flush all cached histories to DB on shutdown."""
        for user_id, messages in self._cache.items():
            try:
                json_bytes = to_json(messages)
                await self.history_repo.save_history_json(user_id, json_bytes.decode("utf-8"))
            except Exception as e:
                logger.error(f"Failed to flush history for user {user_id}: {e}")
        count = len(self._cache)
        self._cache.clear()
        logger.info(f"Flushed {count} cached message histories to DB")
