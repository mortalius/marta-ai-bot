"""
Context manager for building conversation context.

This module provides functionality to build rich conversation context from
message history, user insights, and user information for Claude AI interactions.
"""

from datetime import datetime, timezone
from typing import Dict, List, Optional, Any
from ..utils.logger import get_logger
from ..utils.config import get_config

logger = get_logger(__name__)


class ContextManager:
    """
    Manages conversation context building for AI interactions.

    Responsible for assembling context from message history, user insights,
    and other relevant information, while respecting token limits.
    """

    def __init__(self, max_context_messages: Optional[int] = None):
        """
        Initialize the context manager.

        Args:
            max_context_messages: Maximum number of messages to include in context.
                                 If None, uses config value (default 30).
        """
        try:
            config = get_config()
            self.max_context_messages = max_context_messages or config.max_conversation_history
        except RuntimeError:
            # Config not initialized, use default
            self.max_context_messages = max_context_messages or 30

        logger.info(f"ContextManager initialized with max_context_messages={self.max_context_messages}")

    def build_conversation_context(
        self,
        user_message: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        active_insights: Optional[Dict[str, List[str]]] = None,
        user_context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Build comprehensive conversation context for AI.

        Args:
            user_message: The current message from the user
            conversation_history: List of previous messages with 'role' and 'content' keys
            active_insights: Structured insights about the user (preferences, goals, etc.)
            user_context: Additional context about the user (name, username, etc.)

        Returns:
            Dictionary containing:
                - 'user_message': The current user message
                - 'history': Formatted conversation history (limited by max_context_messages)
                - 'insights': Formatted insights for personalization
                - 'user_info': User context information
                - 'history_count': Number of messages in history
        """
        logger.debug(f"Building conversation context for message: {user_message[:50]}...")

        # Limit conversation history to max_context_messages
        limited_history = self._limit_conversation_history(conversation_history)

        # Format insights for context
        formatted_insights = self._format_insights_for_context(active_insights)

        # Format user info
        formatted_user_info = self._format_user_info(user_context)

        context = {
            'user_message': user_message,
            'history': limited_history,
            'insights': formatted_insights,
            'user_info': formatted_user_info,
            'history_count': len(limited_history) if limited_history else 0,
        }

        logger.debug(
            f"Context built: {context['history_count']} history messages, "
            f"{len(formatted_insights) if formatted_insights else 0} insight categories"
        )

        return context

    def _limit_conversation_history(
        self,
        history: Optional[List[Dict[str, str]]]
    ) -> Optional[List[Dict[str, str]]]:
        """
        Limit conversation history to max_context_messages.

        Args:
            history: List of message dictionaries with 'role' and 'content'

        Returns:
            Limited list of messages (most recent first), or None if no history
        """
        if not history:
            return None

        # Take the most recent messages up to the limit
        if len(history) > self.max_context_messages:
            limited = history[-self.max_context_messages:]
            logger.debug(
                f"Limited conversation history from {len(history)} to "
                f"{len(limited)} messages"
            )
            return limited

        return history

    def _format_insights_for_context(
        self,
        insights: Optional[Dict[str, List[str]]]
    ) -> Optional[Dict[str, List[str]]]:
        """
        Format insights for inclusion in context.

        Filters and prioritizes insights to keep context concise.

        Args:
            insights: Dictionary of insight categories and their values

        Returns:
            Formatted insights dictionary, or None if no insights
        """
        if not insights:
            return None

        formatted = {}

        # Priority categories and their max items
        priority_config = {
            'preferences': 5,
            'goals': 3,
            'communication_patterns': 3,
            'learning_style': 3,
            'pain_points': 3,
            'recurring_topics': 5,
            'personal_context': 3,
        }

        for category, max_items in priority_config.items():
            if category in insights and insights[category]:
                # Take top N items for this category
                formatted[category] = insights[category][:max_items]

        if formatted:
            total_items = sum(len(items) for items in formatted.values())
            logger.debug(
                f"Formatted {len(formatted)} insight categories with "
                f"{total_items} total items"
            )
            return formatted

        return None

    def _format_user_info(
        self,
        user_context: Optional[Dict[str, Any]]
    ) -> Optional[Dict[str, str]]:
        """
        Format user information for context.

        Args:
            user_context: Dictionary containing user information

        Returns:
            Formatted user info dictionary, or None if no context
        """
        if not user_context:
            return None

        formatted = {}

        # Extract relevant fields
        if user_context.get('username'):
            formatted['username'] = user_context['username']

        if user_context.get('first_name'):
            formatted['first_name'] = user_context['first_name']

        if user_context.get('user_id'):
            formatted['user_id'] = str(user_context['user_id'])

        return formatted if formatted else None

    def build_system_context(
        self,
        active_insights: Optional[Dict[str, List[str]]] = None,
        user_context: Optional[Dict[str, Any]] = None,
    ) -> str:
        """
        Build system-level context string for AI prompts.

        Creates a formatted string containing user insights and info
        suitable for inclusion in system prompts.

        Args:
            active_insights: Structured insights about the user
            user_context: Additional context about the user

        Returns:
            Formatted context string
        """
        context_parts = []

        # Add current datetime
        now = datetime.now(timezone.utc)
        context_parts.append(f"Current Date and Time (UTC): {now.strftime('%Y-%m-%d %H:%M:%S %Z')}")

        # Add user info section
        if user_context:
            user_info = []
            if user_context.get('username'):
                user_info.append(f"Username: @{user_context['username']}")
            if user_context.get('first_name'):
                full_name = user_context['first_name']
                if user_context.get('last_name'):
                    full_name += f" {user_context['last_name']}"
                user_info.append(f"Name: {full_name}")

            if user_info:
                context_parts.append("User Information:\n" + "\n".join(user_info))

        # Add insights section
        if active_insights:
            insights_info = []

            if active_insights.get('preferences'):
                prefs = active_insights['preferences'][:5]
                if prefs:
                    insights_info.append("Preferences: " + "; ".join(prefs))

            if active_insights.get('goals'):
                goals = active_insights['goals'][:3]
                if goals:
                    insights_info.append("Goals: " + "; ".join(goals))

            if active_insights.get('communication_patterns'):
                patterns = active_insights['communication_patterns'][:3]
                if patterns:
                    insights_info.append("Communication Style: " + "; ".join(patterns))

            if active_insights.get('learning_style'):
                styles = active_insights['learning_style'][:3]
                if styles:
                    insights_info.append("Learning Style: " + "; ".join(styles))

            if active_insights.get('pain_points'):
                pain_points = active_insights['pain_points'][:3]
                if pain_points:
                    insights_info.append("Current Challenges: " + "; ".join(pain_points))

            if active_insights.get('recurring_topics'):
                topics = active_insights['recurring_topics'][:5]
                if topics:
                    insights_info.append("Interests: " + "; ".join(topics))

            if insights_info:
                context_parts.append(
                    "User Insights (for personalization):\n" + "\n".join(insights_info)
                )

        if context_parts:
            result = "\n\n".join(context_parts)
            logger.debug(f"Built system context with {len(context_parts)} sections")
            return result

        return ""



# Convenience function for creating context manager
def create_context_manager(max_messages: Optional[int] = None) -> ContextManager:
    """
    Create a new ContextManager instance.

    Args:
        max_messages: Maximum number of messages to include in context

    Returns:
        ContextManager instance
    """
    return ContextManager(max_context_messages=max_messages)
