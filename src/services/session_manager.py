"""Session manager for Claude Agent SDK — one session per user."""

import asyncio
import hashlib
from typing import Dict, Optional, Any, Set
from claude_agent_sdk import (
    ClaudeSDKClient, ClaudeAgentOptions,
    PermissionResultAllow, PermissionResultDeny, ToolPermissionContext,
)

from ..database.repository import UserRepository, UserMemoryRepository, ConversationRepository
from ..tools.mcp_tools import create_bot_mcp_server, MCP_TOOL_NAMES
from ..utils.config import Config
from ..utils.logger import get_logger

logger = get_logger(__name__)

# Built-in SDK tools that are ALWAYS blocked regardless of config.
# These grant dangerous capabilities (shell access, screen control, etc.).
# Tools that are ALWAYS blocked regardless of ALLOWED_BUILTIN_SDK_TOOLS config.
# - Bash, ComputerTool: direct shell/screen access
# - Task: spawns subagents that can use Bash, bypassing the Bash block
ALWAYS_BLOCKED_TOOLS = frozenset({
    "Bash",
    "ComputerTool",
    "Task",
})

# All known built-in SDK tools — used for config validation.
KNOWN_BUILTIN_TOOLS = frozenset({
    "Read", "Write", "Edit", "Glob", "Grep",
    "Bash", "ComputerTool",
    "WebFetch", "WebSearch",
    "NotebookEdit",
    "Task", "TodoWrite",
    "ListMcpResources", "ReadMcpResource",
})


def _compute_tools_hash() -> str:
    """Short hash of current MCP tool names. Changes when tools are added/removed."""
    blob = ",".join(sorted(MCP_TOOL_NAMES)).encode()
    return hashlib.md5(blob).hexdigest()[:8]


# Stored as "{hash}:{session_id}" in DB. Old plain UUIDs won't match → fresh session.
_TOOLS_HASH = _compute_tools_hash()


def _build_permission_callback(
    allowed_builtin: Optional[set] = None,
):
    """Create a can_use_tool callback that enforces tool restrictions.

    Defense-in-depth: even if a tool is somehow made available via the
    `tools` parameter, this callback will deny it if it's in the blocklist
    or not in the explicit allowlist.
    """
    async def permission_callback(
        tool_name: str,
        input_data: dict,
        context: ToolPermissionContext,
    ) -> PermissionResultAllow | PermissionResultDeny:
        # Always block dangerous tools
        if tool_name in ALWAYS_BLOCKED_TOOLS:
            logger.warning(f"Blocked dangerous tool: {tool_name}")
            return PermissionResultDeny(
                message=f"Tool '{tool_name}' is blocked for security reasons"
            )

        # MCP tools — always allow (they're controlled by allowed_tools list)
        if tool_name.startswith("mcp__"):
            return PermissionResultAllow()

        # Built-in tool: check against explicit allowlist
        if allowed_builtin is not None and tool_name not in allowed_builtin:
            logger.warning(f"Blocked non-allowed built-in tool: {tool_name}")
            return PermissionResultDeny(
                message=f"Built-in tool '{tool_name}' is not in the allowed list"
            )

        return PermissionResultAllow()

    return permission_callback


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
        note_repo=None,
        conversation_repo: Optional[ConversationRepository] = None,
        bot: Any = None,
    ):
        self.config = config
        self.user_repo = user_repo
        self.memory_repo = memory_repo
        self.trigger_repo = trigger_repo
        self.note_repo = note_repo
        self.conversation_repo = conversation_repo
        self.bot = bot
        self._sessions: Dict[int, ClaudeSDKClient] = {}
        self._locks: Dict[int, asyncio.Lock] = {}
        self._pending_context_init: Set[int] = set()

    def _get_lock(self, user_id: int) -> asyncio.Lock:
        if user_id not in self._locks:
            self._locks[user_id] = asyncio.Lock()
        return self._locks[user_id]

    def _build_system_prompt(self, user_id: int, username: Optional[str] = None,
                              first_name: Optional[str] = None) -> str:
        """Build system prompt with user facts and persona injected."""
        from ..ai.prompts import build_system_prompt

        # Expire cached ORM objects to ensure we read fresh data from DB
        # (persona may have been changed by MCP tool or admin dashboard)
        self.user_repo.session.expire_all()
        user = self.user_repo.get_user(user_id)
        persona_name = user.persona if user and hasattr(user, 'persona') and user.persona else "marta"
        memory_text = self.memory_repo.get_memory_text(user_id)

        # Build a lightweight user-like object for build_system_prompt
        # (it expects user.username, user.first_name, user.timezone)
        return build_system_prompt(
            user=user,
            memory_text=memory_text,
            persona_name=persona_name,
        )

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

            # Check for stored session_id to resume.
            # Format: "{tools_hash}:{session_id}". If hash doesn't match
            # (tools changed since session was created), start fresh.
            user = self.user_repo.get_user(user_id)
            resume_id = None
            if user and user.agent_session_id:
                stored = user.agent_session_id
                if ":" in stored:
                    stored_hash, stored_sid = stored.split(":", 1)
                    if stored_hash == _TOOLS_HASH:
                        resume_id = stored_sid
                    else:
                        logger.info(
                            f"Tools hash mismatch for user {user_id}: "
                            f"stored={stored_hash}, current={_TOOLS_HASH} — starting fresh session"
                        )

            # Create MCP server scoped to this user
            mcp_server = create_bot_mcp_server(
                user_id=user_id,
                memory_repo=self.memory_repo,
                trigger_repo=self.trigger_repo,
                user_repo=self.user_repo,
                config=self.config,
                note_repo=self.note_repo,
                session_manager=self,
                user_timezone=user.timezone if user else None,
                tavily_api_key=self.config.tavily_api_key,
                web_fetch_max_length=self.config.web_fetch_max_length,
                bot=self.bot,
                chat_id=user_id,
            )

            # allowed_tools restricts MCP tools; `tools` controls built-in SDK tools.
            # Additionally, `can_use_tool` callback provides defense-in-depth.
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
                "mcp__telegram-bot-tools__save_note",
                "mcp__telegram-bot-tools__get_notes",
                "mcp__telegram-bot-tools__get_note",
                "mcp__telegram-bot-tools__delete_note",
                "mcp__telegram-bot-tools__list_personas",
                "mcp__telegram-bot-tools__set_persona",
                "mcp__telegram-bot-tools__show_note",
            ]
            if self.config.tavily_api_key:
                allowed_tools.append("mcp__telegram-bot-tools__web_search")

            # Built-in SDK tools: passed via `tools` param + guarded by can_use_tool callback.
            # Filter out always-blocked tools even if someone puts them in config.
            builtin_tools = [
                t for t in (self.config.allowed_builtin_sdk_tools or [])
                if t not in ALWAYS_BLOCKED_TOOLS
            ]
            # Build permission callback (defense-in-depth)
            allowed_builtin_set = set(builtin_tools) if builtin_tools else set()
            permission_callback = _build_permission_callback(allowed_builtin=allowed_builtin_set)

            system_prompt_text = self._build_system_prompt(user_id, username, first_name)

            def _stderr_callback(line: str):
                logger.warning(f"Claude CLI stderr [user={user_id}]: {line}")

            options = ClaudeAgentOptions(
                model=self.config.claude_model,
                system_prompt=system_prompt_text,
                permission_mode=self.config.agent_permission_mode,
                tools=builtin_tools or None,
                can_use_tool=permission_callback,
                mcp_servers={"telegram-bot-tools": mcp_server},
                allowed_tools=allowed_tools,
                max_turns=self.config.agent_max_turns,
                max_budget_usd=self.config.agent_max_budget_usd,
                resume=resume_id,
                setting_sources=[],  # Don't load CLAUDE.md or user settings
                stderr=_stderr_callback,
            )

            client = ClaudeSDKClient(options=options)
            try:
                await client.__aenter__()
            except Exception as e:
                if resume_id:
                    logger.warning(
                        f"Failed to resume session for user {user_id} "
                        f"(session_id={resume_id}): {e} — starting fresh session"
                    )
                    # Clear stale session_id in DB
                    if user:
                        user.agent_session_id = None
                        self.user_repo.session.commit()
                    # Retry without resume
                    options = ClaudeAgentOptions(
                        model=self.config.claude_model,
                        system_prompt=system_prompt_text,
                        permission_mode=self.config.agent_permission_mode,
                        tools=builtin_tools or None,
                        can_use_tool=permission_callback,
                        mcp_servers={"telegram-bot-tools": mcp_server},
                        allowed_tools=allowed_tools,
                        max_turns=self.config.agent_max_turns,
                        max_budget_usd=self.config.agent_max_budget_usd,
                        setting_sources=[],
                        stderr=_stderr_callback,
                    )
                    client = ClaudeSDKClient(options=options)
                    await client.__aenter__()
                else:
                    raise

            self._sessions[user_id] = client

            logger.info(
                f"Created Agent SDK session for user {user_id} "
                f"(resume={'yes, id=' + resume_id if resume_id else 'no'})"
            )
            opts = client.options
            logger.debug(
                f"Session options for user {user_id}: "
                f"model={opts.model}, "
                f"permission_mode={opts.permission_mode}, "
                f"max_turns={opts.max_turns}, "
                f"max_budget_usd={opts.max_budget_usd}, "
                f"tools={opts.tools}, "
                f"allowed_tools={len(opts.allowed_tools)} items, "
                f"mcp_servers={list(opts.mcp_servers.keys()) if isinstance(opts.mcp_servers, dict) else opts.mcp_servers}, "
                f"resume={opts.resume}, "
                f"setting_sources={opts.setting_sources}"
            )
            logger.debug(f"System prompt for user {user_id}:\n{opts.system_prompt}")
            return client

    def mark_context_init(self, user_id: int) -> None:
        """Mark user for context preservation on next session creation."""
        self._pending_context_init.add(user_id)
        logger.info(f"Marked user {user_id} for context preservation")

    def pop_context_init(self, user_id: int) -> bool:
        """Check and clear context init flag. Returns True if flag was set."""
        if user_id in self._pending_context_init:
            self._pending_context_init.discard(user_id)
            return True
        return False

    async def update_system_prompt(self, user_id: int, username: Optional[str] = None,
                                     first_name: Optional[str] = None) -> None:
        """Refresh system prompt (e.g., after memory_text changes).

        If session doesn't exist, this is a no-op.
        For existing sessions, we'll close and recreate to get a fresh system prompt.
        Marks user for context preservation so the new session gets a conversation summary.
        """
        if user_id not in self._sessions:
            return
        self.mark_context_init(user_id)
        self.detach_session(user_id)

    def save_session_id(self, user_id: int, session_id: str) -> None:
        """Persist session_id in the database for resume on restart.

        Stores as '{tools_hash}:{session_id}' so we can detect tool changes.
        """
        user = self.user_repo.get_user(user_id)
        if user:
            user.agent_session_id = f"{_TOOLS_HASH}:{session_id}"
            self.user_repo.session.commit()

    def detach_session(self, user_id: int) -> None:
        """Remove session from cache WITHOUT killing the client.

        Use this when closing from inside a running tool (e.g. set_persona).
        The current query/response cycle will finish normally on the old client,
        and the next message will create a fresh session.
        """
        client = self._sessions.pop(user_id, None)
        if client:
            logger.info(f"Detached session for user {user_id} (client stays alive for current query)")

    async def close_session(self, user_id: int) -> None:
        """Close a user's session.

        Removes the client from cache and attempts graceful cleanup.
        Note: __aexit__ may fail if called from a different async task than
        __aenter__ (anyio cancel scope limitation), so we handle that gracefully.
        """
        async with self._get_lock(user_id):
            client = self._sessions.pop(user_id, None)
            if client:
                try:
                    await client.__aexit__(None, None, None)
                except RuntimeError as e:
                    # anyio cancel scope error when closing from a different task
                    # (e.g. /reset command handler vs message handler that created it)
                    # The subprocess will be cleaned up when the client is GC'd.
                    logger.warning(f"Could not cleanly close session for user {user_id}: {e}")
                except Exception as e:
                    logger.error(f"Error closing session for user {user_id}: {e}")

    async def close_all(self) -> None:
        """Close all sessions (for shutdown)."""
        user_ids = list(self._sessions.keys())
        for uid in user_ids:
            await self.close_session(uid)
        logger.info(f"Closed {len(user_ids)} agent sessions")
