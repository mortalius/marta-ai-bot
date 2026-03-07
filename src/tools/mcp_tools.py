"""Native pydantic-ai tools for the Telegram AI Bot."""

from typing import Any, Optional

from pydantic_ai import Agent, ModelRetry, RunContext, Tool, ToolDefinition

from ..ai.deps import BotDeps
from ..tools.locks import get_user_lock
from ..utils.logger import get_logger

logger = get_logger(__name__)


class UserDeniedError(Exception):
    """Raised when a user denies a tool approval request."""


def _parse_datetime(iso_str: str, field_name: str):
    """Parse ISO 8601 string to UTC-aware datetime."""
    from datetime import datetime as dt, timezone as tz
    try:
        parsed = dt.fromisoformat(iso_str.strip().replace("Z", "+00:00"))
        if parsed.tzinfo:
            return parsed.astimezone(tz.utc)
        return parsed.replace(tzinfo=tz.utc)
    except (ValueError, AttributeError):
        raise ModelRetry(f"Invalid {field_name}: {iso_str}")


async def _compute_next_fire_from_cron(cron_expr: str, user_timezone: str | None):
    """Compute next fire time from cron expression in user's local timezone. Returns UTC datetime."""
    from datetime import datetime as dt
    from croniter import croniter
    import pytz

    if user_timezone:
        user_tz = pytz.timezone(user_timezone)
        now_local = dt.now(user_tz)
        next_local = croniter(cron_expr, now_local).get_next(dt)
        return next_local.astimezone(pytz.utc)
    else:
        from datetime import timezone as tz
        now_utc = dt.now(tz.utc)
        next_utc = croniter(cron_expr, now_utc).get_next(dt)
        if next_utc.tzinfo is None:
            next_utc = next_utc.replace(tzinfo=tz.utc)
        return next_utc


def _normalize_labels(labels: list[str]) -> list[str]:
    """Normalize labels: split comma-separated values, strip, lowercase, deduplicate."""
    result = []
    for item in labels:
        for part in item.split(","):
            cleaned = part.strip().lower()
            if cleaned:
                result.append(cleaned)
    return list(dict.fromkeys(result))  # deduplicate preserving order


async def _validate_and_create_trigger(ctx: RunContext[BotDeps], name: str, action_type: str,
                                       payload: str, fire_at_iso: str = "",
                                       cron_expression: str = "",
                                       event_id: int = None) -> str:
    """Shared validation + creation for trigger tools. Returns formatted result string.

    For one-shot triggers: fire_at_iso is required.
    For recurring triggers: cron_expression is required, fire_at_iso is ignored.
    """
    from datetime import datetime as dt, timezone as tz

    if not name.strip() or not payload.strip():
        raise ModelRetry("name and payload are required")

    config = ctx.deps.config
    existing = await ctx.deps.trigger_repo.get_user_triggers(ctx.deps.user_id, active_only=True)
    if len(existing) >= config.trigger_max_per_user:
        raise ModelRetry(
            f"Trigger limit reached ({config.trigger_max_per_user} active triggers). "
            "Cancel some existing ones first via cancel_reminder."
        )

    cron_expr = cron_expression.strip() or None

    if cron_expr:
        # Recurring: compute next_fire_at from cron (in user's local timezone)
        try:
            from croniter import croniter
            cron = croniter(cron_expr)
            t1 = cron.get_next(dt)
            t2 = cron.get_next(dt)
            interval_minutes = (t2 - t1).total_seconds() / 60
            if interval_minutes < config.trigger_min_cron_interval_minutes:
                raise ModelRetry(
                    f"Cron interval too short ({interval_minutes:.0f}m). "
                    f"Minimum is {config.trigger_min_cron_interval_minutes}m."
                )
        except (ValueError, KeyError) as e:
            raise ModelRetry(f"Invalid cron: {e}")

        fire_at = await _compute_next_fire_from_cron(cron_expr, ctx.deps.user_timezone)
    else:
        # One-shot: fire_at_iso is required
        if not fire_at_iso.strip():
            raise ModelRetry("fire_at_iso is required for one-shot triggers (no cron_expression).")
        try:
            fire_at = dt.fromisoformat(fire_at_iso.strip().replace("Z", "+00:00"))
            if fire_at.tzinfo:
                fire_at = fire_at.astimezone(tz.utc)
            else:
                fire_at = fire_at.replace(tzinfo=tz.utc)
        except (ValueError, AttributeError):
            raise ModelRetry(f"Invalid fire_at_iso: {fire_at_iso}")

    trigger = await ctx.deps.trigger_repo.create_trigger(
        user_id=ctx.deps.user_id, name=name.strip(), action_type=action_type,
        action_payload=payload.strip(), next_fire_at=fire_at, cron_expression=cron_expr,
    )
    if event_id:
        await ctx.deps.trigger_repo.update_trigger_event(trigger.id, ctx.deps.user_id, event_id)
    type_label = "reminder" if action_type == "send_message" else "task"
    logger.info("Trigger %s created: id=%s max_fires=%s", type_label, trigger.id, trigger.max_fires)

    # Show next fire in user's local time if timezone is known
    user_tz_name = ctx.deps.user_timezone
    if user_tz_name:
        import pytz
        fire_local = fire_at.astimezone(pytz.timezone(user_tz_name))
        time_str = f"{fire_local.strftime('%Y-%m-%d %H:%M')} ({user_tz_name})"
    else:
        time_str = f"{fire_at.strftime('%Y-%m-%d %H:%M')} UTC"

    return (
        f"Trigger #{trigger.id} created: '{name.strip()}'\n"
        f"Type: {type_label}\n"
        f"Next fire: {time_str}\n"
        f"Recurring: {'yes (' + cron_expr + ')' if cron_expr else 'no (one-shot)'}"
    )


def register_tools(agent: Agent[BotDeps]) -> None:
    """Register all bot tools on the agent instance."""

    async def _require_approval(ctx: RunContext[BotDeps], tool_name: str, description: str) -> None:
        """Check if a tool requires approval and request it via inline buttons.

        Raises UserDeniedError if the user denies or the request times out.
        Silently allows if approval_manager/bot/chat_id are unavailable (e.g. trigger agents).
        """
        approval_list = ctx.deps.config.tools_require_approval
        if not approval_list or tool_name not in approval_list:
            logger.debug(f"_require_approval skip: tool={tool_name}, list={approval_list}")
            return
        am = ctx.deps.approval_manager
        if not am or not ctx.deps.bot or not ctx.deps.chat_id:
            logger.warning(
                f"_require_approval skip (missing deps): am={am is not None}, "
                f"bot={ctx.deps.bot is not None}, chat_id={ctx.deps.chat_id}"
            )
            return
        logger.info(f"_require_approval requesting: tool={tool_name}, desc={description!r}")
        approved = await am.request_approval(ctx.deps.bot, ctx.deps.chat_id, description)
        if not approved:
            raise UserDeniedError(description)

    # ── Memory tools ──────────────────────────────────────────────────

    @agent.tool
    async def remember_fact(ctx: RunContext[BotDeps], fact: str) -> str:
        """Save a fact or piece of information about the user to long-term memory.
        Call this when the user shares personal info, preferences, goals, or asks
        you to remember something. Each call appends one fact.
        Memory is limited to ~200 facts. If the limit is reached, you must call
        get_memory, then replace_memory to consolidate/remove outdated facts first.

        Args:
            fact: The fact to save about the user.
        """
        fact = fact.strip()
        if not fact:
            raise ModelRetry("No fact provided.")
        async with get_user_lock(ctx.deps.user_id):
            max_facts = ctx.deps.config.memory_max_facts
            current_count = await ctx.deps.memory_repo.count_memory_facts(ctx.deps.user_id)
            if current_count >= max_facts:
                raise ModelRetry(
                    f"Memory limit reached ({current_count}/{max_facts} facts). "
                    "Call get_memory first, then use replace_memory to consolidate, "
                    "remove outdated or duplicate facts, and free up space before adding new ones."
                )
            updated = await ctx.deps.memory_repo.append_to_memory(ctx.deps.user_id, fact)
            count = len([l for l in updated.split("\n") if l.strip()])
            logger.info(f"remember_fact for user {ctx.deps.user_id} ({len(fact)} chars, {count}/{max_facts} facts)")
            return f"Fact saved. Current memory has {count}/{max_facts} entries."

    @agent.tool
    async def get_memory(ctx: RunContext[BotDeps]) -> str:
        """Retrieve all currently stored facts about the user from long-term memory.
        Always call this before replace_memory to ensure you have the latest version
        and don't accidentally lose recently added facts.
        """
        text = await ctx.deps.memory_repo.get_memory_text(ctx.deps.user_id)
        if not text:
            return "Memory is empty. No facts stored yet."
        return text

    @agent.tool
    async def replace_memory(ctx: RunContext[BotDeps], memory_text: str) -> str:
        """Replace the entire user memory with a new version. Use this to reorganize,
        deduplicate, or remove outdated facts. The new text completely replaces
        the old one. Format: one fact per line, each starting with '- '.
        IMPORTANT: Always call get_memory first to get the current version.

        Args:
            memory_text: The complete new memory text to replace the old one.
        """
        text = memory_text.strip()
        max_facts = ctx.deps.config.memory_max_facts
        lines = [l for l in text.split("\n") if l.strip()]
        if len(lines) > max_facts:
            raise ModelRetry(
                f"Too many facts ({len(lines)}). Maximum allowed: {max_facts}. "
                "Please consolidate or remove some facts."
            )
        async with get_user_lock(ctx.deps.user_id):
            await ctx.deps.memory_repo.set_memory_text(ctx.deps.user_id, text)
        logger.info(f"replace_memory for user {ctx.deps.user_id}: {len(lines)}/{max_facts} facts")
        return f"Memory replaced. Now contains {len(lines)}/{max_facts} entries."

    # ── Weather ───────────────────────────────────────────────────────

    @agent.tool
    async def get_weather(ctx: RunContext[BotDeps], location: str) -> str:
        """Get current weather for a location. Returns temperature, humidity, wind speed.

        Args:
            location: City or location name to get weather for.
        """
        import aiohttp
        logger.info(f"get_weather for user {ctx.deps.user_id}: location={location!r}")
        try:
            async with aiohttp.ClientSession() as session:
                geo_url = f"https://geocoding-api.open-meteo.com/v1/search?name={location}&count=1"
                async with session.get(geo_url) as resp:
                    geo_data = await resp.json()
                if not geo_data.get("results"):
                    return f"Location '{location}' not found."

                result = geo_data["results"][0]
                lat, lon = result["latitude"], result["longitude"]
                name = result.get("name", location)

                weather_url = (
                    f"https://api.open-meteo.com/v1/forecast?"
                    f"latitude={lat}&longitude={lon}"
                    f"&current=temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code"
                )
                async with session.get(weather_url) as resp:
                    weather_data = await resp.json()

                current = weather_data.get("current", {})
                return (
                    f"Weather in {name}:\n"
                    f"Temperature: {current.get('temperature_2m', 'N/A')}°C\n"
                    f"Humidity: {current.get('relative_humidity_2m', 'N/A')}%\n"
                    f"Wind: {current.get('wind_speed_10m', 'N/A')} km/h"
                )
        except Exception as e:
            raise ModelRetry(f"Weather error: {e}")

    # ── Web search (conditional via prepare) ──────────────────────────

    async def _web_search_prepare(
        ctx: RunContext[BotDeps], tool_def: ToolDefinition
    ) -> ToolDefinition | None:
        """Hide web_search tool when Tavily API key is not configured."""
        if ctx.deps.tavily_api_key:
            return tool_def
        return None

    @agent.tool(prepare=_web_search_prepare)
    async def web_search(ctx: RunContext[BotDeps], query: str, max_results: int = 5) -> str:
        """Search the web for current information. Use for news, facts, or anything
        you don't know or that might have changed recently.

        Args:
            query: Search query string.
            max_results: Maximum number of results to return (default 5).
        """
        from tavily import TavilyClient
        logger.info(f"web_search for user {ctx.deps.user_id}: query={query!r}, max_results={max_results}")
        try:
            client = TavilyClient(api_key=ctx.deps.tavily_api_key)
            results = client.search(query=query, max_results=max_results)
            text_parts = []
            if results.get("answer"):
                text_parts.append(f"Summary: {results['answer']}")
            for r in results.get("results", []):
                text_parts.append(f"- {r.get('title', '')}: {r.get('content', '')[:ctx.deps.web_search_snippet_length]} ({r.get('url', '')})")
            return "\n".join(text_parts) or "No results found."
        except Exception as e:
            raise ModelRetry(f"Search error: {e}")

    # ── Web fetch ─────────────────────────────────────────────────────

    @agent.tool
    async def web_fetch(ctx: RunContext[BotDeps], url: str) -> str:
        """Fetch and extract readable content from a URL. Use when the user shares a link.

        Args:
            url: The URL to fetch content from.
        """
        import httpx
        logger.info(f"web_fetch for user {ctx.deps.user_id}: url={url!r}")
        max_len = ctx.deps.web_fetch_max_length
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
                resp = await client.get(url)
                html = resp.text
            try:
                import trafilatura
                text = trafilatura.extract(html) or ""
            except ImportError:
                text = html[:max_len]
            text = text[:max_len]
            return text or "Could not extract content."
        except Exception as e:
            raise ModelRetry(f"Fetch error: {e}")

    # ── Image search ──────────────────────────────────────────────────

    @agent.tool
    async def search_images(ctx: RunContext[BotDeps], query: str, max_results: int = 3) -> str:
        """Search for images on the web. Use when the user asks for pictures, photos,
        or images of something. Returns image URLs with titles. Include the best
        results as ![caption](url) in your response so the bot sends them as photos.

        Args:
            query: Image search query.
            max_results: Maximum images to return (default 3, max 5).
        """
        import asyncio
        from duckduckgo_search import DDGS

        max_results = min(max_results, 5)
        logger.info(f"search_images for user {ctx.deps.user_id}: query={query!r}, max_results={max_results}")
        try:
            loop = asyncio.get_event_loop()
            results = await loop.run_in_executor(
                None,
                lambda: DDGS().images(keywords=query, safesearch="moderate", max_results=max_results),
            )
            if not results:
                return "No images found."
            text_parts = []
            for r in results:
                title = r.get("title", "Image")
                img_url = r.get("image", "")
                source = r.get("source", "")
                text_parts.append(f"- {title}: {img_url} (source: {source})")
            return "\n".join(text_parts)
        except Exception as e:
            raise ModelRetry(f"Image search error: {e}")

    # ── YouTube transcript ────────────────────────────────────────────

    @agent.tool
    async def youtube_transcript(ctx: RunContext[BotDeps], url: str) -> str:
        """Get the transcript (subtitles) of a YouTube video. Use when the user sends
        a YouTube link and asks for a summary, translation, or analysis of the video.
        Returns the full transcript text with a label indicating subtitle type and language.

        Args:
            url: YouTube video URL.
        """
        import re
        import asyncio
        from youtube_transcript_api import YouTubeTranscriptApi

        url = url.strip()
        logger.info(f"youtube_transcript for user {ctx.deps.user_id}: url={url!r}")
        if not url:
            raise ModelRetry("No URL provided.")

        video_id = None
        patterns = [
            r"(?:youtube\.com/watch\?.*v=|youtu\.be/|youtube\.com/shorts/)([a-zA-Z0-9_-]{11})",
        ]
        for pattern in patterns:
            match = re.search(pattern, url)
            if match:
                video_id = match.group(1)
                break

        if not video_id:
            raise ModelRetry(f"Could not extract video ID from URL: {url}")

        try:
            ytt_api = YouTubeTranscriptApi()
            loop = asyncio.get_event_loop()
            transcript_list = await loop.run_in_executor(
                None, lambda: ytt_api.list(video_id)
            )

            manual = []
            auto = []
            for t in transcript_list:
                if not t.is_generated:
                    manual.append(t)
                else:
                    auto.append(t)

            chosen = None
            label = ""

            if manual:
                lang_map = {t.language_code: t for t in manual}
                if "ru" in lang_map:
                    chosen = lang_map["ru"]
                elif "en" in lang_map:
                    chosen = lang_map["en"]
                else:
                    chosen = manual[0]
                label = f"[Manual subtitles, {chosen.language_code}]"

            if not chosen and auto:
                lang_map = {t.language_code: t for t in auto}
                if "en" in lang_map:
                    chosen = lang_map["en"]
                elif "ru" in lang_map:
                    chosen = lang_map["ru"]
                else:
                    chosen = auto[0]
                label = f"[Auto subtitles, {chosen.language_code}]"

            if not chosen:
                return "No subtitles available for this video."

            segments = await loop.run_in_executor(None, chosen.fetch)
            text = " ".join(s.text for s in segments)
            return f"{label}\n\n{text}"

        except Exception as e:
            error_msg = str(e)
            if "disabled" in error_msg.lower() or "no transcript" in error_msg.lower():
                return "Subtitles are disabled or unavailable for this video."
            raise ModelRetry(f"YouTube transcript error: {error_msg}")

    # ── Calendar tools ────────────────────────────────────────────────

    @agent.tool
    async def create_reminder(
        ctx: RunContext[BotDeps],
        name: str,
        message: str,
        fire_at_iso: str = "",
        cron_expression: str = "",
        event_id: int = 0,
    ) -> str:
        """Create a reminder — sends exact text at the specified time. No AI processing.
        Use for: notifications, greetings, simple reminders where exact text is known.
        Can be linked to a calendar event (e.g., "remind 1 hour before meeting").

        One of fire_at_iso or cron_expression is required:
        - One-shot: provide fire_at_iso (UTC ISO 8601). CONVERT user's local time to UTC!
        - Recurring: provide cron_expression only. fire_at_iso is ignored.
          Cron is in USER'S LOCAL timezone (e.g. '0 9 * * 1-5' = weekdays 9am local).
          Do NOT convert cron hours to UTC.
        If user's timezone is not set, ask them first and use set_timezone.

        Args:
            name: Short descriptive name.
            message: The exact text to deliver at fire time.
            fire_at_iso: When to fire (one-shot only), UTC datetime in ISO 8601 format.
            cron_expression: 5-field cron in user's local timezone (recurring only).
            event_id: Optional event ID to link this reminder to a calendar event.
        """
        linked_event_id = event_id if event_id else None
        if linked_event_id and ctx.deps.event_repo:
            event = await ctx.deps.event_repo.get_event(linked_event_id, ctx.deps.user_id)
            if not event:
                raise ModelRetry(f"Event #{linked_event_id} not found.")
        return await _validate_and_create_trigger(
            ctx, name, "send_message", message, fire_at_iso, cron_expression,
            event_id=linked_event_id
        )

    @agent.tool
    async def create_task(
        ctx: RunContext[BotDeps],
        name: str,
        instruction: str,
        fire_at_iso: str = "",
        cron_expression: str = "",
    ) -> str:
        """Create an auto-task (assignment) — wakes up the agent at fire time to think and act.
        Full LLM call with access to all tools (web search, weather, memory, etc.).

        Use for: weather/news briefings, research, monitoring, anything needing fresh data or thinking.
        Examples: "каждое утро рассказывай погоду", "каждый понедельник обзор новостей по AI".

        One of fire_at_iso or cron_expression is required:
        - One-shot: provide fire_at_iso (UTC ISO 8601). CONVERT user's local time to UTC!
        - Recurring: provide cron_expression only. fire_at_iso is ignored.
          Cron is in USER'S LOCAL timezone (e.g. '0 9 * * 1-5' = weekdays 9am local).
          Do NOT convert cron hours to UTC.
        If user's timezone is not set, ask them first and use set_timezone.

        Args:
            name: Short descriptive name.
            instruction: What the agent should do at fire time (e.g. "Check weather and report forecast").
            fire_at_iso: When to fire (one-shot only), UTC datetime in ISO 8601 format.
            cron_expression: 5-field cron in user's local timezone (recurring only).
        """
        return await _validate_and_create_trigger(ctx, name, "agent_process", instruction, fire_at_iso, cron_expression)

    @agent.tool
    async def list_schedule(ctx: RunContext[BotDeps]) -> str:
        """List user's active reminders and auto-tasks (scheduled assignments).
        Use when user asks about their reminders, tasks, or schedule."""
        triggers = await ctx.deps.trigger_repo.get_user_triggers(ctx.deps.user_id, active_only=True)
        if not triggers:
            return "No active reminders or tasks."
        type_label = {"send_message": "reminder", "agent_process": "task"}
        # Show times in user's local timezone if available
        user_tz_name = ctx.deps.user_timezone
        user_tz_obj = None
        if user_tz_name:
            import pytz
            user_tz_obj = pytz.timezone(user_tz_name)
        lines = []
        for t in triggers:
            label = type_label.get(t.action_type, t.action_type)
            schedule = f"cron: {t.cron_expression}" if t.cron_expression else "one-shot"
            fired = f", fired {t.fire_count}x" if t.fire_count > 0 else ""
            if user_tz_obj and t.next_fire_at:
                fire_str = t.next_fire_at.astimezone(user_tz_obj).strftime('%Y-%m-%d %H:%M')
            else:
                fire_str = f"{t.next_fire_at.strftime('%Y-%m-%d %H:%M')} UTC" if t.next_fire_at else "N/A"
            lines.append(
                f"- Header: '{t.name}', Text: \"{t.action_payload}\", "
                f"Type: {label}, Next fire: {fire_str}, "
                f"{schedule}{fired} (id={t.id})"
            )
        return "\n".join(lines)

    @agent.tool
    async def cancel_reminder(ctx: RunContext[BotDeps], trigger_id: int) -> str:
        """Cancel a scheduled reminder or auto-task (assignment) by its ID.

        Args:
            trigger_id: The ID of the reminder/task to cancel (from list_schedule).
        """
        if await ctx.deps.trigger_repo.cancel_trigger(trigger_id, ctx.deps.user_id):
            return f"Reminder/task #{trigger_id} cancelled."
        raise ModelRetry(f"Reminder/task #{trigger_id} not found or already inactive.")

    @agent.tool
    async def create_event(
        ctx: RunContext[BotDeps],
        title: str,
        start_at_iso: str,
        end_at_iso: str = "",
        all_day: bool = False,
        location: str = "",
        description: str = "",
    ) -> str:
        """Create a calendar event — a time block in the user's schedule.
        Use for appointments, meetings, plans, deadlines. Events are NOT executed —
        they exist in the calendar for reference.

        Examples: "обед с Леной в 14:00-15:00", "дедлайн проекта 10 марта",
        "день рождения мамы" (all_day=true).

        Args:
            title: Event name.
            start_at_iso: Start time as UTC ISO 8601. Convert user's local time to UTC.
            end_at_iso: End time as UTC ISO 8601. Optional for point-in-time events.
            all_day: True for whole-day events (birthdays, holidays, deadlines).
            location: Optional location/place.
            description: Optional details.
        """
        if not title.strip():
            raise ModelRetry("title is required")
        if not ctx.deps.event_repo:
            raise ModelRetry("Event repository not available.")

        start_at = _parse_datetime(start_at_iso, "start_at_iso")
        end_at = _parse_datetime(end_at_iso, "end_at_iso") if end_at_iso.strip() else None

        if end_at and end_at <= start_at:
            raise ModelRetry("end_at must be after start_at")

        event = await ctx.deps.event_repo.create_event(
            user_id=ctx.deps.user_id, title=title.strip(),
            start_at=start_at, end_at=end_at, all_day=all_day,
            location=location.strip() or None,
            description=description.strip(),
        )
        # Show time in user's local timezone
        user_tz_name = ctx.deps.user_timezone
        if user_tz_name:
            import pytz
            tz_obj = pytz.timezone(user_tz_name)
            start_str = start_at.astimezone(tz_obj).strftime('%Y-%m-%d %H:%M')
            end_str = f" – {end_at.astimezone(tz_obj).strftime('%H:%M')}" if end_at else ""
        else:
            start_str = f"{start_at.strftime('%Y-%m-%d %H:%M')} UTC"
            end_str = f" – {end_at.strftime('%H:%M')} UTC" if end_at else ""
        return (
            f"Event #{event.id} created: '{title.strip()}'\n"
            f"When: {start_str}{end_str}"
            + (f"\nLocation: {location.strip()}" if location.strip() else "")
        )

    @agent.tool
    async def list_events(ctx: RunContext[BotDeps], days_ahead: int = 7, days_behind: int = 0) -> str:
        """List user's calendar events — upcoming and optionally past.

        Args:
            days_ahead: How many days ahead to show (default 7, max 90).
            days_behind: How many days back to show (default 0 = only future, max 90).
                         Use when user asks about past events, history, or "what happened last week".
        """
        from datetime import datetime as dt, timezone as tz, timedelta

        if not ctx.deps.event_repo:
            raise ModelRetry("Event repository not available.")

        days_ahead = min(max(days_ahead, 0), 90)
        days_behind = min(max(days_behind, 0), 90)
        if not days_ahead and not days_behind:
            days_ahead = 7  # fallback to default
        now = dt.now(tz.utc)
        from_date = now - timedelta(days=days_behind) if days_behind else now
        to_date = now + timedelta(days=days_ahead) if days_ahead else now

        events = await ctx.deps.event_repo.get_user_events(
            ctx.deps.user_id, from_date=from_date, to_date=to_date
        )
        if not events:
            if days_behind and not days_ahead:
                return f"No events in the last {days_behind} days."
            elif days_behind:
                return f"No events from {days_behind} days ago to {days_ahead} days ahead."
            return f"No events in the next {days_ahead} days."

        # Show times in user's local timezone
        user_tz_name = ctx.deps.user_timezone
        tz_obj = None
        if user_tz_name:
            import pytz
            tz_obj = pytz.timezone(user_tz_name)

        lines = []
        for e in events:
            if e.all_day:
                time_str = e.start_at.strftime("%Y-%m-%d") + " (all day)"
            elif tz_obj:
                local_start = e.start_at.astimezone(tz_obj)
                time_str = local_start.strftime("%Y-%m-%d %H:%M")
                if e.end_at:
                    time_str += f" – {e.end_at.astimezone(tz_obj).strftime('%H:%M')}"
            else:
                time_str = e.start_at.strftime("%Y-%m-%d %H:%M")
                if e.end_at:
                    time_str += f" – {e.end_at.strftime('%H:%M')}"
                time_str += " UTC"
            loc = f", {e.location}" if e.location else ""
            lines.append(f"- '{e.title}', {time_str}{loc} (id={e.id})")
        return "\n".join(lines)

    @agent.tool
    async def update_event(
        ctx: RunContext[BotDeps],
        event_id: int,
        title: str = "",
        start_at_iso: str = "",
        end_at_iso: str = "",
        location: str = "",
        description: str = "",
    ) -> str:
        """Update an existing calendar event. Only provide fields that should change.

        Args:
            event_id: The ID of the event to update (from list_events).
            title: New title. Omit to keep unchanged.
            start_at_iso: New start time as UTC ISO 8601. Omit to keep unchanged.
            end_at_iso: New end time as UTC ISO 8601. Omit to keep unchanged.
            location: New location. Omit to keep unchanged.
            description: New description. Omit to keep unchanged.
        """
        if not ctx.deps.event_repo:
            raise ModelRetry("Event repository not available.")

        kwargs = {}
        if title.strip():
            kwargs["title"] = title.strip()
        if start_at_iso.strip():
            kwargs["start_at"] = _parse_datetime(start_at_iso, "start_at_iso")
        if end_at_iso.strip():
            kwargs["end_at"] = _parse_datetime(end_at_iso, "end_at_iso")
        if location.strip():
            kwargs["location"] = location.strip()
        if description.strip():
            kwargs["description"] = description.strip()

        if not kwargs:
            raise ModelRetry("At least one field must be provided to update.")

        event = await ctx.deps.event_repo.update_event(event_id, ctx.deps.user_id, **kwargs)
        if not event:
            raise ModelRetry(f"Event #{event_id} not found or does not belong to user.")
        return f"Event #{event_id} updated: '{event.title}'"

    @agent.tool
    async def delete_event(ctx: RunContext[BotDeps], event_id: int) -> str:
        """Delete a calendar event. Linked reminders will remain but become standalone.

        Args:
            event_id: The ID of the event to delete (from list_events).
        """
        if not ctx.deps.event_repo:
            raise ModelRetry("Event repository not available.")
        ok = await ctx.deps.event_repo.delete_event(event_id, ctx.deps.user_id)
        if not ok:
            raise ModelRetry(f"Event #{event_id} not found or does not belong to user.")
        return f"Event #{event_id} deleted."

    # ── Timezone ──────────────────────────────────────────────────────

    @agent.tool
    async def set_timezone(ctx: RunContext[BotDeps], timezone: str) -> str:
        """Set user's timezone. Use IANA names (e.g. 'Europe/Moscow', 'America/New_York').
        Ask the user before creating triggers if timezone is unknown.

        Args:
            timezone: IANA timezone name.
        """
        import pytz
        tz_str = timezone.strip()
        if not tz_str:
            raise ModelRetry("timezone is required")
        try:
            pytz.timezone(tz_str)
        except pytz.exceptions.UnknownTimeZoneError:
            raise ModelRetry(f"Unknown timezone: {tz_str}")
        await ctx.deps.user_repo.update_timezone(ctx.deps.user_id, tz_str)
        return f"Timezone set to {tz_str}."

    # ── Note tools ────────────────────────────────────────────────────

    @agent.tool
    async def create_note(ctx: RunContext[BotDeps], title: str, content: str, labels: list[str] | None = None) -> str:
        """Create a new personal note.
        Use when the user asks to save, write down, or remember a note, list, or any structured text.
        To update an existing note, use edit_note instead.

        Args:
            title: Note title. Must be unique — fails if a note with this title already exists.
            content: Note content.
            labels: Optional list of labels. Prefer reusing user's existing labels.
        """
        cfg = ctx.deps.config
        title = title.strip()
        content = content.strip()
        if not title:
            raise ModelRetry("Title is required.")
        if not content:
            raise ModelRetry("Content is required.")
        if len(title) > cfg.note_max_title_length:
            raise ModelRetry(f"Title too long (max {cfg.note_max_title_length} chars, now {len(title)}).")
        if len(content) > cfg.note_max_content_length:
            raise ModelRetry(f"Content too long (max {cfg.note_max_content_length} chars, now {len(content)}).")

        note_repo = ctx.deps.note_repo
        user_id = ctx.deps.user_id

        # Validate labels
        if labels is not None:
            labels = _normalize_labels(labels)
            if len(labels) > cfg.note_max_labels_per_note:
                raise ModelRetry(f"Too many labels (max {cfg.note_max_labels_per_note}).")
            existing_labels = await note_repo.get_user_labels(user_id)
            new_labels = [l for l in labels if l not in existing_labels]
            if len(existing_labels) + len(new_labels) > cfg.note_max_labels_per_user:
                raise ModelRetry(
                    f"Label limit reached ({cfg.note_max_labels_per_user} unique labels). "
                    f"Existing labels: {', '.join(existing_labels)}"
                )

        existing = await note_repo.get_note_by_title(user_id, title)
        if existing:
            raise ModelRetry(
                f"Note with title '{title}' already exists (#{existing.id}). "
                f"Use edit_note(note_id={existing.id}) to update it, or choose a different title."
            )
        if await note_repo.count_user_notes(user_id) >= cfg.note_max_per_user:
            raise ModelRetry(f"Note limit reached ({cfg.note_max_per_user}). Delete some notes first.")

        note = await note_repo.upsert_note(user_id, title, content, labels)
        label_info = f" Labels: {', '.join(note.labels)}" if note.labels else ""
        return f"Note #{note.id} '{title}' created.{label_info}"

    @agent.tool
    async def edit_note(
        ctx: RunContext[BotDeps], note_id: int,
        title: str | None = None, content: str | None = None,
        labels: list[str] | None = None,
    ) -> str:
        """Edit an existing note by ID. Only provided fields are updated.
        Use when the user asks to change, update, or add content to a note's title, content, or labels.
        Call list_notes first to find the note ID, then get_note to read current content before editing.

        Args:
            note_id: The ID of the note to edit.
            title: New title. Omit to keep unchanged.
            content: New content. Omit to keep unchanged.
            labels: New full list of labels. Omit to keep unchanged.
        """
        cfg = ctx.deps.config
        note_repo = ctx.deps.note_repo
        user_id = ctx.deps.user_id

        if title is not None:
            title = title.strip()
            if not title:
                raise ModelRetry("Title cannot be empty.")
            if len(title) > cfg.note_max_title_length:
                raise ModelRetry(f"Title too long (max {cfg.note_max_title_length} chars).")

        if content is not None:
            content = content.strip()
            if not content:
                raise ModelRetry("Content cannot be empty.")
            if len(content) > cfg.note_max_content_length:
                raise ModelRetry(f"Content too long (max {cfg.note_max_content_length} chars).")

        if labels is not None:
            labels = _normalize_labels(labels)
            if len(labels) > cfg.note_max_labels_per_note:
                raise ModelRetry(f"Too many labels (max {cfg.note_max_labels_per_note}).")
            existing_labels = await note_repo.get_user_labels(user_id)
            note_obj = await note_repo.get_note_by_id(note_id, user_id)
            current_note_labels = set(note_obj.labels) if note_obj else set()
            new_labels = [l for l in labels if l not in existing_labels and l not in current_note_labels]
            if len(existing_labels) + len(new_labels) > cfg.note_max_labels_per_user:
                raise ModelRetry(
                    f"Label limit reached ({cfg.note_max_labels_per_user} unique labels). "
                    f"Existing labels: {', '.join(existing_labels)}"
                )

        note = await note_repo.update_note_by_id(note_id, user_id, title, content, labels)
        if not note:
            raise ModelRetry(f"Note #{note_id} not found.")

        label_info = f" Labels: {', '.join(note.labels)}" if note.labels else ""
        return f"Note #{note.id} '{note.title}' updated.{label_info}"

    @agent.tool
    async def list_notes(ctx: RunContext[BotDeps]) -> str:
        """Get the list of all user's note titles with IDs and labels.
        ALWAYS call this FIRST before get_note, delete_note, edit_note, or label operations.
        """
        notes = await ctx.deps.note_repo.get_user_notes(ctx.deps.user_id)
        if not notes:
            return "No notes saved yet."
        lines = [f"Notes ({len(notes)}):"]
        for n in notes:
            label_str = f" [{', '.join(n.labels)}]" if n.labels else ""
            lines.append(f"#{n.id} {n.title}{label_str}")
        # Also list all unique labels
        all_labels = set()
        for n in notes:
            for l in (n.labels or []):
                all_labels.add(l)
        if all_labels:
            lines.append(f"\nUser's labels: {', '.join(sorted(all_labels))}")
        return "\n".join(lines)

    @agent.tool
    async def get_note(ctx: RunContext[BotDeps], title: str) -> str:
        """Read a specific note's full content into your context for processing
        (summarize, translate, analyze, edit, answer questions about it).
        Title must be EXACT - get it from list_notes first.

        Args:
            title: Exact note title.
        """
        title = title.strip()
        if not title:
            raise ModelRetry("Title is required. Call list_notes first to see available titles.")
        note = await ctx.deps.note_repo.get_note_by_title(ctx.deps.user_id, title)
        if not note:
            return f"Note '{title}' not found. Call list_notes to see exact titles."
        return (
            f"Note #{note.id}: {note.title}\n\n{note.content}\n\n"
            f"(updated: {note.updated_at.strftime('%Y-%m-%d %H:%M')})"
        )

    @agent.tool
    async def delete_note(ctx: RunContext[BotDeps], note_id: int) -> str:
        """Delete a user's personal note by its ID.
        Call list_notes first to find the note ID.

        Args:
            note_id: The ID of the note to delete.
        """
        # Get note title for approval message
        note = await ctx.deps.note_repo.get_note_by_id(note_id, ctx.deps.user_id)
        if not note:
            raise ModelRetry(f"Note #{note_id} not found.")

        # Request approval via inline buttons
        try:
            await _require_approval(ctx, "delete_note", f"удалить заметку «{note.title}»")
        except UserDeniedError:
            return f"User denied deletion of note '{note.title}'. Note was not deleted."

        if await ctx.deps.note_repo.delete_note(note_id, ctx.deps.user_id):
            logger.info(f"delete_note for user {ctx.deps.user_id}: id={note_id} title={note.title!r}")
            return f"Note #{note_id} '{note.title}' deleted."
        raise ModelRetry(f"Note #{note_id} not found.")

    @agent.tool
    async def add_note_label(ctx: RunContext[BotDeps], note_id: int, label: str) -> str:
        """Add a label to a note. Prefer reusing existing user labels for consistency.
        Call list_notes first to see note IDs and existing labels.

        Args:
            note_id: The ID of the note.
            label: Label to add (lowercase, trimmed).
        """
        cfg = ctx.deps.config
        note_repo = ctx.deps.note_repo
        user_id = ctx.deps.user_id

        label = label.strip().lower()
        if not label:
            raise ModelRetry("Label cannot be empty.")
        if "," in label:
            raise ModelRetry(
                f"Only one label at a time. Got '{label}'. "
                "Call add_note_label separately for each label."
            )

        note = await note_repo.get_note_by_id(note_id, user_id)
        if not note:
            raise ModelRetry(f"Note #{note_id} not found.")

        current = note.labels or []
        if label in current:
            return f"Note #{note_id} already has label '{label}'."
        if len(current) >= cfg.note_max_labels_per_note:
            raise ModelRetry(f"Note already has {cfg.note_max_labels_per_note} labels (max). Remove one first.")

        # Check user-wide label limit
        all_labels = await note_repo.get_user_labels(user_id)
        if label not in all_labels and len(all_labels) >= cfg.note_max_labels_per_user:
            raise ModelRetry(
                f"Label limit reached ({cfg.note_max_labels_per_user} unique labels). "
                f"Existing: {', '.join(all_labels)}"
            )

        updated = await note_repo.add_note_label(note_id, user_id, label)
        if not updated:
            raise ModelRetry(f"Note #{note_id} not found.")
        return f"Label '{label}' added to note #{note_id} '{updated.title}'. Labels: {', '.join(updated.labels)}"

    @agent.tool
    async def delete_note_label(ctx: RunContext[BotDeps], note_id: int, label: str) -> str:
        """Remove a label from a note.

        Args:
            note_id: The ID of the note.
            label: Label to remove.
        """
        note_repo = ctx.deps.note_repo
        user_id = ctx.deps.user_id

        label = label.strip().lower()
        if not label:
            raise ModelRetry("Label cannot be empty.")

        note = await note_repo.get_note_by_id(note_id, user_id)
        if not note:
            raise ModelRetry(f"Note #{note_id} not found.")

        if label not in (note.labels or []):
            return f"Note #{note_id} doesn't have label '{label}'."

        updated = await note_repo.remove_note_label(note_id, user_id, label)
        if not updated:
            raise ModelRetry(f"Note #{note_id} not found.")
        remaining = ', '.join(updated.labels) if updated.labels else 'none'
        return f"Label '{label}' removed from note #{note_id}. Remaining labels: {remaining}"

    @agent.tool
    async def generate_note_link(ctx: RunContext[BotDeps], note_id: int) -> str:
        """Send an inline button that opens a specific note in the Mini App.
        Use when the user might want to view or edit a note in the full UI.

        Args:
            note_id: The ID of the note to link to.
        """
        note = await ctx.deps.note_repo.get_note_by_id(note_id, ctx.deps.user_id)
        if not note:
            raise ModelRetry(f"Note #{note_id} not found.")

        webapp_url = ctx.deps.config.webapp_url
        if not webapp_url or not ctx.deps.bot or not ctx.deps.chat_id:
            return f"Note #{note_id} '{note.title}' — Mini App not available."

        from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

        # Deep link: use URL hash (start_param only works via t.me links)
        link_url = f"{webapp_url}#note_{note_id}"
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton(
                f"📝 {note.title}",
                web_app=WebAppInfo(url=link_url),
            )
        ]])
        await ctx.deps.bot.send_message(
            chat_id=ctx.deps.chat_id,
            text=f"Заметка «{note.title}»:",
            reply_markup=keyboard,
        )
        logger.info(f"generate_note_link for user {ctx.deps.user_id}: note #{note_id}")
        return f"Link to note '{note.title}' sent to chat."

    # ── Persona tools ─────────────────────────────────────────────────

    @agent.tool
    async def list_personas(ctx: RunContext[BotDeps]) -> str:
        """List available persona styles. Each persona has a unique communication style and character.
        Show the user their options so they can choose.
        """
        from ..ai.prompts import PERSONAS
        lines = []
        current = "marta"
        user = await ctx.deps.user_repo.get_user(ctx.deps.user_id)
        if user:
            current = user.persona or "marta"
        for key, p in PERSONAS.items():
            marker = " (current)" if key == current else ""
            lines.append(f"- {p.name}{marker}: {p.description}")
        return "\n".join(lines)

    @agent.tool
    async def set_persona(ctx: RunContext[BotDeps], persona_name: str) -> str:
        """Switch to a different persona style. The personality and communication tone will change.
        Use list_personas first to show available options. After switching, the next message
        will use the new persona.

        Args:
            persona_name: Name of the persona to switch to.
        """
        from ..ai.prompts import PERSONAS
        name = persona_name.strip().lower()

        if name not in PERSONAS:
            available = ", ".join(PERSONAS.keys())
            raise ModelRetry(f"Unknown persona: '{name}'. Available: {available}")

        user = await ctx.deps.user_repo.get_user(ctx.deps.user_id)
        old_name = user.persona if user else "marta"
        if old_name == name:
            return f"Already using persona '{PERSONAS[name].name}'."

        # Request user approval if configured
        new_p = PERSONAS[name]
        try:
            await _require_approval(ctx, "set_persona", f"смена персоны на «{new_p.name}»")
        except UserDeniedError:
            return f"User denied persona change to '{new_p.name}'. Persona was not changed."

        # Update in DB
        await ctx.deps.user_repo.update_persona(ctx.deps.user_id, name)

        # Update menu button emoji
        if ctx.deps.bot and ctx.deps.chat_id:
            from ..utils.telegram import update_menu_button_emoji
            await update_menu_button_emoji(ctx.deps.bot, ctx.deps.chat_id, name, ctx.deps.config.webapp_url)

        # Mark for context preservation — the transformation message
        # will be sent by initialize_session_with_context
        try:
            ctx.deps.history_manager.mark_context_init(ctx.deps.user_id, old_name, name)
        except Exception as e:
            logger.error(f"Failed to mark context init for user {ctx.deps.user_id}: {e}")

        logger.info(f"set_persona for user {ctx.deps.user_id}: {old_name} -> {name}")

        return f"Persona switched from {PERSONAS[old_name].name} to {new_p.name}. Acknowledge the switch in one short sentence — the detailed transformation message will be sent separately."
