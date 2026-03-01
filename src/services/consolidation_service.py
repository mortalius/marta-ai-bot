"""Consolidation service — converts old Episodic Memory into Semantic Memory facts."""

import asyncio
import json
from datetime import datetime, timedelta
from typing import Optional

from pydantic_ai import Agent

from ..database.repository import (
    EpisodeRepository, UserMemoryRepository, UserRepository,
)
from ..utils.config import Config
from ..utils.logger import get_logger

logger = get_logger(__name__)

# Displayed in admin dashboard — see src/admin/routes.py
CONSOLIDATION_PROMPT = """\
You are analyzing a list of episodic memories (time-stamped events from a user's life).
Your task: extract any enduring facts or patterns that should be remembered permanently.

Rules:
- Only extract facts that are STILL likely to be true (enduring preferences, traits, relationships)
- Do NOT extract temporary states (was tired, was happy one day)
- Do NOT duplicate facts already in the existing memory
- Write each fact as a single "- " prefixed line
- Write in the same language as the episodes
- If no new enduring facts can be extracted, return an empty JSON array

Existing memory (do not duplicate these):
{existing_memory}

Episodes to analyze:
{episodes}

Respond ONLY with valid JSON (no markdown fences):
["- fact one", "- fact two", ...]
"""


class ConsolidationService:
    """Background service that consolidates old episodes into semantic facts."""

    def __init__(
        self,
        config: Config,
        episode_repo: EpisodeRepository,
        memory_repo: UserMemoryRepository,
        user_repo: UserRepository,
    ):
        self.config = config
        self.episode_repo = episode_repo
        self.memory_repo = memory_repo
        self.user_repo = user_repo
        self._task: Optional[asyncio.Task] = None
        self._running = False

    async def start(self) -> None:
        if not self.config.memory_consolidation_enabled:
            logger.info("ConsolidationService disabled")
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop())
        logger.info(
            "ConsolidationService started (interval=%dh, age_threshold=%dd)",
            self.config.memory_consolidation_interval_hours,
            self.config.memory_consolidation_episode_age_days,
        )

    async def stop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("ConsolidationService stopped")

    async def _run_loop(self) -> None:
        # Initial delay — don't consolidate immediately on startup
        await asyncio.sleep(60)
        while self._running:
            try:
                await self._consolidate_all_users()
            except Exception as e:
                logger.error(f"Consolidation loop error: {e}", exc_info=True)
            await asyncio.sleep(self.config.memory_consolidation_interval_hours * 3600)

    async def _consolidate_all_users(self) -> None:
        """Run consolidation for all users with old episodes."""
        users = self.user_repo.get_all_users(status_filter="approved")
        cutoff = datetime.utcnow() - timedelta(days=self.config.memory_consolidation_episode_age_days)

        for user in users:
            old_episodes = self.episode_repo.get_old_episodes(user.user_id, older_than=cutoff)
            if not old_episodes:
                continue
            try:
                await self._consolidate_user(user.user_id, old_episodes)
            except Exception as e:
                logger.error(
                    f"Consolidation failed for user {user.user_id}: {e}",
                    exc_info=True,
                )

    async def _consolidate_user(self, user_id: int, old_episodes: list) -> None:
        """Consolidate old episodes for one user."""
        existing_memory = self.memory_repo.get_memory_text(user_id)

        episodes_text = "\n".join(
            f"- {ep.event_date.strftime('%Y-%m-%d')}: {ep.content}"
            for ep in old_episodes
        )

        prompt = CONSOLIDATION_PROMPT.format(
            existing_memory=existing_memory or "(empty)",
            episodes=episodes_text,
        )

        try:
            model = self.config.openrouter_summary_model or self.config.openrouter_model
            consolidation_agent = Agent(
                f"openrouter:{model}",
                model_settings={
                    "temperature": 0.2,
                    "extra_body": {"reasoning": {"enabled": False}},
                },
            )
            result = await consolidation_agent.run(prompt)
            raw = result.output.strip()

            if raw.startswith("```"):
                raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
            new_facts = json.loads(raw)

            # Append new facts to semantic memory
            if new_facts:
                for fact in new_facts:
                    fact_text = fact.lstrip("- ").strip()
                    if fact_text:
                        self.memory_repo.append_to_memory(user_id, fact_text)
                logger.info(
                    f"Consolidation: added {len(new_facts)} facts for user {user_id} "
                    f"from {len(old_episodes)} episodes"
                )

            # Delete processed episodes
            episode_ids = [ep.id for ep in old_episodes]
            deleted = self.episode_repo.delete_episodes(episode_ids)
            logger.info(f"Consolidation: deleted {deleted} old episodes for user {user_id}")

        except json.JSONDecodeError as e:
            logger.error(f"Consolidation JSON parse failed for user {user_id}: {e}")
            # Still delete old episodes to avoid infinite retries
            episode_ids = [ep.id for ep in old_episodes]
            self.episode_repo.delete_episodes(episode_ids)
        except Exception as e:
            logger.error(f"Consolidation LLM failed for user {user_id}: {e}", exc_info=True)
