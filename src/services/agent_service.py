"""Agent service — main orchestrator using pydantic-ai."""

import asyncio
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from pydantic_ai import Agent, UsageLimits
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import BinaryContent, ModelMessage, ModelResponse, ToolCallPart
from sqlalchemy import update, func

from ..ai.deps import BotDeps
from .progress_tracker import ToolProgressTracker
from .session_manager import HistoryManager
from ..database.models import Conversation, User
from ..database.repository import ConversationRepository, UserRepository
from ..utils.config import Config
from ..utils.logger import get_logger
from ..utils.telegram import send_formatted_message

logger = get_logger(__name__)

SUMMARY_MESSAGES_LIMIT = 20


class AgentService:
    """Orchestrates message processing via pydantic-ai Agent."""

    def __init__(
        self,
        config: Config,
        agent: Agent[BotDeps],
        history_manager: HistoryManager,
        conversation_repo: ConversationRepository,
        user_repo: UserRepository,
        session_factory=None,
    ):
        self.config = config
        self.agent = agent
        self.history_manager = history_manager
        self.conversation_repo = conversation_repo
        self.user_repo = user_repo
        self.session_factory = session_factory
        self._reflection_service = None

    def _build_time_prefix(self, user: Optional[User]) -> str:
        """Build a current-time prefix to prepend to each user message.

        Accepts a pre-loaded User object to avoid duplicate DB reads.
        """
        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        parts = [f"[Current time: {now_utc}"]
        if user and hasattr(user, "timezone") and user.timezone:
            import pytz
            user_tz = pytz.timezone(user.timezone)
            now_local = datetime.now(user_tz).strftime("%Y-%m-%d %H:%M:%S")
            parts.append(f" | User local: {now_local} {user.timezone}")
        parts.append("]")
        return "".join(parts)

    def _build_deps(
        self,
        user: Optional[User],
        user_id: int,
        username: Optional[str] = None,
        first_name: Optional[str] = None,
        bot: Any = None,
        chat_id: Any = None,
    ) -> BotDeps:
        """Build BotDeps for a run.

        Accepts a pre-loaded User object to avoid duplicate DB reads.
        """
        return BotDeps(
            user_id=user_id,
            username=username,
            first_name=first_name,
            session_factory=self.session_factory,
            memory_repo=self.history_manager.memory_repo,
            trigger_repo=getattr(self, '_trigger_repo', None),
            user_repo=self.user_repo,
            note_repo=getattr(self, '_note_repo', None),
            narrative_repo=getattr(self, '_narrative_repo', None),
            episode_repo=getattr(self, '_episode_repo', None),
            config=self.config,
            history_manager=self.history_manager,
            approval_manager=getattr(self, '_approval_manager', None),
            bot=bot or getattr(self, '_bot', None),
            chat_id=chat_id or user_id,
            user_timezone=user.timezone if user else None,
            tavily_api_key=self.config.tavily_api_key,
            web_fetch_max_length=self.config.web_fetch_max_length,
            web_search_snippet_length=self.config.web_search_snippet_length,
        )

    async def _save_post_run(
        self,
        user_id: int,
        user_text: str,
        response_text: str,
    ) -> None:
        """Atomic post-run writes: 2 conversation inserts + 1 user activity update.

        All in a single transaction to prevent partial writes on failure.
        """
        async with self.session_factory() as session:
            session.add(Conversation(
                user_id=user_id,
                message_role="user",
                message_content=user_text,
            ))
            session.add(Conversation(
                user_id=user_id,
                message_role="assistant",
                message_content=response_text,
            ))
            await session.execute(
                update(User)
                .where(User.user_id == user_id)
                .values(
                    total_messages=User.total_messages + 1,
                    last_message_timestamp=func.now(),
                )
            )
            await session.commit()

    async def process_message(
        self,
        user_id: int,
        text: Optional[str] = None,
        image_data: Optional[bytes] = None,
        image_media_type: str = "image/jpeg",
        username: Optional[str] = None,
        first_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Process a user message (text and/or image) and return the response.

        Args:
            user_id: Telegram user ID.
            text: User's text message (may be None if only image).
            image_data: Raw image bytes (optional).
            image_media_type: MIME type of the image.
            username: Telegram @username.
            first_name: User's first name.

        Returns:
            Dict with 'response' (str) and metadata.
        """
        # Load user ONCE — used by _build_time_prefix and _build_deps
        user = await self.user_repo.get_user(user_id)

        # Load message history
        history = await self.history_manager.get_message_history(user_id)

        logger.info(f"Processing message from user {user_id} (text={bool(text)}, image={bool(image_data)}, history={len(history)}/{self.config.history_max_messages})")

        # Build deps (pass pre-loaded user)
        deps = self._build_deps(user, user_id, username, first_name)

        # Inject current time (pass pre-loaded user)
        time_prefix = self._build_time_prefix(user)

        # Build the user prompt
        if image_data:
            image_text = text or "The user sent this image. Describe what you see and respond helpfully."
            user_prompt = [
                BinaryContent(data=image_data, media_type=image_media_type),
                f"{time_prefix}\n{image_text}",
            ]
            user_content_for_db = f"[Image attached]\n{text}" if text else "[Image attached]"
        else:
            user_content_for_db = text or ""
            user_prompt = f"{time_prefix}\n{text}" if text else time_prefix

        logger.trace("User prompt for %s: %s", user_id, user_prompt if not image_data else f"[image + text] {text}")

        # Run agent with progress tracking
        tracker = ToolProgressTracker(deps.bot, deps.chat_id) if deps.bot and deps.chat_id else None
        t0 = time.monotonic()
        try:
            if tracker:
                await tracker.start()

            async with self.agent.iter(
                user_prompt,
                deps=deps,
                message_history=history,
                usage_limits=UsageLimits(request_limit=self.config.agent_max_turns),
            ) as agent_run:
                async for node in agent_run:
                    if Agent.is_call_tools_node(node):
                        for part in node.model_response.parts:
                            if isinstance(part, ToolCallPart) and tracker:
                                await tracker.track_tool(part.tool_name)

            result = agent_run.result
        except ModelHTTPError as e:
            if e.status_code == 400 and "tool_result" in str(e.body):
                logger.warning(f"Corrupted history for user {user_id}, clearing and retrying: {e}")
                await self.history_manager.clear_history(user_id)
                result = await self.agent.run(
                    user_prompt,
                    deps=deps,
                    message_history=[],
                    usage_limits=UsageLimits(request_limit=self.config.agent_max_turns),
                )
            else:
                logger.error(f"Agent run failed for user {user_id} after {time.monotonic() - t0:.1f}s: {e}", exc_info=True)
                raise
        except Exception as e:
            logger.error(f"Agent run failed for user {user_id} after {time.monotonic() - t0:.1f}s: {e}", exc_info=True)
            raise
        finally:
            if tracker:
                await tracker.finish()

        response_text = result.output
        logger.info(f"Agent run completed for user {user_id} in {time.monotonic() - t0:.1f}s")

        # Log tool calls from this run
        tool_calls = [
            f"{tc.tool_name}({tc.args})"
            for msg in result.new_messages()
            if isinstance(msg, ModelResponse)
            for tc in msg.tool_calls
        ]
        if tool_calls:
            logger.info(f"Tool calls for user {user_id}: {', '.join(tool_calls)}")

        # Save updated history
        await self.history_manager.save_message_history(user_id, result.all_messages())

        # Atomic post-run: conversation inserts + user activity update in single transaction
        await self._save_post_run(user_id, user_content_for_db, response_text)

        logger.info(
            f"Processed message for user {user_id}: "
            f"response_length={len(response_text)}, usage={result.usage()}"
        )

        # Trigger reflection if due
        if self._reflection_service and await self._reflection_service.should_reflect(user_id):
            asyncio.create_task(self._run_reflection_safe(user_id))

        return {
            "response": response_text,
            "session_id": None,
            "total_cost_usd": None,
            "usage": result.usage(),
            "num_turns": None,
        }

    async def _run_reflection_safe(self, user_id: int) -> None:
        """Run reflection as background task, catching all errors."""
        try:
            await self._reflection_service.run_reflection(user_id)
        except Exception as e:
            logger.error(f"Background reflection failed for user {user_id}: {e}", exc_info=True)

    def _resolve_summary_model(self) -> str:
        """Resolve the model string for summary generation.

        Uses OPENROUTER_SUMMARY_MODEL if set, otherwise falls back to main model.
        """
        model = self.config.openrouter_summary_model or self.config.openrouter_model
        return f"openrouter:{model}"

    async def _generate_summary(self, user_id: int) -> Optional[str]:
        """Generate a brief summary of recent conversation."""
        messages = await self.conversation_repo.get_recent_messages(user_id, limit=SUMMARY_MESSAGES_LIMIT)
        if not messages:
            return None

        conv_lines = []
        for msg in messages:
            role = "User" if msg.message_role == "user" else "Assistant"
            conv_lines.append(f"{role}: {msg.message_content[:500]}")
        conversation_text = "\n".join(conv_lines)

        # Duplicated in admin dashboard — see src/admin/routes.py
        prompt = (
            "Summarize this conversation in 2-3 sentences in the same language "
            "the conversation is in. Focus on key topics, decisions, and important context.\n\n"
            f"{conversation_text}"
        )

        try:
            summary_model = self._resolve_summary_model()
            summary_agent = Agent(
                summary_model,
                model_settings={
                    "temperature": 0.3,
                    "extra_body": {"reasoning": {"enabled": False}},
                },
            )
            result = await summary_agent.run(prompt)
            summary = result.output
            logger.info(f"Generated context summary for user {user_id}: {len(summary)} chars (model={summary_model})")
            return summary
        except Exception as e:
            logger.error(f"Failed to generate summary for user {user_id}: {e}", exc_info=True)
            return None

    async def initialize_session_with_context(self, user_id: int, bot) -> None:
        """Initialize a new session with context from previous conversation.

        Called as a background task after persona switch.
        Generates summary, clears history, runs agent with summary as first message,
        and delivers acknowledgment to user.
        """
        if not self.history_manager.pop_context_init(user_id):
            return

        logger.info(f"Starting context preservation for user {user_id}")

        try:
            t0 = time.monotonic()
            summary = await self._generate_summary(user_id)
            t1 = time.monotonic()
            logger.info(f"Context preservation summary took {t1 - t0:.1f}s for user {user_id}")

            if not summary:
                logger.info(f"No conversation history to preserve for user {user_id}")
                return

            # Clear history for fresh start with new persona
            await self.history_manager.clear_history(user_id)

            # Load user for deps
            user = await self.user_repo.get_user(user_id)

            # Build deps
            deps = self._build_deps(user, user_id, bot=bot)

            # Send context restoration message
            init_message = (
                "[Service session initialization]\n"
                "This is an internal reload — the user did NOT perform a reset.\n"
                "Summary of the previous conversation:\n"
                f"{summary}\n\n"
                "Briefly confirm readiness. Do not mention technical details of the reload."
            )

            result = await self.agent.run(
                init_message,
                deps=deps,
                message_history=[],
                usage_limits=UsageLimits(request_limit=5),
            )
            t2 = time.monotonic()
            logger.info(f"Context preservation agent.run took {t2 - t1:.1f}s for user {user_id}")

            response_text = result.output

            # Save the new history
            await self.history_manager.save_message_history(user_id, result.all_messages())

            # Send acknowledgment to user
            if response_text.strip():
                chat_id = user_id
                await send_formatted_message(bot, chat_id, response_text)

            logger.info(f"Context preservation complete for user {user_id} (total {t2 - t0:.1f}s)")

        except Exception as e:
            logger.error(f"Context preservation failed for user {user_id}: {e}", exc_info=True)
