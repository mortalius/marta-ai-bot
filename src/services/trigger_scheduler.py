"""Background scheduler for proactive triggers."""

import asyncio
from datetime import datetime, timezone
from typing import Optional

from pydantic_ai import Agent, UsageLimits
from telegram import Bot

from ..ai.deps import BotDeps
from ..database.models import ScheduledTrigger
from ..database.repository import TriggerRepository, UserRepository, UserMemoryRepository, ConversationRepository, MessageHistoryRepository
from ..utils.config import Config
from ..utils.logger import get_logger
from .session_manager import HistoryManager

logger = get_logger(__name__)


class TriggerScheduler:
    """Background scheduler that checks for due triggers and executes them."""

    def __init__(self, config: Config, bot: Bot, agent: Agent[BotDeps],
                 trigger_repo: TriggerRepository,
                 user_repo: UserRepository, memory_repo: UserMemoryRepository,
                 conversation_repo: ConversationRepository,
                 note_repo=None, history_repo: MessageHistoryRepository = None,
                 history_manager: HistoryManager = None,
                 narrative_repo=None, episode_repo=None,
                 session_factory=None):
        self.config = config
        self.bot = bot
        self.agent = agent
        self.trigger_repo = trigger_repo
        self.user_repo = user_repo
        self.memory_repo = memory_repo
        self.conversation_repo = conversation_repo
        self.note_repo = note_repo
        self.history_repo = history_repo
        self.history_manager = history_manager
        self.narrative_repo = narrative_repo
        self.episode_repo = episode_repo
        self.session_factory = session_factory
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._cycle_count = 0
        self._last_check_at: Optional[datetime] = None

    async def start(self) -> None:
        recovered = await self.trigger_repo.recover_stale_firing()
        if recovered:
            logger.warning(f"Recovered {recovered} trigger(s) stuck in 'firing' state")
        cleaned = await self.trigger_repo.cleanup_inactive(days=30)
        if cleaned:
            logger.info(f"Cleaned up {cleaned} inactive trigger(s) older than 30 days")
        self._running = True
        self._task = asyncio.create_task(self._run_loop())
        logger.info("TriggerScheduler started (interval=%ds)", self.config.trigger_scheduler_interval_seconds)

    async def stop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("TriggerScheduler stopped")

    async def _run_loop(self) -> None:
        while self._running:
            try:
                await self._check_and_fire()
                self._cycle_count += 1
                self._last_check_at = datetime.now(timezone.utc)
                if self._cycle_count % 100 == 0:
                    logger.debug(f"TriggerScheduler heartbeat: cycle={self._cycle_count}, last_check={self._last_check_at}")
            except Exception as e:
                logger.error(f"Scheduler loop error: {e}", exc_info=True)
            await asyncio.sleep(self.config.trigger_scheduler_interval_seconds)

    async def _check_and_fire(self) -> None:
        now_utc = datetime.now(timezone.utc)
        due = await self.trigger_repo.get_due_triggers(now_utc)
        if not due:
            return
        logger.debug(f"Found {len(due)} due trigger(s)")
        for trigger in due:
            try:
                await self._fire_trigger(trigger)
            except Exception as e:
                logger.error(f"Trigger #{trigger.id} failed: {e}", exc_info=True)
                next_fire = await self._compute_next_fire(trigger)
                await self.trigger_repo.mark_fired(trigger.id, next_fire_at=next_fire, error=str(e))

    async def _fire_trigger(self, trigger: ScheduledTrigger) -> None:
        logger.info(f"Firing trigger #{trigger.id} '{trigger.name}' [{trigger.action_type}] for user {trigger.user_id}")

        # IDEMPOTENCY: Set attempt timestamp BEFORE external call
        await self.trigger_repo.set_fire_attempt_at(trigger.id, datetime.now(timezone.utc))
        await self.trigger_repo.set_fire_status(trigger.id, "firing")

        if not await self.user_repo.is_user_allowed(trigger.user_id):
            logger.warning(f"User {trigger.user_id} no longer allowed, deactivating trigger #{trigger.id}")
            await self.trigger_repo.cancel_trigger(trigger.id, trigger.user_id)
            return

        if trigger.action_type == "send_message":
            await self._fire_send_message(trigger)
        elif trigger.action_type == "agent_process":
            await self._fire_agent_process(trigger)
        else:
            await self.trigger_repo.mark_fired(trigger.id, error=f"Unknown action_type: {trigger.action_type}")
            return

        next_fire = await self._compute_next_fire(trigger)
        await self.trigger_repo.mark_fired(trigger.id, next_fire_at=next_fire)

    async def _send_to_user(self, user_id: int, text: str) -> bool:
        from ..utils.telegram import send_formatted_message
        return await send_formatted_message(self.bot, user_id, text)

    async def _fire_send_message(self, trigger: ScheduledTrigger) -> None:
        ok = await self._send_to_user(trigger.user_id, trigger.action_payload)
        if not ok:
            raise RuntimeError("Failed to send message to user")
        await self.conversation_repo.add_message(
            user_id=trigger.user_id,
            message_role="assistant",
            message_content=f"[Trigger: {trigger.name}] {trigger.action_payload}",
        )

    async def _fire_agent_process(self, trigger: ScheduledTrigger) -> None:
        from ..ai.prompts import build_system_prompt

        user = await self.user_repo.get_user(trigger.user_id)
        if not user:
            return

        trigger_context = (
            f"\nYou are being activated by a scheduled trigger: '{trigger.name}'.\n"
            "This is a proactive message — the user did NOT message you.\n"
            "Act on the instruction naturally and concisely.\n"
            "Do NOT mention that this is a scheduled trigger.\n"
            "You have full conversation history — avoid repeating information you already sent."
        )
        persona_name = user.persona if hasattr(user, 'persona') and user.persona else "marta"
        memory_text = await self.memory_repo.get_memory_text(trigger.user_id)

        # Fetch narrative and episodic memory for trigger context
        narrative_text = None
        if self.narrative_repo:
            narrative_text = await self.narrative_repo.get_narrative_text(trigger.user_id)
        episodes = None
        if self.episode_repo:
            episodes = await self.episode_repo.get_recent_episodes(
                trigger.user_id, limit=self.config.memory_episodic_max_in_prompt,
            )

        # Fetch Notes catalog for prompt injection
        notes = None
        if self.note_repo:
            notes = await self.note_repo.get_user_notes(trigger.user_id)

        system_prompt = build_system_prompt(
            user, memory_text,
            extra_context=trigger_context,
            persona_name=persona_name,
            narrative_text=narrative_text,
            episodes=episodes if episodes else None,
            notes=notes if notes else None,
        )

        # Build deps for this trigger run (with history_manager for full context)
        deps = BotDeps(
            user_id=trigger.user_id,
            username=user.username,
            first_name=user.first_name,
            session_factory=self.session_factory,
            memory_repo=self.memory_repo,
            trigger_repo=self.trigger_repo,
            user_repo=self.user_repo,
            note_repo=self.note_repo,
            config=self.config,
            history_manager=self.history_manager,
            bot=self.bot,
            chat_id=trigger.user_id,
            user_timezone=user.timezone,
            tavily_api_key=self.config.tavily_api_key,
            web_fetch_max_length=self.config.web_fetch_max_length,
            web_search_snippet_length=self.config.web_search_snippet_length,
        )

        # Load full conversation history (shared with regular messages)
        if self.history_manager:
            history = await self.history_manager.get_message_history(trigger.user_id)
        else:
            history = await self._load_trigger_history(trigger.user_id)

        # Inject current time into trigger prompt (same as agent_service does for user messages)
        now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        time_parts = [f"[Current time: {now_utc}"]
        if user.timezone:
            import pytz
            now_local = datetime.now(pytz.timezone(user.timezone)).strftime("%Y-%m-%d %H:%M:%S")
            time_parts.append(f" | User local: {now_local} {user.timezone}")
        time_parts.append("]")
        trigger_prompt = f"{''.join(time_parts)}\n{trigger.action_payload}"

        try:
            result = await self.agent.run(
                trigger_prompt,
                deps=deps,
                message_history=history,
                usage_limits=UsageLimits(request_limit=self.config.trigger_agent_max_turns),
                instructions=system_prompt,  # Override instructions with trigger context
            )
            response_text = result.output
            logger.info(f"Trigger #{trigger.id} agent usage: {result.usage()}")
        except Exception as e:
            logger.error(f"Agent process failed for trigger #{trigger.id}: {e}", exc_info=True)
            raise

        # Save updated history (trigger messages become part of conversation)
        if self.history_manager:
            await self.history_manager.save_message_history(trigger.user_id, result.all_messages())

        if not response_text.strip():
            logger.info(f"Trigger #{trigger.id} agent returned empty response")
            return

        ok = await self._send_to_user(trigger.user_id, response_text)
        if not ok:
            raise RuntimeError("Failed to send agent response to user")
        logger.info(f"Trigger #{trigger.id} '{trigger.name}' sent response to user {trigger.user_id} ({len(response_text)} chars)")

        await self.conversation_repo.add_message(
            user_id=trigger.user_id,
            message_role="assistant",
            message_content=f"[Trigger: {trigger.name}] {response_text}",
        )

    async def _load_trigger_history(self, user_id: int) -> list:
        """Load recent message history for trigger context (read-only, never saved back)."""
        if not self.history_repo:
            return []
        try:
            from pydantic_ai.messages import ModelMessagesTypeAdapter
            json_str = await self.history_repo.get_history_json(user_id)
            messages = ModelMessagesTypeAdapter.validate_json(json_str)
            limit = self.config.trigger_history_messages
            if len(messages) > limit:
                messages = messages[-limit:]
            return messages
        except Exception as e:
            logger.warning(f"Failed to load trigger history for user {user_id}: {e}")
            return []

    async def _compute_next_fire(self, trigger: ScheduledTrigger) -> Optional[datetime]:
        """Compute the next fire time for a cron-based trigger.

        TIMEZONE FIX: Keep timezone-aware datetimes throughout.
        No more replace(tzinfo=None) — TIMESTAMPTZ columns require tz-aware values.
        """
        if not trigger.cron_expression:
            return None
        try:
            from croniter import croniter
            import pytz
            user = await self.user_repo.get_user(trigger.user_id)
            if user and user.timezone:
                user_tz = pytz.timezone(user.timezone)
                now_local = datetime.now(user_tz)
                cron = croniter(trigger.cron_expression, now_local)
                next_local = cron.get_next(datetime)
                # Convert to UTC, keep timezone-aware (no replace(tzinfo=None))
                return next_local.astimezone(pytz.utc)
            else:
                now_utc = datetime.now(timezone.utc)
                cron = croniter(trigger.cron_expression, now_utc)
                next_utc = cron.get_next(datetime)
                # Ensure timezone-aware
                if next_utc.tzinfo is None:
                    next_utc = next_utc.replace(tzinfo=timezone.utc)
                return next_utc
        except Exception as e:
            logger.error(f"Failed to compute next fire for trigger #{trigger.id}: {e}")
            return None
