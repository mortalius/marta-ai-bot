"""Session manager for Claude Agent SDK — one session per user."""

import asyncio
from typing import Dict, Optional, Any
from claude_agent_sdk import ClaudeSDKClient, ClaudeAgentOptions

from ..database.repository import UserRepository, UserMemoryRepository
from ..tools.mcp_tools import create_bot_mcp_server
from ..utils.config import Config
from ..utils.logger import get_logger

logger = get_logger(__name__)


class SessionManager:
    """Manages per-user ClaudeSDKClient sessions.

    Each user gets a persistent session that maintains conversation history
    via the Agent SDK. Sessions are lazily created on first message and
    resumed from stored session_id on bot restart.
    """

    def __init__(
        self,
        config: Config,
        user_repo: UserRepository,
        memory_repo: UserMemoryRepository,
        trigger_repo=None,
    ):
        self.config = config
        self.user_repo = user_repo
        self.memory_repo = memory_repo
        self.trigger_repo = trigger_repo
        self._sessions: Dict[int, ClaudeSDKClient] = {}
        self._locks: Dict[int, asyncio.Lock] = {}

    def _get_lock(self, user_id: int) -> asyncio.Lock:
        if user_id not in self._locks:
            self._locks[user_id] = asyncio.Lock()
        return self._locks[user_id]

    def _build_system_prompt(self, user_id: int, username: Optional[str] = None,
                              first_name: Optional[str] = None) -> str:
        """Build system prompt with user facts injected."""
        from ..ai.prompts import CONVERSATION_SYSTEM_PROMPT
        from datetime import datetime, timezone

        parts = [CONVERSATION_SYSTEM_PROMPT]

        # NOTE: Current time is injected per-message in AgentService.process_message(),
        # not here, because the system prompt is cached for the session lifetime.

        # User info
        user_info_parts = []
        if username:
            user_info_parts.append(f"Username: @{username}")
        if first_name:
            user_info_parts.append(f"Name: {first_name}")
        if user_info_parts:
            parts.append("\nUser Information:\n" + "\n".join(user_info_parts))

        # Timezone info
        user = self.user_repo.get_user(user_id)
        if user and hasattr(user, 'timezone') and user.timezone:
            import pytz
            user_tz = pytz.timezone(user.timezone)
            now_local = datetime.now(user_tz).strftime("%Y-%m-%d %H:%M:%S")
            parts.append(f"\nUser Timezone: {user.timezone}")
            parts.append(f"User Local Time: {now_local}")
        else:
            parts.append("\nUser Timezone: not set (ask user if they want to create scheduled triggers)")

        # Memory (facts)
        memory_text = self.memory_repo.get_memory_text(user_id)
        if memory_text:
            parts.append(
                "\nKnown facts about this user (from previous conversations):\n"
                f"{memory_text}\n\n"
                "Use these facts naturally to personalize responses. "
                "If you learn new important facts, save them with the remember_fact tool."
            )
        else:
            parts.append(
                "\nNo facts known about this user yet. "
                "As you learn important things about them, save them with the remember_fact tool."
            )

        return "\n".join(parts)

    async def get_or_create_client(
        self,
        user_id: int,
        username: Optional[str] = None,
        first_name: Optional[str] = None,
    ) -> ClaudeSDKClient:
        """Get existing session or create a new one for the user."""
        async with self._get_lock(user_id):
            if user_id in self._sessions:
                return self._sessions[user_id]

            # Check for stored session_id to resume
            user = self.user_repo.get_user(user_id)
            resume_id = user.agent_session_id if user else None

            # Create MCP server scoped to this user
            mcp_server = create_bot_mcp_server(
                user_id=user_id,
                memory_repo=self.memory_repo,
                trigger_repo=self.trigger_repo,
                user_repo=self.user_repo,
                config=self.config,
                user_timezone=user.timezone if user else None,
                tavily_api_key=self.config.tavily_api_key,
                web_fetch_max_length=self.config.web_fetch_max_length,
            )

            # allowed_tools only restricts MCP tools (SDK bug: built-in tools are ignored).
            # Use `tools` parameter to control which built-in tools are available.
            allowed_tools = [
                "mcp__telegram-bot-tools__remember_fact",
                "mcp__telegram-bot-tools__get_memory",
                "mcp__telegram-bot-tools__replace_memory",
                "mcp__telegram-bot-tools__get_weather",
                "mcp__telegram-bot-tools__web_fetch",
                "mcp__telegram-bot-tools__search_images",
                "mcp__telegram-bot-tools__youtube_transcript",
                "mcp__telegram-bot-tools__create_trigger",
                "mcp__telegram-bot-tools__list_triggers",
                "mcp__telegram-bot-tools__cancel_trigger",
                "mcp__telegram-bot-tools__set_timezone",
            ]
            if self.config.tavily_api_key:
                allowed_tools.append("mcp__telegram-bot-tools__web_search")

            # Built-in SDK tools: passed via `tools` param (the real restrictor)
            builtin_tools = self.config.allowed_builtin_sdk_tools or []

            system_prompt_text = self._build_system_prompt(user_id, username, first_name)

            options = ClaudeAgentOptions(
                model=self.config.claude_model,
                system_prompt={
                    "type": "preset",
                    "preset": "",
                    "append": system_prompt_text,
                },
                permission_mode=self.config.agent_permission_mode,
                tools=builtin_tools or None,
                mcp_servers={"telegram-bot-tools": mcp_server},
                allowed_tools=allowed_tools,
                max_turns=self.config.agent_max_turns,
                max_budget_usd=self.config.agent_max_budget_usd,
                resume=resume_id,
            )

            client = ClaudeSDKClient(options=options)
            await client.__aenter__()

            self._sessions[user_id] = client

            logger.info(
                f"Created Agent SDK session for user {user_id} "
                f"(resume={'yes, id=' + resume_id if resume_id else 'no'})"
            )
            return client

    async def update_system_prompt(self, user_id: int, username: Optional[str] = None,
                                     first_name: Optional[str] = None) -> None:
        """Refresh system prompt (e.g., after memory_text changes).

        If session doesn't exist, this is a no-op.
        For existing sessions, we'll close and recreate to get a fresh system prompt.
        """
        if user_id not in self._sessions:
            return
        await self.close_session(user_id)

    def save_session_id(self, user_id: int, session_id: str) -> None:
        """Persist session_id in the database for resume on restart."""
        user = self.user_repo.get_user(user_id)
        if user:
            user.agent_session_id = session_id
            self.user_repo.session.commit()

    async def close_session(self, user_id: int) -> None:
        """Close a user's session."""
        async with self._get_lock(user_id):
            client = self._sessions.pop(user_id, None)
            if client:
                try:
                    await client.__aexit__(None, None, None)
                except Exception as e:
                    logger.error(f"Error closing session for user {user_id}: {e}")

    async def close_all(self) -> None:
        """Close all sessions (for shutdown)."""
        user_ids = list(self._sessions.keys())
        for uid in user_ids:
            await self.close_session(uid)
        logger.info(f"Closed {len(user_ids)} agent sessions")
