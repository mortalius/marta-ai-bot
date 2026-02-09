"""
Conversation service for orchestrating AI conversations with context and insights.

This service is the main orchestrator that brings together Claude AI client,
memory retrieval, context building, and insight generation to create
personalized, context-aware conversations.
"""

import asyncio
from typing import Dict, Optional, Any
from sqlalchemy.orm import Session

from ..ai.claude_client import ClaudeClient, Message
from ..ai.context_manager import ContextManager
from ..ai.prompts import CONVERSATION_SYSTEM_PROMPT
from ..services.memory_service import MemoryService
from ..services.insight_service import InsightService
from ..tools.base import ToolRegistry
from ..tools.insights import _InsightToolMixin
from ..database.repository import (
    ConversationRepository,
    UserRepository,
)
from ..utils.logger import get_logger
from ..utils.config import Config

logger = get_logger(__name__)


class ConversationService:
    """
    Main conversation orchestration service.

    This service coordinates all components to provide intelligent,
    context-aware conversations:
    - Retrieves conversation history and user insights
    - Builds rich context for AI interactions
    - Manages Claude API calls with proper error handling
    - Stores conversation messages with metadata
    - Triggers insight generation when appropriate
    """

    def __init__(
        self,
        session: Session,
        config: Config,
        claude_client: ClaudeClient,
        memory_service: MemoryService,
        insight_service: InsightService,
        context_manager: ContextManager,
        tool_registry: Optional[ToolRegistry] = None,
    ):
        """
        Initialize the conversation service.

        Args:
            session: SQLAlchemy database session
            config: Application configuration
            claude_client: Claude API client instance
            memory_service: Memory service instance
            insight_service: Insight service instance
            context_manager: Context manager instance
            tool_registry: Optional tool registry for tool use
        """
        self.session = session
        self.config = config
        self.claude_client = claude_client
        self.memory_service = memory_service
        self.insight_service = insight_service
        self.context_manager = context_manager
        self.tool_registry = tool_registry

        # Initialize repositories
        self.conversation_repo = ConversationRepository(session)
        self.user_repo = UserRepository(session)

        logger.info("ConversationService initialized")

    def _set_tool_user_context(
        self,
        user_id: int,
        username: Optional[str],
        notify: Optional[Any] = None,
    ) -> None:
        """Set current user context on insight tools."""
        if not self.tool_registry:
            return
        for name in self.tool_registry.get_tool_names():
            tool = self.tool_registry.get_tool(name)
            if isinstance(tool, _InsightToolMixin):
                tool.set_user_context(user_id, username, notify=notify)

    def _clear_tool_user_context(self) -> None:
        """Clear user context from insight tools after the request."""
        if not self.tool_registry:
            return
        for name in self.tool_registry.get_tool_names():
            tool = self.tool_registry.get_tool(name)
            if isinstance(tool, _InsightToolMixin):
                tool.clear_user_context()

    async def process_message(
        self,
        user_id: int,
        message: str,
        username: Optional[str] = None,
        user_context: Optional[Dict[str, Any]] = None,
        notification_callback: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Process a user message and generate an AI response (async).

        This is the main entry point for handling user messages. It:
        1. Ensures user exists in database
        2. Retrieves conversation history and insights
        3. Builds context for the AI
        4. Generates response using Claude
        5. Stores both user message and response
        6. Checks if insights should be generated

        Args:
            user_id: Telegram user ID
            message: User's message text
            username: Telegram username (optional)
            user_context: Additional user context (first_name, etc.)

        Returns:
            Dictionary containing:
                - response: AI response text
                - tokens_used: Token count for this interaction
                - insights_generated: Whether insights were generated
                - context_used: Context information used in generation
        """
        logger.info(f"Processing message from user {user_id}")

        try:
            # Ensure user exists, persist name from Telegram
            first_name = user_context.get("first_name") if user_context else None
            last_name = user_context.get("last_name") if user_context else None
            user = self.user_repo.get_or_create_user(
                user_id, username,
                first_name=first_name, last_name=last_name,
            )

            # Retrieve memory context
            memory_context = self.memory_service.build_memory_context(
                user_id=user_id,
                message_limit=self.config.max_conversation_history,
                min_confidence=self.config.min_confidence_score,
            )

            # Extract components from memory
            conversation_history = memory_context.get("history", [])
            active_insights = memory_context.get("insights", {})
            user_info = memory_context.get("user_info") or user_context

            # Build system context
            system_context = self.context_manager.build_system_context(
                active_insights=active_insights,
                user_context=user_info,
            )

            # Construct full system prompt
            if system_context:
                system_prompt = f"{CONVERSATION_SYSTEM_PROMPT}\n\n{system_context}"
            else:
                system_prompt = CONVERSATION_SYSTEM_PROMPT

            # Convert conversation history to Message format
            message_history = []
            if conversation_history:
                for msg in conversation_history:
                    message_history.append(
                        Message(role=msg["role"], content=msg["content"])
                    )

            logger.debug(
                f"Calling Claude with {len(message_history)} history messages "
                f"and {len(active_insights)} insight categories"
            )

            # Call Claude API (async) — with tools if available
            if self.tool_registry and len(self.tool_registry) > 0:
                # Inject user context into GenerateInsightsTool so it knows
                # which user is chatting (the tool schema has no user_id param).
                self._set_tool_user_context(user_id, username, notify=notification_callback)
                try:
                    response = await self.claude_client.send_message_with_tools(
                        message=message,
                        tool_registry=self.tool_registry,
                        system_prompt=system_prompt,
                        conversation_history=message_history,
                    )
                finally:
                    self._clear_tool_user_context()
            else:
                response = await self.claude_client.send_message(
                    message=message,
                    system_prompt=system_prompt,
                    conversation_history=message_history,
                )

            # Store user message
            self.conversation_repo.add_message(
                user_id=user_id,
                username=username,
                message_role="user",
                message_content=message,
                tokens_used=response.input_tokens,
            )

            # Store assistant response
            self.conversation_repo.add_message(
                user_id=user_id,
                username=username,
                message_role="assistant",
                message_content=response.content,
                tokens_used=response.output_tokens,
            )

            # Update user activity
            self.user_repo.update_user_activity(user_id)

            # Check if insights should be generated (non-blocking)
            insights_triggered = False
            if self.memory_service.should_generate_insights(user_id, self.config.insight_generation_frequency):
                logger.info(
                    f"Triggering background insight generation for user {user_id} "
                    f"after message processing"
                )
                asyncio.create_task(
                    self._generate_insights_background(
                        user_id, username, notification_callback
                    )
                )
                insights_triggered = True

            logger.info(
                f"Processed message for user {user_id}: "
                f"response_length={len(response.content)}, "
                f"tokens={response.input_tokens + response.output_tokens}, "
                f"insights_triggered={insights_triggered}"
            )

            return {
                "response": response.content,
                "tokens_used": response.input_tokens + response.output_tokens,
                "input_tokens": response.input_tokens,
                "output_tokens": response.output_tokens,
                "insights_generated": insights_triggered,
                "insight_result": None,
                "context_used": {
                    "history_messages": len(conversation_history),
                    "insight_categories": len(active_insights),
                    "total_insights": sum(
                        len(v) for v in active_insights.values()
                    )
                    if active_insights
                    else 0,
                },
            }

        except Exception as e:
            logger.error(
                f"Error processing message for user {user_id}: {e}", exc_info=True
            )
            raise

    async def _generate_insights_background(
        self,
        user_id: int,
        username: Optional[str],
        notification_callback: Optional[Any] = None,
    ) -> None:
        """Run insight generation in the background without blocking the response."""
        try:
            result = await self.insight_service.check_and_generate_insights(
                user_id, username
            )
            if result is not None and notification_callback:
                await notification_callback(
                    "I've updated my understanding of your preferences based on "
                    "our recent conversations. You can view your current insights "
                    "with /insights"
                )
        except Exception as e:
            logger.error(
                f"Background insight generation failed for user {user_id}: {e}",
                exc_info=True,
            )

    def get_conversation_summary(self, user_id: int) -> Dict[str, Any]:
        """
        Get a summary of conversation statistics for a user.

        Args:
            user_id: Telegram user ID

        Returns:
            Dictionary with conversation statistics
        """
        try:
            user = self.user_repo.get_user(user_id)
            if not user:
                return {
                    "user_id": user_id,
                    "exists": False,
                }

            # Get message count
            total_messages = self.conversation_repo.get_total_messages_count(user_id)

            # Get recent messages
            recent_messages = self.conversation_repo.get_recent_messages(user_id, 5)

            # Get insight summary
            insight_summary = self.insight_service.get_insight_summary(user_id)

            effective_frequency = (
                user.insight_generation_frequency
                if user.insight_generation_frequency is not None
                else self.config.insight_generation_frequency
            )

            return {
                "user_id": user_id,
                "exists": True,
                "username": user.username,
                "total_messages": total_messages,
                "messages_since_last_insight": user.messages_since_last_insight,
                "insight_generation_frequency": effective_frequency,
                "is_custom_frequency": user.insight_generation_frequency is not None,
                "last_message_timestamp": (
                    user.last_message_timestamp.isoformat()
                    if user.last_message_timestamp
                    else None
                ),
                "recent_message_count": len(recent_messages),
                "insight_summary": insight_summary,
                "is_active": user.is_active,
            }

        except Exception as e:
            logger.error(
                f"Error getting conversation summary for user {user_id}: {e}",
                exc_info=True,
            )
            return {
                "user_id": user_id,
                "exists": False,
                "error": str(e),
            }

    def clear_conversation_history(
        self, user_id: int, keep_recent: int = 10
    ) -> Dict[str, Any]:
        """
        Clear old conversation history for a user.

        Args:
            user_id: Telegram user ID
            keep_recent: Number of recent messages to keep

        Returns:
            Dictionary with deletion results
        """
        try:
            deleted_count = self.conversation_repo.delete_old_messages(
                user_id, keep_recent
            )

            logger.info(
                f"Cleared conversation history for user {user_id}: "
                f"{deleted_count} messages deleted, {keep_recent} kept"
            )

            return {
                "user_id": user_id,
                "messages_deleted": deleted_count,
                "messages_kept": keep_recent,
                "success": True,
            }

        except Exception as e:
            logger.error(
                f"Error clearing conversation history for user {user_id}: {e}",
                exc_info=True,
            )
            return {
                "user_id": user_id,
                "success": False,
                "error": str(e),
            }

    def reset_user_context(self, user_id: int) -> Dict[str, Any]:
        """
        Reset user context by clearing insights and resetting counters.

        Args:
            user_id: Telegram user ID

        Returns:
            Dictionary with reset results
        """
        try:
            # Deprecate all insights
            insights_deleted = self.insight_service.delete_user_insights(user_id)

            # Reset insight counter
            self.user_repo.reset_insight_counter(user_id)

            logger.info(
                f"Reset user context for user {user_id}: "
                f"{insights_deleted} insights deprecated"
            )

            return {
                "user_id": user_id,
                "insights_deprecated": insights_deleted,
                "insight_counter_reset": True,
                "success": True,
            }

        except Exception as e:
            logger.error(
                f"Error resetting user context for user {user_id}: {e}",
                exc_info=True,
            )
            return {
                "user_id": user_id,
                "success": False,
                "error": str(e),
            }

    async def force_insight_generation(
        self, user_id: int, username: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Force insight generation for a user regardless of frequency.

        Args:
            user_id: Telegram user ID
            username: Telegram username (optional)

        Returns:
            Insight generation results
        """
        try:
            logger.info(f"Force generating insights for user {user_id}")
            result = await self.insight_service.force_regenerate_insights(user_id, username)
            return result

        except Exception as e:
            logger.error(
                f"Error force generating insights for user {user_id}: {e}",
                exc_info=True,
            )
            return {
                "generated": False,
                "error": str(e),
            }

    def get_user_insights(
        self, user_id: int, category: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Get active insights for a user.

        Args:
            user_id: Telegram user ID
            category: Optional category filter

        Returns:
            Dictionary with insights organized by category
        """
        try:
            insights = self.insight_service.get_active_insights(user_id, category)
            summary = self.insight_service.get_insight_summary(user_id)

            return {
                "user_id": user_id,
                "insights": insights,
                "summary": summary,
                "success": True,
            }

        except Exception as e:
            logger.error(
                f"Error getting insights for user {user_id}: {e}", exc_info=True
            )
            return {
                "user_id": user_id,
                "success": False,
                "error": str(e),
            }

    def get_conversation_history(
        self, user_id: int, limit: int = 10
    ) -> Dict[str, Any]:
        """
        Get recent conversation history for a user.

        Args:
            user_id: Telegram user ID
            limit: Maximum number of messages to retrieve

        Returns:
            Dictionary with conversation history
        """
        try:
            history = self.memory_service.get_conversation_history(user_id, limit)

            return {
                "user_id": user_id,
                "history": history,
                "message_count": len(history),
                "success": True,
            }

        except Exception as e:
            logger.error(
                f"Error getting conversation history for user {user_id}: {e}",
                exc_info=True,
            )
            return {
                "user_id": user_id,
                "success": False,
                "error": str(e),
            }

    def health_check(self) -> Dict[str, Any]:
        """
        Perform a health check on the conversation service.

        Returns:
            Dictionary with health check results
        """
        try:
            # Check database connection
            test_user = self.user_repo.get_user(0)  # Try to query

            # Check Claude client token usage
            token_usage = self.claude_client.get_token_usage()

            return {
                "status": "healthy",
                "database_connected": True,
                "claude_client_ready": True,
                "token_usage": token_usage,
                "components": {
                    "memory_service": self.memory_service is not None,
                    "insight_service": self.insight_service is not None,
                    "context_manager": self.context_manager is not None,
                },
            }

        except Exception as e:
            logger.error(f"Health check failed: {e}", exc_info=True)
            return {
                "status": "unhealthy",
                "error": str(e),
            }


def create_conversation_service(
    session: Session,
    config: Config,
    claude_client: ClaudeClient,
    memory_service: MemoryService,
    insight_service: InsightService,
    context_manager: ContextManager,
    tool_registry: Optional[ToolRegistry] = None,
) -> ConversationService:
    """
    Factory function to create a ConversationService instance.

    Args:
        session: SQLAlchemy database session
        config: Application configuration
        claude_client: Claude API client
        memory_service: Memory service
        insight_service: Insight service
        context_manager: Context manager
        tool_registry: Optional tool registry for tool use

    Returns:
        ConversationService instance
    """
    return ConversationService(
        session=session,
        config=config,
        claude_client=claude_client,
        memory_service=memory_service,
        insight_service=insight_service,
        context_manager=context_manager,
        tool_registry=tool_registry,
    )
