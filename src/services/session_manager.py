"""History manager for pydantic-ai — per-user message history with DB persistence."""

import json
from typing import Dict, List, Optional, Set

from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter
from pydantic_core import to_json

from ..database.repository import (
    UserRepository, UserMemoryRepository, MessageHistoryRepository,
    ConversationRepository,
)
from ..utils.config import Config
from ..utils.logger import get_logger

logger = get_logger(__name__)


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
        self._pending_context_init: Set[int] = set()

    def get_message_history(self, user_id: int) -> List[ModelMessage]:
        """Load message history from cache or DB."""
        if user_id in self._cache:
            return self._cache[user_id]

        # Load from DB
        json_str = self.history_repo.get_history_json(user_id)
        try:
            messages = ModelMessagesTypeAdapter.validate_json(json_str)
        except Exception as e:
            logger.warning(f"Failed to deserialize history for user {user_id}: {e}, starting fresh")
            messages = []

        self._cache[user_id] = messages
        return messages

    def save_message_history(self, user_id: int, messages: List[ModelMessage]) -> None:
        """Save message history with windowing (keep last N messages)."""
        max_messages = self.config.history_max_messages
        if len(messages) > max_messages:
            messages = messages[-max_messages:]

        self._cache[user_id] = messages

        # Serialize and persist to DB
        try:
            json_bytes = to_json(messages)
            self.history_repo.save_history_json(user_id, json_bytes.decode("utf-8"))
        except Exception as e:
            logger.error(f"Failed to persist history for user {user_id}: {e}", exc_info=True)

    def clear_history(self, user_id: int) -> None:
        """Clear agent message history only (cache + agent_message_history table)."""
        self._cache.pop(user_id, None)
        self.history_repo.clear_history(user_id)
        logger.info(f"Cleared agent message history for user {user_id}")

    def full_reset(self, user_id: int) -> None:
        """Full history reset: agent message history + conversation log.

        Used by /reset command and admin panel. Clears everything so
        context preservation on persona switch won't resurrect old context.
        """
        self.clear_history(user_id)
        if self.conversation_repo:
            self.conversation_repo.delete_user_conversations(user_id)
        logger.info(f"Full history reset for user {user_id}")

    def mark_context_init(self, user_id: int) -> None:
        """Mark user for context preservation on next session creation."""
        self._pending_context_init.add(user_id)
        logger.info(f"Marked user {user_id} for context preservation")

    def pop_context_init(self, user_id: int) -> bool:
        """Check and clear context init flag. Returns True if flag was set."""
        if user_id in self._pending_context_init:
            self._pending_context_init.discard(user_id)
            return True
        return False

    def close_all(self) -> None:
        """Flush all cached histories to DB on shutdown."""
        for user_id, messages in self._cache.items():
            try:
                json_bytes = to_json(messages)
                self.history_repo.save_history_json(user_id, json_bytes.decode("utf-8"))
            except Exception as e:
                logger.error(f"Failed to flush history for user {user_id}: {e}")
        count = len(self._cache)
        self._cache.clear()
        logger.info(f"Flushed {count} cached message histories to DB")
