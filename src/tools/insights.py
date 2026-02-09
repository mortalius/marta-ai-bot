"""Insight management tools — update profile and forget specific facts.

Both tools run asynchronously: they return immediately and send a Telegram
notification when the background work completes.
"""

import asyncio
import json
from typing import Any, Callable, Coroutine, Dict, List, Optional

from .base import BaseTool, ToolResult
from ..utils.logger import get_logger

logger = get_logger(__name__)

DEFAULT_HAIKU_MODEL = "claude-haiku-4-5-20251001"

# Notification callback type: async (text) -> None
NotifyFn = Callable[[str], Coroutine[Any, Any, Any]]


class _InsightToolMixin:
    """Shared user-context injection for insight tools.

    ``ConversationService`` calls ``set_user_context`` / ``clear_user_context``
    around every Claude request so the tools know which user is chatting and
    how to send them a notification when background work finishes.
    """

    def __init__(self, insight_service: Any, claude_client: Any = None, haiku_model: str = DEFAULT_HAIKU_MODEL):
        self._insight_service = insight_service
        self._claude_client = claude_client
        self._haiku_model = haiku_model
        self._user_id: Optional[int] = None
        self._username: Optional[str] = None
        self._notify: Optional[NotifyFn] = None

    def set_user_context(
        self,
        user_id: int,
        username: Optional[str] = None,
        notify: Optional[NotifyFn] = None,
    ) -> None:
        self._user_id = user_id
        self._username = username
        self._notify = notify

    def clear_user_context(self) -> None:
        self._user_id = None
        self._username = None
        self._notify = None


# --------------------------------------------------------------------------- #
# Tool 1: re-analyse conversation and rebuild the insight profile
# --------------------------------------------------------------------------- #


class UpdateInsightsTool(_InsightToolMixin, BaseTool):
    """Re-analyse recent conversation and refresh the user's insight profile."""

    @property
    def name(self) -> str:
        return "update_insights"

    @property
    def description(self) -> str:
        return (
            "Re-analyse recent conversation and refresh the user's profile "
            "(preferences, goals, communication style, etc.). "
            "Outdated facts that are no longer relevant will be removed automatically. "
            "Call this when the user asks to update, refresh, or re-analyse their profile/insights."
        )

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {},
            "required": [],
        }

    async def execute(self, **kwargs) -> ToolResult:
        if self._user_id is None:
            return ToolResult(content="User context not set", is_error=True)

        # Capture values for the closure (context may be cleared before task finishes)
        user_id = self._user_id
        username = self._username
        notify = self._notify
        svc = self._insight_service

        async def _background() -> None:
            try:
                result = await svc.force_regenerate_insights(user_id, username)
                created = result.get("insights_created", 0)
                updated = result.get("insights_updated", 0)
                deprecated = result.get("insights_deprecated", 0)
                total = result.get("total_active_insights", "?")
                msg = (
                    f"Profile updated: "
                    f"{created} new, {updated} changed, {deprecated} removed. "
                    f"Total active: {total}."
                )
            except Exception as e:
                logger.error(f"update_insights background failed for user {user_id}: {e}", exc_info=True)
                msg = f"Profile update failed: {e}"

            if notify:
                try:
                    await notify(msg)
                except Exception as e:
                    logger.error(f"Failed to send update_insights notification: {e}")

        asyncio.create_task(_background())
        return ToolResult(content="Profile update started. The user will be notified when it's done.")


# --------------------------------------------------------------------------- #
# Tool 2: forget a specific fact from the profile (LLM-as-a-judge matching)
# --------------------------------------------------------------------------- #


class ForgetInsightTool(_InsightToolMixin, BaseTool):
    """Remove a specific fact or insight from the user's profile."""

    @property
    def name(self) -> str:
        return "forget_insight"

    @property
    def description(self) -> str:
        return (
            "Remove a specific fact from the user's profile. "
            "Use this when the user says to forget, remove, or delete "
            "something you know about them — for example "
            "\"forget that I like Python\" or \"remove the fact about my job\"."
        )

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "fact": {
                    "type": "string",
                    "description": (
                        "A short text describing the fact to forget. "
                        "Examples: 'likes Python', 'lives in Berlin', 'morning person'."
                    ),
                },
            },
            "required": ["fact"],
        }

    async def execute(self, **kwargs) -> ToolResult:
        if self._user_id is None:
            return ToolResult(content="User context not set", is_error=True)
        if not self._claude_client:
            return ToolResult(content="LLM client not available", is_error=True)

        fact = kwargs.get("fact", "").strip()
        if not fact:
            return ToolResult(content="Please specify what to forget.", is_error=True)

        # Capture for closure
        user_id = self._user_id
        notify = self._notify
        svc = self._insight_service
        client = self._claude_client
        haiku_model = self._haiku_model

        async def _background() -> None:
            try:
                msg = await self._do_forget(svc, client, user_id, fact, haiku_model)
            except Exception as e:
                logger.error(f"forget_insight background failed for user {user_id}: {e}", exc_info=True)
                msg = f"Failed to process forget request: {e}"

            if notify:
                try:
                    await notify(msg)
                except Exception as e:
                    logger.error(f"Failed to send forget_insight notification: {e}")

        asyncio.create_task(_background())
        return ToolResult(content="Looking for matching facts. The user will be notified when it's done.")

    @staticmethod
    async def _do_forget(svc: Any, client: Any, user_id: int, fact: str, haiku_model: str = DEFAULT_HAIKU_MODEL) -> str:
        """Run Haiku matching and deprecate matched insights."""
        # 1. Get all active insights
        all_insights = svc.get_active_insights(user_id)
        if not all_insights:
            return f"No insights stored yet — nothing to forget."

        # 2. Build flat list with keys for the LLM prompt
        flat: List[Dict[str, str]] = []
        for category, items in all_insights.items():
            for item in items:
                flat.append({"key": item["key"], "value": item["value"]})

        if not flat:
            return "No insights stored yet — nothing to forget."

        # 3. Ask Haiku to find semantic matches
        insight_lines = "\n".join(
            f'- {entry["key"]}: {entry["value"]}' for entry in flat
        )
        prompt = (
            f"Below is a list of facts known about a user. Each fact has a unique key.\n\n"
            f"Facts:\n{insight_lines}\n\n"
            f"The user wants to forget: \"{fact}\"\n\n"
            f"Which facts should be removed? Return ONLY a JSON array of keys "
            f"for facts that semantically match what the user wants to forget. "
            f"If nothing matches, return an empty array [].\n"
            f"Example output: [\"preferences_0\", \"goals_1\"]"
        )

        response = await client.send_message(
            message=prompt,
            system_prompt="You are a precise matching assistant. Return only valid JSON.",
            max_tokens=500,
            temperature=0,
            model=haiku_model,
        )

        # 4. Parse Haiku response
        text = response.content.strip()
        # Strip markdown code fences if present
        if text.startswith("```"):
            text = text.split("\n", 1)[-1] if "\n" in text else text[3:]
        if text.endswith("```"):
            text = text[:-3]
        text = text.strip()

        try:
            matched_keys = json.loads(text)
        except json.JSONDecodeError:
            logger.warning(f"Haiku returned unparseable JSON: {text}")
            return f"Could not determine which facts to remove (LLM response was unclear)."

        if not isinstance(matched_keys, list) or not matched_keys:
            return f"No matching facts found for \"{fact}\". Nothing was removed."

        # 5. Deprecate matched insights
        removed = svc.forget_insights_by_keys(user_id, matched_keys)

        if not removed:
            return f"No matching facts found for \"{fact}\". Nothing was removed."

        lines = [f"Removed {len(removed)} fact(s):"]
        for value in removed:
            lines.append(f"- {value}")
        return "\n".join(lines)
