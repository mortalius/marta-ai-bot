"""
Memory service for retrieving and formatting conversation history and insights.

This module provides high-level services for accessing conversation memory,
including message history retrieval, insight formatting, and context preparation
for AI interactions.
"""

from typing import Dict, List, Optional, Any
from datetime import datetime
from sqlalchemy.orm import Session

from ..database.repository import (
    ConversationRepository,
    InsightRepository,
    UserRepository,
)
from ..utils.logger import get_logger
from ..utils.config import get_config

logger = get_logger(__name__)


class MemoryService:
    """
    Service for managing conversation memory and insights.

    Provides methods to retrieve, format, and prepare conversation history
    and user insights for context building in AI interactions.
    """

    def __init__(self, session: Session):
        """
        Initialize the memory service.

        Args:
            session: SQLAlchemy database session
        """
        self.session = session
        self.conversation_repo = ConversationRepository(session)
        self.insight_repo = InsightRepository(session)
        self.user_repo = UserRepository(session)

        logger.info("MemoryService initialized")

    def get_conversation_history(
        self,
        user_id: int,
        limit: Optional[int] = None
    ) -> List[Dict[str, str]]:
        """
        Retrieve formatted conversation history for a user.

        Args:
            user_id: Telegram user ID
            limit: Maximum number of messages to retrieve (uses config default if None)

        Returns:
            List of message dictionaries with 'role' and 'content' keys,
            ordered chronologically (oldest first)
        """
        try:
            # Use config default if limit not specified
            if limit is None:
                try:
                    config = get_config()
                    limit = config.max_conversation_history
                except RuntimeError:
                    limit = 10  # Fallback default

            history = self.conversation_repo.get_conversation_history(user_id, limit)

            logger.debug(
                f"Retrieved {len(history)} messages from conversation history "
                f"for user {user_id}"
            )

            return history

        except Exception as e:
            logger.error(f"Error retrieving conversation history for user {user_id}: {e}")
            return []

    def get_recent_messages_with_metadata(
        self,
        user_id: int,
        limit: int = 10
    ) -> List[Dict[str, Any]]:
        """
        Retrieve recent messages with full metadata.

        Args:
            user_id: Telegram user ID
            limit: Maximum number of messages to retrieve

        Returns:
            List of message dictionaries with role, content, timestamp, and tokens
        """
        try:
            messages = self.conversation_repo.get_recent_messages(user_id, limit)

            # Reverse to get chronological order (oldest first)
            messages.reverse()

            formatted_messages = []
            for msg in messages:
                formatted_messages.append({
                    'role': msg.message_role,
                    'content': msg.message_content,
                    'timestamp': msg.timestamp.isoformat() if msg.timestamp else None,
                    'tokens_used': msg.tokens_used,
                })

            logger.debug(
                f"Retrieved {len(formatted_messages)} messages with metadata "
                f"for user {user_id}"
            )

            return formatted_messages

        except Exception as e:
            logger.error(
                f"Error retrieving messages with metadata for user {user_id}: {e}"
            )
            return []

    def get_active_insights(
        self,
        user_id: int,
        min_confidence: float = 0.0
    ) -> Dict[str, List[str]]:
        """
        Retrieve and format active insights for a user.

        Args:
            user_id: Telegram user ID
            min_confidence: Minimum confidence score threshold (0.0 to 1.0)

        Returns:
            Dictionary with insight categories as keys and lists of insight values
            Structured for easy inclusion in AI prompts
        """
        try:
            # Get all active insights
            insights = self.insight_repo.get_user_insights(user_id, active_only=True)

            # Filter by confidence and group by category
            formatted_insights = {
                'preferences': [],
                'goals': [],
                'communication_patterns': [],
                'personal_context': [],
                'recurring_topics': [],
                'learning_style': [],
                'pain_points': [],
            }

            for insight in insights:
                if insight.confidence_score >= min_confidence:
                    category = insight.category
                    if category in formatted_insights:
                        formatted_insights[category].append(insight.insight_value)

            # Remove empty categories
            formatted_insights = {
                k: v for k, v in formatted_insights.items() if v
            }

            total_insights = sum(len(v) for v in formatted_insights.values())
            logger.debug(
                f"Retrieved {total_insights} active insights across "
                f"{len(formatted_insights)} categories for user {user_id}"
            )

            return formatted_insights

        except Exception as e:
            logger.error(f"Error retrieving active insights for user {user_id}: {e}")
            return {}

    def get_insights_by_category(
        self,
        user_id: int,
        category: str,
        active_only: bool = True
    ) -> List[Dict[str, Any]]:
        """
        Retrieve insights for a specific category.

        Args:
            user_id: Telegram user ID
            category: Insight category to retrieve
            active_only: Whether to return only active insights

        Returns:
            List of insight dictionaries with full details
        """
        try:
            insights = self.insight_repo.get_insights_by_category(
                user_id, category, active_only
            )

            formatted = []
            for insight in insights:
                formatted.append({
                    'id': insight.id,
                    'key': insight.insight_key,
                    'value': insight.insight_value,
                    'confidence': insight.confidence_score,
                    'category': insight.category,
                    'first_observed': insight.first_observed.isoformat(),
                    'last_updated': insight.last_updated.isoformat(),
                    'version': insight.version,
                })

            logger.debug(
                f"Retrieved {len(formatted)} insights in category '{category}' "
                f"for user {user_id}"
            )

            return formatted

        except Exception as e:
            logger.error(
                f"Error retrieving insights for category '{category}' "
                f"for user {user_id}: {e}"
            )
            return []

    def get_user_context(self, user_id: int) -> Optional[Dict[str, Any]]:
        """
        Retrieve user context information.

        Args:
            user_id: Telegram user ID

        Returns:
            Dictionary with user information, or None if user not found
        """
        try:
            user = self.user_repo.get_user(user_id)

            if not user:
                logger.warning(f"User {user_id} not found")
                return None

            context = {
                'user_id': user.user_id,
                'username': user.username,
                'first_name': user.first_name,
                'last_name': user.last_name,
                'total_messages': user.total_messages,
                'last_message_timestamp': (
                    user.last_message_timestamp.isoformat()
                    if user.last_message_timestamp else None
                ),
                'is_active': user.is_active,
                'messages_since_last_insight': user.messages_since_last_insight,
            }

            logger.debug(f"Retrieved user context for user {user_id}")
            return context

        except Exception as e:
            logger.error(f"Error retrieving user context for user {user_id}: {e}")
            return None

    def build_memory_context(
        self,
        user_id: int,
        message_limit: Optional[int] = None,
        min_confidence: float = 0.5
    ) -> Dict[str, Any]:
        """
        Build comprehensive memory context for a user.

        Combines conversation history, insights, and user information
        into a single context dictionary.

        Args:
            user_id: Telegram user ID
            message_limit: Maximum number of messages to include
            min_confidence: Minimum confidence for insights

        Returns:
            Dictionary containing:
                - 'history': Conversation history
                - 'insights': Active insights
                - 'user_info': User context
                - 'stats': Statistics about the memory
        """
        try:
            # Retrieve all components
            history = self.get_conversation_history(user_id, message_limit)
            insights = self.get_active_insights(user_id, min_confidence)
            user_info = self.get_user_context(user_id)

            # Calculate statistics
            total_insights = sum(len(v) for v in insights.values()) if insights else 0
            stats = {
                'message_count': len(history),
                'insight_count': total_insights,
                'insight_categories': len(insights) if insights else 0,
            }

            context = {
                'history': history,
                'insights': insights,
                'user_info': user_info,
                'stats': stats,
            }

            logger.info(
                f"Built memory context for user {user_id}: "
                f"{stats['message_count']} messages, {stats['insight_count']} insights"
            )

            return context

        except Exception as e:
            logger.error(f"Error building memory context for user {user_id}: {e}")
            return {
                'history': [],
                'insights': {},
                'user_info': None,
                'stats': {'message_count': 0, 'insight_count': 0, 'insight_categories': 0},
            }

    def get_insight_summary(self, user_id: int) -> Dict[str, int]:
        """
        Get summary statistics of insights for a user.

        Args:
            user_id: Telegram user ID

        Returns:
            Dictionary with insight counts by category
        """
        try:
            summary = self.insight_repo.get_insights_summary(user_id)
            logger.debug(f"Retrieved insight summary for user {user_id}: {summary}")
            return summary

        except Exception as e:
            logger.error(f"Error retrieving insight summary for user {user_id}: {e}")
            return {}

    def should_generate_insights(self, user_id: int, default_frequency: int = 10) -> bool:
        """
        Check if insights should be generated for a user.

        Args:
            user_id: Telegram user ID
            default_frequency: Global default frequency from config

        Returns:
            True if insights should be generated, False otherwise
        """
        try:
            return self.user_repo.should_generate_insights(user_id, default_frequency)

        except Exception as e:
            logger.error(
                f"Error checking insight generation status for user {user_id}: {e}"
            )
            return False

    def get_messages_for_insight_generation(
        self,
        user_id: int,
        limit: int = 50
    ) -> List[Dict[str, Any]]:
        """
        Retrieve messages formatted for insight generation.

        Args:
            user_id: Telegram user ID
            limit: Maximum number of messages to retrieve

        Returns:
            List of message dictionaries with role, content, and timestamp
        """
        return self.get_recent_messages_with_metadata(user_id, limit)


# Convenience function for creating memory service
def create_memory_service(session: Session) -> MemoryService:
    """
    Create a new MemoryService instance.

    Args:
        session: SQLAlchemy database session

    Returns:
        MemoryService instance
    """
    return MemoryService(session)
