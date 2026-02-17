"""Agent service — main orchestrator using Claude Agent SDK."""

import base64
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Dict, List, Optional
from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock, ToolUseBlock

from .session_manager import SessionManager
from ..database.repository import ConversationRepository, UserRepository
from ..utils.config import Config
from ..utils.logger import get_logger
from ..utils.telegram import send_formatted_message

logger = get_logger(__name__)

SUMMARY_MESSAGES_LIMIT = 20


async def _single_message(msg: dict) -> AsyncIterator[dict]:
    """Wrap a single message dict into an async iterable for client.query()."""
    yield msg


class AgentService:
    """Orchestrates message processing via Claude Agent SDK sessions."""

    def __init__(
        self,
        config: Config,
        session_manager: SessionManager,
        conversation_repo: ConversationRepository,
        user_repo: UserRepository,
    ):
        self.config = config
        self.session_manager = session_manager
        self.conversation_repo = conversation_repo
        self.user_repo = user_repo

    def _build_time_prefix(self, user_id: int) -> str:
        """Build a current-time prefix to prepend to each user message."""
        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        parts = [f"[Current time: {now_utc}"]
        user = self.user_repo.get_user(user_id)
        if user and hasattr(user, "timezone") and user.timezone:
            import pytz
            user_tz = pytz.timezone(user.timezone)
            now_local = datetime.now(user_tz).strftime("%Y-%m-%d %H:%M:%S")
            parts.append(f" | User local: {now_local} {user.timezone}")
        parts.append("]")
        return "".join(parts)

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
        logger.info(f"Processing message from user {user_id} (text={bool(text)}, image={bool(image_data)})")

        # Get or create Agent SDK client for this user
        client = await self.session_manager.get_or_create_client(
            user_id=user_id,
            username=username,
            first_name=first_name,
        )

        # Inject fresh current time into every message
        time_prefix = self._build_time_prefix(user_id)

        # Build prompt for the query
        # SDK query() accepts str (simple text) or AsyncIterable[dict] (structured messages)
        if image_data:
            b64_image = base64.standard_b64encode(image_data).decode("utf-8")
            image_text = text or "The user sent this image. Describe what you see and respond helpfully."
            content_blocks = [
                {"type": "image", "source": {"type": "base64", "media_type": image_media_type, "data": b64_image}},
                {"type": "text", "text": f"{time_prefix}\n{image_text}"},
            ]
            user_content_for_db = f"[Image attached]\n{text}" if text else "[Image attached]"
            prompt = _single_message({
                "type": "user",
                "message": {"role": "user", "content": content_blocks},
                "parent_tool_use_id": None,
            })
        else:
            user_content_for_db = text or ""
            prompt = f"{time_prefix}\n{text}" if text else time_prefix

        # Send to Agent SDK
        try:
            await client.query(prompt)
        except Exception as e:
            logger.error(f"Failed to send query for user {user_id}: {e}", exc_info=True)
            raise

        # Collect response
        response_text = ""
        session_id = None
        total_cost = None
        usage = None
        num_turns = 0

        try:
            async for message in client.receive_response():
                if isinstance(message, AssistantMessage):
                    for block in message.content:
                        if isinstance(block, TextBlock):
                            response_text += block.text
                        elif isinstance(block, ToolUseBlock):
                            logger.info(f"Tool call [user={user_id}]: {block.name}({block.input})")
                elif isinstance(message, ResultMessage):
                    session_id = message.session_id
                    total_cost = message.total_cost_usd
                    usage = message.usage
                    num_turns = message.num_turns
        except Exception as e:
            logger.error(f"Error receiving response for user {user_id}: {e}", exc_info=True)
            raise

        # Save session_id for resume
        if session_id:
            self.session_manager.save_session_id(user_id, session_id)

        # Store messages in DB (backup + analytics)
        self.conversation_repo.add_message(
            user_id=user_id,
            username=username,
            message_role="user",
            message_content=user_content_for_db,
            tokens_used=0,
        )
        self.conversation_repo.add_message(
            user_id=user_id,
            username=username,
            message_role="assistant",
            message_content=response_text,
            tokens_used=0,
        )

        # Update user activity
        self.user_repo.update_user_activity(user_id)

        logger.info(
            f"Processed message for user {user_id}: "
            f"response_length={len(response_text)}, turns={num_turns}, "
            f"cost=${total_cost}, usage={usage}"
        )

        return {
            "response": response_text,
            "session_id": session_id,
            "total_cost_usd": total_cost,
            "usage": usage,
            "num_turns": num_turns,
        }

    async def _generate_summary(self, user_id: int) -> Optional[str]:
        """Generate a brief summary of recent conversation using Anthropic Haiku.

        Reads last 20 messages from DB and asks Haiku to summarize them.
        Returns summary text or None if no messages or on error.
        """
        conversation_repo = self.session_manager.conversation_repo or self.conversation_repo
        messages = conversation_repo.get_recent_messages(user_id, limit=SUMMARY_MESSAGES_LIMIT)
        if not messages:
            return None

        # Build conversation text for summarization
        conv_lines = []
        for msg in messages:
            role = "User" if msg.message_role == "user" else "Assistant"
            conv_lines.append(f"{role}: {msg.message_content[:500]}")
        conversation_text = "\n".join(conv_lines)

        try:
            import anthropic
            client = anthropic.AsyncAnthropic()
            response = await client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=300,
                messages=[{
                    "role": "user",
                    "content": (
                        "Summarize this conversation in 2-3 sentences in the same language "
                        "the conversation is in. Focus on key topics, decisions, and important context.\n\n"
                        f"{conversation_text}"
                    ),
                }],
            )
            summary = response.content[0].text
            logger.info(f"Generated context summary for user {user_id}: {len(summary)} chars")
            return summary
        except Exception as e:
            logger.error(f"Failed to generate summary for user {user_id}: {e}", exc_info=True)
            return None

    async def initialize_session_with_context(self, user_id: int, bot) -> None:
        """Initialize a new session with context from previous conversation.

        Called as a background task after an internal session reset (e.g. persona switch).
        Generates a summary, creates the new session, sends it as the first message,
        and delivers the agent's acknowledgment to the user.

        Args:
            user_id: Telegram user ID (also used as chat_id for Telegram).
            bot: Telegram Bot instance for sending messages.
        """
        if not self.session_manager.pop_context_init(user_id):
            return

        logger.info(f"Starting context preservation for user {user_id}")

        try:
            # Generate summary from recent conversation history
            summary = await self._generate_summary(user_id)
            if not summary:
                logger.info(f"No conversation history to preserve for user {user_id}")
                return

            # Create new session
            client = await self.session_manager.get_or_create_client(user_id=user_id)

            # Send context restoration message
            init_message = (
                "[Служебная инициализация сессии]\n"
                "Это внутренняя перезагрузка — пользователь НЕ выполнял сброс.\n"
                "Краткое содержание предыдущего разговора:\n"
                f"{summary}\n\n"
                "Кратко подтверди готовность к работе. Не упоминай технические детали перезагрузки."
            )

            await client.query(init_message)

            # Collect response
            response_text = ""
            session_id = None
            async for message in client.receive_response():
                if isinstance(message, AssistantMessage):
                    for block in message.content:
                        if isinstance(block, TextBlock):
                            response_text += block.text
                        elif isinstance(block, ToolUseBlock):
                            logger.info(f"Tool call [user={user_id}]: {block.name}({block.input})")
                elif isinstance(message, ResultMessage):
                    session_id = message.session_id

            # Save session_id
            if session_id:
                self.session_manager.save_session_id(user_id, session_id)

            # Send acknowledgment to user
            if response_text.strip():
                chat_id = user_id  # In Telegram private chats, chat_id == user_id
                await send_formatted_message(bot, chat_id, response_text)

            logger.info(f"Context preservation complete for user {user_id}")

        except Exception as e:
            logger.error(f"Context preservation failed for user {user_id}: {e}", exc_info=True)
