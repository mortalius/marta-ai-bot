"""MCP tools for the Telegram AI Bot — registered via Claude Agent SDK."""

from typing import Any, Optional
from claude_agent_sdk import tool, create_sdk_mcp_server

from ..utils.logger import get_logger

logger = get_logger(__name__)

# Canonical list of MCP tool names — used by session_manager.py and trigger_scheduler.py
MCP_TOOL_NAMES = [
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


def create_bot_mcp_server(
    user_id: int,
    memory_repo: Any,
    trigger_repo: Any = None,
    user_repo: Any = None,
    config: Any = None,
    user_timezone: Optional[str] = None,
    tavily_api_key: Optional[str] = None,
    web_fetch_max_length: int = 5000,
):
    """Create an MCP server with bot tools scoped to a specific user.

    Called once per user session. Tools capture user_id via closure.
    """

    @tool(
        "remember_fact",
        "Save a fact or piece of information about the user to long-term memory. "
        "Call this when the user shares personal info, preferences, goals, or asks "
        "you to remember something. Each call appends one fact.",
        {"fact": str},
    )
    async def remember_fact(args: dict[str, Any]) -> dict[str, Any]:
        fact = args.get("fact", "").strip()
        if not fact:
            return {"content": [{"type": "text", "text": "No fact provided."}], "is_error": True}
        updated = memory_repo.append_to_memory(user_id, fact)
        logger.info(f"remember_fact for user {user_id} ({len(fact)} chars)")
        return {"content": [{"type": "text", "text": f"Fact saved. Current memory has {updated.count(chr(10)) + 1} entries."}]}

    @tool(
        "get_memory",
        "Retrieve all currently stored facts about the user from long-term memory. "
        "Always call this before replace_memory to ensure you have the latest version "
        "and don't accidentally lose recently added facts.",
        {},
    )
    async def get_memory(args: dict[str, Any]) -> dict[str, Any]:
        text = memory_repo.get_memory_text(user_id)
        if not text:
            return {"content": [{"type": "text", "text": "Memory is empty. No facts stored yet."}]}
        return {"content": [{"type": "text", "text": text}]}

    @tool(
        "replace_memory",
        "Replace the entire user memory with a new version. Use this to reorganize, "
        "deduplicate, or remove outdated facts. The new text completely replaces "
        "the old one. Format: one fact per line, each starting with '- '. "
        "IMPORTANT: Always call get_memory first to get the current version.",
        {"memory_text": str},
    )
    async def replace_memory(args: dict[str, Any]) -> dict[str, Any]:
        text = args.get("memory_text", "").strip()
        memory_repo.set_memory_text(user_id, text)
        lines = [l for l in text.split("\n") if l.strip()]
        logger.info(f"replace_memory for user {user_id}: {len(lines)} facts")
        return {"content": [{"type": "text", "text": f"Memory replaced. Now contains {len(lines)} entries."}]}

    @tool(
        "get_weather",
        "Get current weather for a location. Returns temperature, humidity, wind speed.",
        {"location": str},
    )
    async def get_weather(args: dict[str, Any]) -> dict[str, Any]:
        import aiohttp
        location = args.get("location", "")
        logger.info(f"get_weather for user {user_id}: location={location!r}")
        try:
            async with aiohttp.ClientSession() as session:
                # Geocoding
                geo_url = f"https://geocoding-api.open-meteo.com/v1/search?name={location}&count=1"
                async with session.get(geo_url) as resp:
                    geo_data = await resp.json()
                if not geo_data.get("results"):
                    return {"content": [{"type": "text", "text": f"Location '{location}' not found."}]}

                result = geo_data["results"][0]
                lat, lon = result["latitude"], result["longitude"]
                name = result.get("name", location)

                # Weather
                weather_url = (
                    f"https://api.open-meteo.com/v1/forecast?"
                    f"latitude={lat}&longitude={lon}"
                    f"&current=temperature_2m,relative_humidity_2m,wind_speed_10m,weather_code"
                )
                async with session.get(weather_url) as resp:
                    weather_data = await resp.json()

                current = weather_data.get("current", {})
                text = (
                    f"Weather in {name}:\n"
                    f"Temperature: {current.get('temperature_2m', 'N/A')}°C\n"
                    f"Humidity: {current.get('relative_humidity_2m', 'N/A')}%\n"
                    f"Wind: {current.get('wind_speed_10m', 'N/A')} km/h"
                )
                return {"content": [{"type": "text", "text": text}]}
        except Exception as e:
            return {"content": [{"type": "text", "text": f"Weather error: {e}"}], "is_error": True}

    tools_list = [remember_fact, get_memory, replace_memory, get_weather]

    # Conditional tools
    if tavily_api_key:
        @tool(
            "web_search",
            "Search the web for current information. Use for news, facts, or anything "
            "you don't know or that might have changed recently.",
            {"query": str, "max_results": int},
        )
        async def web_search(args: dict[str, Any]) -> dict[str, Any]:
            from tavily import TavilyClient
            query = args.get("query", "")
            max_results = args.get("max_results", 5)
            logger.info(f"web_search for user {user_id}: query={query!r}, max_results={max_results}")
            try:
                client = TavilyClient(api_key=tavily_api_key)
                results = client.search(query=query, max_results=max_results)
                text_parts = []
                if results.get("answer"):
                    text_parts.append(f"Summary: {results['answer']}")
                for r in results.get("results", []):
                    text_parts.append(f"- {r.get('title', '')}: {r.get('content', '')[:200]} ({r.get('url', '')})")
                return {"content": [{"type": "text", "text": "\n".join(text_parts) or "No results found."}]}
            except Exception as e:
                return {"content": [{"type": "text", "text": f"Search error: {e}"}], "is_error": True}
        tools_list.append(web_search)

    @tool(
        "web_fetch",
        "Fetch and extract readable content from a URL. Use when the user shares a link.",
        {"url": str},
    )
    async def web_fetch(args: dict[str, Any]) -> dict[str, Any]:
        import httpx
        url = args.get("url", "")
        logger.info(f"web_fetch for user {user_id}: url={url!r}")
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
                resp = await client.get(url)
                html = resp.text
            try:
                import trafilatura
                text = trafilatura.extract(html) or ""
            except ImportError:
                text = html[:web_fetch_max_length]
            text = text[:web_fetch_max_length]
            return {"content": [{"type": "text", "text": text or "Could not extract content."}]}
        except Exception as e:
            return {"content": [{"type": "text", "text": f"Fetch error: {e}"}], "is_error": True}
    tools_list.append(web_fetch)

    @tool(
        "search_images",
        "Search for images on the web. Use when the user asks for pictures, photos, "
        "or images of something. Returns image URLs with titles. Include the best "
        "results as ![caption](url) in your response so the bot sends them as photos.",
        {"query": str, "max_results": int},
    )
    async def search_images(args: dict[str, Any]) -> dict[str, Any]:
        import asyncio
        from duckduckgo_search import DDGS

        query = args.get("query", "")
        max_results = min(args.get("max_results", 3), 5)
        logger.info(f"search_images for user {user_id}: query={query!r}, max_results={max_results}")
        try:
            loop = asyncio.get_event_loop()
            results = await loop.run_in_executor(
                None,
                lambda: DDGS().images(keywords=query, safesearch="moderate", max_results=max_results),
            )
            if not results:
                return {"content": [{"type": "text", "text": "No images found."}]}
            text_parts = []
            for r in results:
                title = r.get("title", "Image")
                url = r.get("image", "")
                source = r.get("source", "")
                text_parts.append(f"- {title}: {url} (source: {source})")
            return {"content": [{"type": "text", "text": "\n".join(text_parts)}]}
        except Exception as e:
            return {"content": [{"type": "text", "text": f"Image search error: {e}"}], "is_error": True}
    tools_list.append(search_images)

    @tool(
        "youtube_transcript",
        "Get the transcript (subtitles) of a YouTube video. Use when the user sends "
        "a YouTube link and asks for a summary, translation, or analysis of the video. "
        "Returns the full transcript text with a label indicating subtitle type and language.",
        {"url": str},
    )
    async def youtube_transcript(args: dict[str, Any]) -> dict[str, Any]:
        import re
        import asyncio
        from youtube_transcript_api import YouTubeTranscriptApi

        url = args.get("url", "").strip()
        logger.info(f"youtube_transcript for user {user_id}: url={url!r}")
        if not url:
            return {"content": [{"type": "text", "text": "No URL provided."}], "is_error": True}

        # Parse video_id from various YouTube URL formats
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
            return {"content": [{"type": "text", "text": f"Could not extract video ID from URL: {url}"}], "is_error": True}

        try:
            ytt_api = YouTubeTranscriptApi()
            loop = asyncio.get_event_loop()
            transcript_list = await loop.run_in_executor(
                None, lambda: ytt_api.list(video_id)
            )

            # Separate manual and auto-generated transcripts
            manual = []
            auto = []
            for t in transcript_list:
                if not t.is_generated:
                    manual.append(t)
                else:
                    auto.append(t)

            chosen = None
            label = ""

            # Priority 1: manual subtitles (ru > en > any)
            if manual:
                lang_map = {t.language_code: t for t in manual}
                if "ru" in lang_map:
                    chosen = lang_map["ru"]
                elif "en" in lang_map:
                    chosen = lang_map["en"]
                else:
                    chosen = manual[0]
                label = f"[Ручные субтитры, {chosen.language_code}]"

            # Priority 2: auto subtitles (en > ru)
            if not chosen and auto:
                lang_map = {t.language_code: t for t in auto}
                if "en" in lang_map:
                    chosen = lang_map["en"]
                elif "ru" in lang_map:
                    chosen = lang_map["ru"]
                else:
                    chosen = auto[0]
                label = f"[Автоматические субтитры, {chosen.language_code}]"

            if not chosen:
                return {"content": [{"type": "text", "text": "No subtitles available for this video."}]}

            # Fetch the transcript segments
            segments = await loop.run_in_executor(None, chosen.fetch)
            text = " ".join(s.text for s in segments)

            result = f"{label}\n\n{text}"
            return {"content": [{"type": "text", "text": result}]}

        except Exception as e:
            error_msg = str(e)
            if "disabled" in error_msg.lower() or "no transcript" in error_msg.lower():
                return {"content": [{"type": "text", "text": "Subtitles are disabled or unavailable for this video."}]}
            return {"content": [{"type": "text", "text": f"YouTube transcript error: {error_msg}"}], "is_error": True}

    tools_list.append(youtube_transcript)

    # Trigger tools (always available if trigger_repo is provided)
    if trigger_repo is not None:
        @tool(
            "create_trigger",
            "Create a scheduled trigger to send a message or perform an action at a specific time. "
            "Use when user asks to be reminded, to receive scheduled updates, or to do something later.\n"
            "- action_type 'send_message': sends exact text at fire time (no LLM call, cheap) — PREFER THIS for simple reminders\n"
            "- action_type 'agent_process': wakes up the agent to think and respond (uses tools, costly) — only when agent needs to check something\n"
            "- fire_at_iso: UTC datetime in ISO 8601 format. CONVERT user's local time to UTC!\n"
            "- cron_expression: 5-field cron for recurring (e.g. '0 9 * * 1-5' = weekdays 9am)\n"
            "If user's timezone is not set, ask them first and use set_timezone.",
            {"name": str, "action_type": str, "action_payload": str,
             "fire_at_iso": str, "cron_expression": str},
        )
        async def create_trigger(args: dict[str, Any]) -> dict[str, Any]:
            from datetime import datetime as dt, timezone as tz
            name = args.get("name", "").strip()
            action_type = args.get("action_type", "").strip()
            payload = args.get("action_payload", "").strip()
            fire_at_iso = args.get("fire_at_iso", "").strip()
            cron_expr = args.get("cron_expression", "").strip() or None

            if action_type not in ("send_message", "agent_process"):
                return {"content": [{"type": "text", "text": "action_type must be 'send_message' or 'agent_process'"}], "is_error": True}
            if not name or not payload:
                return {"content": [{"type": "text", "text": "name and action_payload are required"}], "is_error": True}

            # Enforce per-user trigger limit
            existing = trigger_repo.get_user_triggers(user_id, active_only=True)
            if len(existing) >= config.trigger_max_per_user:
                return {"content": [{"type": "text", "text":
                    f"Trigger limit reached ({config.trigger_max_per_user} active triggers). "
                    "Cancel some existing triggers first."}], "is_error": True}

            try:
                fire_at = dt.fromisoformat(fire_at_iso.replace("Z", "+00:00"))
                if fire_at.tzinfo:
                    fire_at = fire_at.astimezone(tz.utc).replace(tzinfo=None)
            except (ValueError, AttributeError):
                return {"content": [{"type": "text", "text": f"Invalid fire_at_iso: {fire_at_iso}"}], "is_error": True}

            if cron_expr:
                try:
                    from croniter import croniter
                    cron = croniter(cron_expr)
                    # Validate minimum interval between fires
                    t1 = cron.get_next(dt)
                    t2 = cron.get_next(dt)
                    interval_minutes = (t2 - t1).total_seconds() / 60
                    if interval_minutes < config.trigger_min_cron_interval_minutes:
                        return {"content": [{"type": "text", "text":
                            f"Cron interval too short ({interval_minutes:.0f}m). "
                            f"Minimum is {config.trigger_min_cron_interval_minutes}m."}], "is_error": True}
                except (ValueError, KeyError) as e:
                    return {"content": [{"type": "text", "text": f"Invalid cron: {e}"}], "is_error": True}

            logger.debug(
                "create_trigger called: user_id=%s name=%r action_type=%s "
                "fire_at=%s cron=%r",
                user_id, name, action_type, fire_at, cron_expr,
            )
            trigger = trigger_repo.create_trigger(
                user_id=user_id, name=name, action_type=action_type,
                action_payload=payload, next_fire_at=fire_at, cron_expression=cron_expr,
            )
            logger.info("Trigger created: id=%s max_fires=%s", trigger.id, trigger.max_fires)
            return {"content": [{"type": "text", "text":
                f"Trigger #{trigger.id} created: '{name}'\n"
                f"Type: {action_type}\n"
                f"Next fire: {fire_at.strftime('%Y-%m-%d %H:%M')} UTC\n"
                f"Recurring: {'yes (' + cron_expr + ')' if cron_expr else 'no (one-shot)'}"}]}
        tools_list.append(create_trigger)

        @tool("list_triggers", "List user's active scheduled triggers.", {})
        async def list_triggers(args: dict[str, Any]) -> dict[str, Any]:
            triggers = trigger_repo.get_user_triggers(user_id, active_only=True)
            if not triggers:
                return {"content": [{"type": "text", "text": "No active triggers."}]}
            lines = []
            for t in triggers:
                rec = f"cron: {t.cron_expression}" if t.cron_expression else "one-shot"
                fired = f", fired {t.fire_count}x" if t.fire_count > 0 else ""
                lines.append(f"#{t.id} '{t.name}' [{t.action_type}] — next: {t.next_fire_at.strftime('%Y-%m-%d %H:%M')} UTC ({rec}{fired})")
            return {"content": [{"type": "text", "text": "\n".join(lines)}]}
        tools_list.append(list_triggers)

        @tool("cancel_trigger", "Cancel a scheduled trigger by its ID.", {"trigger_id": int})
        async def cancel_trigger(args: dict[str, Any]) -> dict[str, Any]:
            tid = args.get("trigger_id")
            if not tid:
                return {"content": [{"type": "text", "text": "trigger_id is required"}], "is_error": True}
            if trigger_repo.cancel_trigger(tid, user_id):
                return {"content": [{"type": "text", "text": f"Trigger #{tid} cancelled."}]}
            return {"content": [{"type": "text", "text": f"Trigger #{tid} not found or already inactive."}], "is_error": True}
        tools_list.append(cancel_trigger)

    if user_repo is not None:
        @tool(
            "set_timezone",
            "Set user's timezone. Use IANA names (e.g. 'Europe/Moscow', 'America/New_York'). "
            "Ask the user before creating triggers if timezone is unknown.",
            {"timezone": str},
        )
        async def set_timezone(args: dict[str, Any]) -> dict[str, Any]:
            import pytz
            tz_str = args.get("timezone", "").strip()
            if not tz_str:
                return {"content": [{"type": "text", "text": "timezone is required"}], "is_error": True}
            try:
                pytz.timezone(tz_str)
            except pytz.exceptions.UnknownTimeZoneError:
                return {"content": [{"type": "text", "text": f"Unknown timezone: {tz_str}"}], "is_error": True}
            user = user_repo.get_user(user_id)
            if user:
                user.timezone = tz_str
                user_repo.commit()
            return {"content": [{"type": "text", "text": f"Timezone set to {tz_str}."}]}
        tools_list.append(set_timezone)

    return create_sdk_mcp_server(
        name="telegram-bot-tools",
        version="1.0.0",
        tools=tools_list,
    )
