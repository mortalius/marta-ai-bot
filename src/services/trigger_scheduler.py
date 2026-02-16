"""Background scheduler for proactive triggers."""

import asyncio
from datetime import datetime, timezone
from typing import Optional

from telegram import Bot
from telegram.error import Forbidden

from ..database.models import ScheduledTrigger
from ..database.repository import TriggerRepository, UserRepository, UserMemoryRepository, ConversationRepository
from ..utils.config import Config
from ..utils.logger import get_logger

logger = get_logger(__name__)


class TriggerScheduler:
    """Background scheduler that checks for due triggers and executes them."""

    def __init__(self, config: Config, bot: Bot, trigger_repo: TriggerRepository,
                 user_repo: UserRepository, memory_repo: UserMemoryRepository,
                 conversation_repo: ConversationRepository):
        self.config = config
        self.bot = bot
        self.trigger_repo = trigger_repo
        self.user_repo = user_repo
        self.memory_repo = memory_repo
        self.conversation_repo = conversation_repo
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._cycle_count = 0
        self._last_check_at: Optional[datetime] = None

    async def start(self) -> None:
        # Recover triggers stuck in 'firing' from a previous crash
        recovered = self.trigger_repo.recover_stale_firing()
        if recovered:
            logger.warning(f"Recovered {recovered} trigger(s) stuck in 'firing' state")
        # Cleanup old inactive triggers
        cleaned = self.trigger_repo.cleanup_inactive(days=30)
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
                self._last_check_at = datetime.utcnow()
                if self._cycle_count % 100 == 0:
                    logger.debug(f"TriggerScheduler heartbeat: cycle={self._cycle_count}, last_check={self._last_check_at}")
            except Exception as e:
                logger.error(f"Scheduler loop error: {e}", exc_info=True)
            await asyncio.sleep(self.config.trigger_scheduler_interval_seconds)

    async def _check_and_fire(self) -> None:
        now_utc = datetime.utcnow()
        due = self.trigger_repo.get_due_triggers(now_utc)
        if not due:
            return
        logger.debug(f"Found {len(due)} due trigger(s)")
        for trigger in due:
            try:
                await self._fire_trigger(trigger)
            except Exception as e:
                logger.error(f"Trigger #{trigger.id} failed: {e}", exc_info=True)
                self.trigger_repo.mark_fired(trigger, error=str(e))

    async def _fire_trigger(self, trigger: ScheduledTrigger) -> None:
        logger.info(f"Firing trigger #{trigger.id} '{trigger.name}' [{trigger.action_type}] for user {trigger.user_id}")
        logger.debug(
            "Trigger #%s details: payload=%r cron=%r fire_count=%s max_fires=%s next_fire_at=%s",
            trigger.id, trigger.action_payload, trigger.cron_expression,
            trigger.fire_count, trigger.max_fires, trigger.next_fire_at,
        )

        # Set fire_status to 'firing' BEFORE processing (crash protection)
        self.trigger_repo.set_fire_status(trigger, "firing")

        if not self.user_repo.is_user_allowed(trigger.user_id, self.config.allowed_user_ids):
            logger.warning(f"User {trigger.user_id} no longer allowed, deactivating trigger #{trigger.id}")
            trigger.is_active = False
            trigger.fire_status = "done"
            self.trigger_repo.commit()
            return

        if trigger.action_type == "send_message":
            await self._fire_send_message(trigger)
        elif trigger.action_type == "agent_process":
            await self._fire_agent_process(trigger)
        else:
            self.trigger_repo.mark_fired(trigger, error=f"Unknown action_type: {trigger.action_type}")
            return

        next_fire = self._compute_next_fire(trigger)
        logger.debug("Trigger #%s computed next_fire=%s", trigger.id, next_fire)
        self.trigger_repo.mark_fired(trigger, next_fire_at=next_fire)

    async def _send_to_user(self, user_id: int, text: str) -> bool:
        """Format and send text to user. Returns False if user blocked bot."""
        from ..utils.telegram import send_formatted_message
        return await send_formatted_message(self.bot, user_id, text)

    async def _fire_send_message(self, trigger: ScheduledTrigger) -> None:
        ok = await self._send_to_user(trigger.user_id, trigger.action_payload)
        if not ok:
            trigger.is_active = False
            self.trigger_repo.commit()
            return
        user = self.user_repo.get_user(trigger.user_id)
        self.conversation_repo.add_message(
            user_id=trigger.user_id, username=user.username if user else None,
            message_role="assistant",
            message_content=f"[Trigger: {trigger.name}] {trigger.action_payload}",
        )

    async def _fire_agent_process(self, trigger: ScheduledTrigger) -> None:
        from claude_agent_sdk import ClaudeSDKClient, ClaudeAgentOptions, AssistantMessage, ResultMessage, TextBlock
        from ..tools.mcp_tools import create_bot_mcp_server, MCP_TOOL_NAMES
        from ..ai.prompts import build_system_prompt

        user = self.user_repo.get_user(trigger.user_id)
        if not user:
            return

        memory_text = self.memory_repo.get_memory_text(trigger.user_id)
        trigger_context = (
            f"\nYou are being activated by a scheduled trigger: '{trigger.name}'.\n"
            "This is a proactive message — the user did NOT message you.\n"
            "Act on the instruction naturally and concisely.\n"
            "Do NOT mention that this is a scheduled trigger."
        )
        persona_name = user.persona if hasattr(user, 'persona') and user.persona else "marta"
        system_prompt = build_system_prompt(user, memory_text, extra_context=trigger_context, persona_name=persona_name)
        logger.debug(
            "Trigger #%s agent_process: user=%s memory_len=%d system_prompt_len=%d",
            trigger.id, trigger.user_id, len(memory_text or ""), len(system_prompt),
        )

        mcp_server = create_bot_mcp_server(
            user_id=trigger.user_id, memory_repo=self.memory_repo,
            trigger_repo=self.trigger_repo, user_repo=self.user_repo,
            config=self.config, user_timezone=user.timezone,
            tavily_api_key=self.config.tavily_api_key,
            web_fetch_max_length=self.config.web_fetch_max_length,
        )

        allowed_tools = list(MCP_TOOL_NAMES)
        if self.config.tavily_api_key:
            allowed_tools.append("mcp__telegram-bot-tools__web_search")

        # Trigger agents get NO built-in tools + permission callback as defense-in-depth
        from .session_manager import _build_permission_callback
        trigger_permission_cb = _build_permission_callback(allowed_builtin=set())

        options = ClaudeAgentOptions(
            model=self.config.claude_model,
            system_prompt={"type": "preset", "preset": "", "append": system_prompt},
            permission_mode=self.config.agent_permission_mode,
            tools=None,
            can_use_tool=trigger_permission_cb,
            mcp_servers={"telegram-bot-tools": mcp_server},
            allowed_tools=allowed_tools,
            max_turns=self.config.trigger_agent_max_turns,
            max_budget_usd=self.config.trigger_agent_max_budget_usd,
        )

        client = ClaudeSDKClient(options=options)
        try:
            async with client:
                await client.query(trigger.action_payload)
                response_text = ""
                async for message in client.receive_response():
                    if isinstance(message, AssistantMessage):
                        for block in message.content:
                            if isinstance(block, TextBlock):
                                response_text += block.text
                    elif isinstance(message, ResultMessage):
                        logger.info(f"Trigger #{trigger.id} agent cost: ${message.total_cost_usd}")
        except Exception as e:
            logger.error(f"Agent process failed for trigger #{trigger.id}: {e}", exc_info=True)
            raise

        logger.debug("Trigger #%s agent response: %d chars", trigger.id, len(response_text))

        if not response_text.strip():
            logger.info(f"Trigger #{trigger.id} agent returned empty response (no action taken)")
            return

        ok = await self._send_to_user(trigger.user_id, response_text)
        if not ok:
            trigger.is_active = False
            self.trigger_repo.commit()
            return

        self.conversation_repo.add_message(
            user_id=trigger.user_id, username=user.username,
            message_role="assistant",
            message_content=f"[Trigger: {trigger.name}] {response_text}",
        )

    def _compute_next_fire(self, trigger: ScheduledTrigger) -> Optional[datetime]:
        if not trigger.cron_expression:
            return None
        try:
            from croniter import croniter
            import pytz
            user = self.user_repo.get_user(trigger.user_id)
            if user and user.timezone:
                user_tz = pytz.timezone(user.timezone)
                now_local = datetime.now(user_tz)
                cron = croniter(trigger.cron_expression, now_local)
                next_local = cron.get_next(datetime)
                return next_local.astimezone(pytz.utc).replace(tzinfo=None)
            else:
                cron = croniter(trigger.cron_expression, datetime.utcnow())
                next_utc = cron.get_next(datetime)
                return next_utc.replace(tzinfo=None) if hasattr(next_utc, 'tzinfo') and next_utc.tzinfo else next_utc
        except Exception as e:
            logger.error(f"Failed to compute next fire for trigger #{trigger.id}: {e}")
            return None
