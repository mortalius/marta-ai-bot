"""
Insight service for managing user insights and insight generation.

This service orchestrates the insight generation process, manages insight storage,
and provides high-level operations for working with user insights.
"""

import time
from typing import Dict, List, Optional, Any
from datetime import datetime

from ..ai.insight_generator import InsightGenerator
from ..database.repository import (
    UserRepository,
    ConversationRepository,
    InsightRepository,
    InsightGenerationLogRepository,
)
from ..utils.logger import get_logger
from ..utils.config import get_config

logger = get_logger(__name__)


class InsightService:
    """
    Service for managing user insights and coordinating insight generation.

    This service:
    - Generates insights from user conversations
    - Stores insights in the database
    - Manages insight lifecycle (create, update, deprecate)
    - Tracks insight generation statistics
    - Provides query methods for retrieving insights
    """

    def __init__(
        self,
        insight_generator: InsightGenerator,
        user_repo: UserRepository,
        conversation_repo: ConversationRepository,
        insight_repo: InsightRepository,
        log_repo: InsightGenerationLogRepository,
    ):
        """
        Initialize the insight service.

        Args:
            insight_generator: InsightGenerator instance
            user_repo: UserRepository instance
            conversation_repo: ConversationRepository instance
            insight_repo: InsightRepository instance
            log_repo: InsightGenerationLogRepository instance
        """
        self.insight_generator = insight_generator
        self.user_repo = user_repo
        self.conversation_repo = conversation_repo
        self.insight_repo = insight_repo
        self.log_repo = log_repo
        logger.info("InsightService initialized")

    async def generate_and_store_insights(
        self,
        user_id: int,
        username: Optional[str] = None,
        message_limit: int = 50,
        force: bool = False,
    ) -> Dict[str, Any]:
        """
        Generate insights for a user and store them in the database (async).

        Args:
            user_id: Telegram user ID
            username: Telegram username (optional)
            message_limit: Maximum number of recent messages to analyze
            force: If True, generate insights even if not due

        Returns:
            Dictionary with generation results and statistics

        Raises:
            ValueError: If user not found or insufficient messages
        """
        start_time = time.time()
        logger.info(
            f"Starting insight generation for user {user_id} "
            f"(force={force}, message_limit={message_limit})"
        )

        # Get or create user
        user = self.user_repo.get_or_create_user(user_id, username)

        # Check if insights should be generated
        try:
            config = get_config()
            default_freq = config.insight_generation_frequency
        except RuntimeError:
            default_freq = 10
        effective_frequency = user.insight_generation_frequency if user.insight_generation_frequency is not None else default_freq
        if not force and not self.user_repo.should_generate_insights(user_id, default_freq):
            logger.info(
                f"Insight generation not due for user {user_id}: "
                f"{user.messages_since_last_insight}/{effective_frequency} messages"
            )
            return {
                "generated": False,
                "reason": "Not due for insight generation",
                "messages_until_next": effective_frequency
                - user.messages_since_last_insight,
            }

        # Get recent messages
        messages = self.conversation_repo.get_recent_messages(user_id, message_limit)

        if not messages:
            logger.warning(f"No messages found for user {user_id}")
            raise ValueError(f"No conversation history found for user {user_id}")

        if len(messages) < 5:
            logger.warning(
                f"Insufficient messages for user {user_id}: {len(messages)} < 5"
            )
            raise ValueError(
                f"Insufficient conversation history: {len(messages)} messages (minimum 5 required)"
            )

        # Format messages for insight generator
        formatted_messages = [
            {
                "role": msg.message_role,
                "content": msg.message_content,
                "timestamp": msg.timestamp.isoformat(),
            }
            for msg in reversed(messages)  # Chronological order
        ]

        # Prepare user info
        user_info = {
            "telegram_id": user_id,
            "username": username or user.username,
        }

        try:
            # Generate insights (async)
            logger.debug(f"Calling insight generator for user {user_id}")
            new_insights = await self.insight_generator.generate_insights(
                formatted_messages, user_info=user_info
            )

            # Store insights in database
            stats = self._store_insights(user_id, new_insights)

            # Reset insight counter
            self.user_repo.reset_insight_counter(user_id)

            # Log the generation
            processing_time = time.time() - start_time
            log_entry = self.log_repo.create_log(
                user_id=user_id,
                messages_analyzed=len(messages),
                insights_created=stats["created"],
                insights_updated=stats["updated"],
                insights_deprecated=stats["deprecated"],
                processing_time_seconds=processing_time,
                tokens_used=0,  # TODO: Track tokens from insight_generator
            )

            logger.info(
                f"Insight generation completed for user {user_id} in {processing_time:.2f}s: "
                f"created={stats['created']}, updated={stats['updated']}, "
                f"deprecated={stats['deprecated']}"
            )

            return {
                "generated": True,
                "user_id": user_id,
                "messages_analyzed": len(messages),
                "insights_created": stats["created"],
                "insights_updated": stats["updated"],
                "insights_deprecated": stats["deprecated"],
                "processing_time": processing_time,
                "log_id": log_entry.id,
                "insights_by_category": stats["by_category"],
            }

        except Exception as e:
            processing_time = time.time() - start_time
            logger.error(
                f"Failed to generate insights for user {user_id} after {processing_time:.2f}s: {e}",
                exc_info=True,
            )
            raise

    def _store_insights(
        self, user_id: int, new_insights: Dict[str, List[str]]
    ) -> Dict[str, Any]:
        """
        Store or update insights in the database.

        Args:
            user_id: Telegram user ID
            new_insights: Dictionary of insights by category

        Returns:
            Dictionary with statistics about stored insights
        """
        stats = {
            "created": 0,
            "updated": 0,
            "deprecated": 0,
            "by_category": {},
        }

        # Get existing insights
        existing_insights = self.insight_repo.get_user_insights(
            user_id, active_only=True
        )
        existing_by_key = {insight.insight_key: insight for insight in existing_insights}

        # Track which keys survive this generation round
        seen_keys: set = set()

        # Process each category
        for category, insight_values in new_insights.items():
            category_created = 0
            category_updated = 0

            for idx, insight_value in enumerate(insight_values):
                # Create a unique key for this insight
                insight_key = f"{category}_{idx}"
                seen_keys.add(insight_key)

                # Check if insight already exists
                if insight_key in existing_by_key:
                    # Update existing insight
                    existing = existing_by_key[insight_key]
                    if existing.insight_value != insight_value:
                        self.insight_repo.update_insight(
                            existing.id, insight_value=insight_value
                        )
                        stats["updated"] += 1
                        category_updated += 1
                        logger.debug(
                            f"Updated insight {insight_key} for user {user_id}"
                        )
                else:
                    # Create new insight
                    try:
                        self.insight_repo.create_insight(
                            user_id=user_id,
                            category=category,
                            insight_key=insight_key,
                            insight_value=insight_value,
                            confidence_score=0.8,  # Default confidence
                        )
                        stats["created"] += 1
                        category_created += 1
                        logger.debug(
                            f"Created insight {insight_key} for user {user_id}"
                        )
                    except Exception as e:
                        logger.error(
                            f"Failed to create insight {insight_key}: {e}",
                            exc_info=True,
                        )

            stats["by_category"][category] = {
                "created": category_created,
                "updated": category_updated,
                "total": len(insight_values),
            }

        # Deprecate insights that were NOT present in the new generation
        for key, insight in existing_by_key.items():
            if key not in seen_keys:
                self.insight_repo.deprecate_insight(insight.id)
                stats["deprecated"] += 1
                logger.debug(
                    f"Deprecated insight {key} ('{insight.insight_value[:40]}...') "
                    f"for user {user_id}"
                )

        if stats["deprecated"] > 0:
            logger.info(
                f"Deprecated {stats['deprecated']} stale insights for user {user_id}"
            )

        return stats

    def get_active_insights(
        self, user_id: int, category: Optional[str] = None
    ) -> Dict[str, List[Dict[str, Any]]]:
        """
        Get active insights for a user with full metadata.

        Args:
            user_id: Telegram user ID
            category: Optional category filter

        Returns:
            Dictionary mapping categories to lists of insight dicts
            with key, value, confidence fields
        """
        if category:
            insights = self.insight_repo.get_insights_by_category(
                user_id, category, active_only=True
            )
        else:
            insights = self.insight_repo.get_user_insights(user_id, active_only=True)

        # Format insights by category with full metadata
        formatted = {}
        for insight in insights:
            if insight.category not in formatted:
                formatted[insight.category] = []
            formatted[insight.category].append({
                "key": insight.insight_key,
                "value": insight.insight_value,
                "confidence": insight.confidence_score,
            })

        return formatted

    def get_insight_summary(self, user_id: int) -> Dict[str, Any]:
        """
        Get a summary of insights for a user.

        Args:
            user_id: Telegram user ID

        Returns:
            Dictionary with insight counts by category and total statistics
        """
        # Get insight counts by category
        category_counts = self.insight_repo.get_insights_summary(user_id)

        # Get total active insights
        total_active = sum(category_counts.values())

        # Get last generation time
        last_generation = self.log_repo.get_last_generation_time(user_id)

        # Get generation statistics
        generation_stats = self.log_repo.get_total_statistics(user_id)

        return {
            "total_active_insights": total_active,
            "insights_by_category": category_counts,
            "last_generation": last_generation.isoformat() if last_generation else None,
            "generation_statistics": generation_stats,
        }

    def deprecate_outdated_insights(
        self, user_id: int, category: Optional[str] = None, age_days: int = 30
    ) -> int:
        """
        Deprecate insights that haven't been updated in a specified time period.

        Args:
            user_id: Telegram user ID
            category: Optional category filter
            age_days: Number of days after which insights are considered outdated

        Returns:
            Number of insights deprecated
        """
        from datetime import timedelta

        cutoff_date = datetime.utcnow() - timedelta(days=age_days)

        # Get insights to deprecate
        if category:
            insights = self.insight_repo.get_insights_by_category(
                user_id, category, active_only=True
            )
        else:
            insights = self.insight_repo.get_user_insights(user_id, active_only=True)

        deprecated_count = 0
        for insight in insights:
            if insight.last_updated < cutoff_date:
                self.insight_repo.deprecate_insight(insight.id)
                deprecated_count += 1
                logger.debug(
                    f"Deprecated insight {insight.id} for user {user_id} "
                    f"(age: {(datetime.utcnow() - insight.last_updated).days} days)"
                )

        if deprecated_count > 0:
            logger.info(
                f"Deprecated {deprecated_count} outdated insights for user {user_id}"
            )

        return deprecated_count

    async def check_and_generate_insights(
        self, user_id: int, username: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Check if insights should be generated and generate them if needed (async).

        This is a convenience method that checks the generation frequency
        and only generates insights if the threshold is met.

        Args:
            user_id: Telegram user ID
            username: Telegram username (optional)

        Returns:
            Generation results dictionary or None if not generated
        """
        try:
            config = get_config()
            default_freq = config.insight_generation_frequency
        except RuntimeError:
            default_freq = 10
        if self.user_repo.should_generate_insights(user_id, default_freq):
            try:
                return await self.generate_and_store_insights(user_id, username)
            except Exception as e:
                logger.error(
                    f"Failed to generate insights for user {user_id}: {e}",
                    exc_info=True,
                )
                return None
        return None

    def get_high_confidence_insights(
        self, user_id: int, min_confidence: float = 0.7
    ) -> Dict[str, List[str]]:
        """
        Get high-confidence insights for a user.

        Args:
            user_id: Telegram user ID
            min_confidence: Minimum confidence score threshold

        Returns:
            Dictionary mapping categories to lists of high-confidence insight values
        """
        insights = self.insight_repo.get_high_confidence_insights(
            user_id, min_confidence
        )

        # Format by category
        formatted = {}
        for insight in insights:
            if insight.category not in formatted:
                formatted[insight.category] = []
            formatted[insight.category].append(insight.insight_value)

        return formatted

    def delete_user_insights(self, user_id: int) -> int:
        """
        Delete all insights for a user (mark as deprecated).

        Args:
            user_id: Telegram user ID

        Returns:
            Number of insights deprecated
        """
        insights = self.insight_repo.get_user_insights(user_id, active_only=True)

        count = 0
        for insight in insights:
            self.insight_repo.deprecate_insight(insight.id)
            count += 1

        logger.info(f"Deleted (deprecated) {count} insights for user {user_id}")
        return count

    def forget_insight_by_text(self, user_id: int, search_text: str) -> List[str]:
        """
        Find and deprecate active insights matching a text query.

        Performs case-insensitive substring search against insight values.

        Args:
            user_id: Telegram user ID
            search_text: Text to search for in insight values

        Returns:
            List of insight values that were deprecated
        """
        insights = self.insight_repo.get_user_insights(user_id, active_only=True)
        needle = search_text.lower()

        removed = []
        for insight in insights:
            if needle in insight.insight_value.lower():
                self.insight_repo.deprecate_insight(insight.id)
                removed.append(insight.insight_value)
                logger.info(
                    f"Forgot insight {insight.id} for user {user_id}: "
                    f"'{insight.insight_value[:60]}'"
                )

        return removed

    def forget_insights_by_keys(self, user_id: int, keys: List[str]) -> List[str]:
        """
        Deprecate specific insights by their keys.

        Args:
            user_id: Telegram user ID
            keys: List of insight_key values to deprecate

        Returns:
            List of insight values that were deprecated
        """
        removed = []
        for key in keys:
            insight = self.insight_repo.get_insight_by_key(
                user_id, key, active_only=True
            )
            if insight:
                self.insight_repo.deprecate_insight(insight.id)
                removed.append(insight.insight_value)
                logger.info(
                    f"Forgot insight {insight.id} ({key}) for user {user_id}: "
                    f"'{insight.insight_value[:60]}'"
                )
        return removed

    def get_insights_for_conversation(
        self, user_id: int, max_per_category: int = 5
    ) -> Dict[str, List[str]]:
        """
        Get insights formatted for use in conversation context.

        This returns a limited number of the most relevant insights per category
        to avoid overwhelming the conversation context.

        Args:
            user_id: Telegram user ID
            max_per_category: Maximum number of insights per category

        Returns:
            Dictionary mapping categories to lists of insight values (limited)
        """
        all_insights = self.get_active_insights(user_id)

        # Limit insights per category
        limited_insights = {}
        for category, values in all_insights.items():
            # Take the most recent ones (they're already sorted by last_updated desc)
            limited_insights[category] = values[:max_per_category]

        return limited_insights

    async def force_regenerate_insights(
        self, user_id: int, username: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Force regeneration of insights regardless of the frequency setting.

        Args:
            user_id: Telegram user ID
            username: Telegram username (optional)

        Returns:
            Generation results dictionary
        """
        logger.info(f"Force regenerating insights for user {user_id}")
        return await self.generate_and_store_insights(
            user_id, username, force=True
        )

    def get_generation_logs(
        self, user_id: int, limit: int = 10
    ) -> List[Dict[str, Any]]:
        """
        Get recent insight generation logs for a user.

        Args:
            user_id: Telegram user ID
            limit: Maximum number of logs to retrieve

        Returns:
            List of log dictionaries
        """
        logs = self.log_repo.get_recent_logs(user_id, limit)

        return [
            {
                "id": log.id,
                "timestamp": log.generation_timestamp.isoformat(),
                "messages_analyzed": log.messages_analyzed,
                "insights_created": log.insights_created,
                "insights_updated": log.insights_updated,
                "insights_deprecated": log.insights_deprecated,
                "processing_time": log.processing_time_seconds,
                "tokens_used": log.tokens_used,
            }
            for log in logs
        ]
