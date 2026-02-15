"""Agent service — main orchestrator using Claude Agent SDK."""

import base64
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Dict, List, Optional
from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock

from .session_manager import SessionManager
from ..database.repository import ConversationRepository, UserRepository
from ..utils.config import Config
from ..utils.logger import get_logger

logger = get_logger(__name__)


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
