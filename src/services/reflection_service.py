"""Reflection service — generates Narrative and Episodic memory from conversation."""

from datetime import datetime, timedelta, timezone
from typing import Optional

from pydantic import BaseModel
from pydantic_ai import Agent
from sqlalchemy import select, delete, update, func

from ..database.models import Conversation, UserNarrative, UserEpisode
from ..database.repository import (
    ConversationRepository, NarrativeRepository, EpisodeRepository,
    UserRepository,
)
from ..utils.config import Config
from ..utils.logger import get_logger

logger = get_logger(__name__)


class ReflectionEpisode(BaseModel):
    """A significant event or moment from the user's life."""
    date: str
    """Date in YYYY-MM-DD format."""
    content: str
    """Brief description of the significant event or moment."""


class ReflectionOutput(BaseModel):
    """Structured output from conversation reflection."""
    narrative: str
    """A concise summary (3-5 sentences) of the current conversation context.
    Focus on: main topics discussed, the user's current mood/situation, ongoing threads,
    and any decisions or plans being made. Write in the same language as the conversation."""
    episodes: list[ReflectionEpisode]
    """Significant events, moments, or facts from the user's life mentioned
    in the conversation. Each episode should be a brief statement tied to a date.
    Only extract genuinely significant moments — not trivial exchanges.
    If there are no significant episodes, return an empty list.
    Write in the same language as the conversation."""


# Displayed in admin dashboard — see src/admin/routes.py
REFLECTION_PROMPT = """\
You are analyzing a conversation between a user and an AI assistant.
Extract a narrative summary and significant episodes from the user's life.
Do not invent or fabricate events — only extract what is explicitly stated or clearly implied.

Conversation:
"""


class ReflectionService:
    """Generates Narrative Memory and extracts Episodic Memory via LLM reflection."""

    def __init__(
        self,
        config: Config,
        conversation_repo: ConversationRepository,
        narrative_repo: NarrativeRepository,
        episode_repo: EpisodeRepository,
        user_repo: UserRepository,
        session_factory=None,
    ):
        self.config = config
        self.conversation_repo = conversation_repo
        self.narrative_repo = narrative_repo
        self.episode_repo = episode_repo
        self.user_repo = user_repo
        self.session_factory = session_factory

    def _resolve_model(self) -> str:
        model = self.config.openrouter_summary_model or self.config.openrouter_model
        return f"openrouter:{model}"

    async def should_reflect(self, user_id: int) -> bool:
        """Check if reflection is needed for this user based on message count."""
        user = await self.user_repo.get_user(user_id)
        if not user:
            return False
        current_count = user.total_messages
        last_count = await self.narrative_repo.get_message_count_at_update(user_id)
        return (current_count - last_count) >= self.config.memory_reflection_interval_messages

    async def run_reflection(self, user_id: int) -> bool:
        """Run reflection for a user. Returns True if successful."""
        user = await self.user_repo.get_user(user_id)
        if not user:
            return False

        messages = await self.conversation_repo.get_recent_messages(
            user_id, limit=self.config.memory_reflection_max_conversation_messages,
        )
        if not messages:
            return False

        # Capture cutoff from newest message (messages[0] is newest, DESC order)
        # Add 1ms epsilon so messages arriving at the exact same timestamp are preserved
        cleanup_cutoff = messages[0].timestamp + timedelta(milliseconds=1)

        # Build conversation text (messages come in desc order, reverse to chronological)
        conv_lines = []
        for msg in reversed(messages):
            role = "User" if msg.message_role == "user" else "Assistant"
            content = msg.message_content[:800]
            conv_lines.append(f"{role}: {content}")
        conversation_text = "\n".join(conv_lines)

        prompt = f"{REFLECTION_PROMPT}{conversation_text}"

        try:
            model = self._resolve_model()
            reflection_agent = Agent(
                model,
                output_type=ReflectionOutput,
                model_settings={
                    "temperature": 0.3,
                    "extra_body": {"reasoning": {"enabled": False}},
                },
            )
            result = await reflection_agent.run(prompt)
            data = result.output

            # Atomic transaction: narrative + episodes + cleanup
            await self._save_reflection_atomic(
                user_id, data, user.total_messages, cleanup_cutoff,
            )

            return True

        except Exception as e:
            logger.error(f"Reflection failed for user {user_id}: {e}", exc_info=True)
            return False

    async def _save_reflection_atomic(
        self,
        user_id: int,
        data: ReflectionOutput,
        total_messages: int,
        cleanup_cutoff: datetime,
    ) -> None:
        """Save narrative, episodes, and cleanup in a single transaction.

        Ensures atomicity: either all three operations succeed, or none do.
        Prevents duplicate episodes on retry if only cleanup had failed before.
        """
        async with self.session_factory() as session:
            # 1. Save/update narrative
            if data.narrative:
                result = await session.execute(
                    select(UserNarrative).where(UserNarrative.user_id == user_id)
                )
                existing = result.scalar_one_or_none()
                if existing:
                    existing.narrative_text = data.narrative
                    existing.message_count_at_update = total_messages
                else:
                    session.add(UserNarrative(
                        user_id=user_id,
                        narrative_text=data.narrative,
                        message_count_at_update=total_messages,
                    ))
                logger.info(
                    f"Reflection: saved narrative for user {user_id} "
                    f"({len(data.narrative)} chars, at msg #{total_messages})"
                )

            # 2. Add episodes
            if data.episodes:
                episodes_added = 0
                for ep in data.episodes:
                    try:
                        event_date = datetime.strptime(ep.date, "%Y-%m-%d").replace(
                            tzinfo=timezone.utc
                        )
                        session.add(UserEpisode(
                            user_id=user_id,
                            event_date=event_date,
                            content=ep.content.strip(),
                        ))
                        episodes_added += 1
                    except ValueError as e:
                        logger.warning(f"Skipping episode with bad date: {ep.date!r} ({e})")
                if episodes_added:
                    logger.info(f"Reflection: added {episodes_added} episodes for user {user_id}")

            # 3. Cleanup: delete processed conversations (ephemeral buffer)
            result = await session.execute(
                delete(Conversation)
                .where(Conversation.user_id == user_id)
                .where(Conversation.timestamp < cleanup_cutoff)
            )
            deleted = result.rowcount
            if deleted:
                logger.info(f"Reflection cleanup: deleted {deleted} messages for user {user_id}")

            # Commit all together — atomic
            await session.commit()
