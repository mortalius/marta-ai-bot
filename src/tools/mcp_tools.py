"""MCP tools for the Telegram AI Bot — registered via Claude Agent SDK."""

from typing import Any, Optional
from claude_agent_sdk import tool, create_sdk_mcp_server

from ..utils.logger import get_logger
from ..utils.telegram import send_formatted_message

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
    "mcp__telegram-bot-tools__save_note",
    "mcp__telegram-bot-tools__get_notes",
    "mcp__telegram-bot-tools__get_note",
    "mcp__telegram-bot-tools__delete_note",
    "mcp__telegram-bot-tools__list_personas",
    "mcp__telegram-bot-tools__set_persona",
    "mcp__telegram-bot-tools__show_note",
]


def create_bot_mcp_server(
    user_id: int,
    memory_repo: Any,
    trigger_repo: Any = None,
    user_repo: Any = None,
    config: Any = None,
    note_repo: Any = None,
    session_manager: Any = None,
    user_timezone: Optional[str] = None,
    tavily_api_key: Optional[str] = None,
    web_fetch_max_length: int = 5000,
    bot: Any = None,
    chat_id: Any = None,
):
    """Create an MCP server with bot tools scoped to a specific user.

    Called once per user session. Tools capture user_id via closure.
    """

    max_facts = config.memory_max_facts if config else 200

    @tool(
        "remember_fact",
        "Save a fact or piece of information about the user to long-term memory. "
        "Call this when the user shares personal info, preferences, goals, or asks "
        "you to remember something. Each call appends one fact. "
        "Memory is limited to ~200 facts. If the limit is reached, you must call "
        "get_memory, then replace_memory to consolidate/remove outdated facts first.",
        {"fact": str},
    )
    async def remember_fact(args: dict[str, Any]) -> dict[str, Any]:
        fact = args.get("fact", "").strip()
        if not fact:
            return {"content": [{"type": "text", "text": "No fact provided."}], "is_error": True}
        current_count = memory_repo.count_memory_facts(user_id)
        if current_count >= max_facts:
            return {"content": [{"type": "text", "text":
                f"Memory limit reached ({current_count}/{max_facts} facts). "
                "Call get_memory first, then use replace_memory to consolidate, "
                "remove outdated or duplicate facts, and free up space before adding new ones."}], "is_error": True}
        updated = memory_repo.append_to_memory(user_id, fact)
        count = len([l for l in updated.split("\n") if l.strip()])
        logger.info(f"remember_fact for user {user_id} ({len(fact)} chars, {count}/{max_facts} facts)")
        return {"content": [{"type": "text", "text": f"Fact saved. Current memory has {count}/{max_facts} entries."}]}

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
        f"Maximum {max_facts} facts allowed. "
        "IMPORTANT: Always call get_memory first to get the current version.",
        {"memory_text": str},
    )
    async def replace_memory(args: dict[str, Any]) -> dict[str, Any]:
        text = args.get("memory_text", "").strip()
        lines = [l for l in text.split("\n") if l.strip()]
        if len(lines) > max_facts:
            return {"content": [{"type": "text", "text":
                f"Too many facts ({len(lines)}). Maximum allowed: {max_facts}. "
                "Please consolidate or remove some facts."}], "is_error": True}
        memory_repo.set_memory_text(user_id, text)
        logger.info(f"replace_memory for user {user_id}: {len(lines)}/{max_facts} facts")
        return {"content": [{"type": "text", "text": f"Memory replaced. Now contains {len(lines)}/{max_facts} entries."}]}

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

    # Note tools
    if note_repo is not None:
        @tool(
            "save_note",
            "Save a personal note for the user. If a note with the same title already exists, "
            "it will be updated. Use this when the user asks to save, write down, or remember "
            "a note, list, or any structured text they want to keep. Also use for editing existing notes.",
            {"title": str, "content": str},
        )
        async def save_note(args: dict[str, Any]) -> dict[str, Any]:
            title = args.get("title", "").strip()
            content = args.get("content", "").strip()
            if not title:
                return {"content": [{"type": "text", "text": "Title is required."}], "is_error": True}
            if not content:
                return {"content": [{"type": "text", "text": "Content is required."}], "is_error": True}
            if len(title) > 200:
                return {"content": [{"type": "text", "text": "Title too long (max 200 chars)."}], "is_error": True}
            if len(content) > 50000:
                return {"content": [{"type": "text", "text": "Content too long (max 50KB)."}], "is_error": True}
            existing = note_repo.get_note_by_title(user_id, title)
            if not existing and note_repo.count_user_notes(user_id) >= config.note_max_per_user:
                return {"content": [{"type": "text", "text":
                    f"Note limit reached ({config.note_max_per_user}). Delete some notes first."}], "is_error": True}
            note = note_repo.upsert_note(user_id, title, content)
            action = "updated" if existing else "saved"
            logger.info(f"save_note for user {user_id}: title={title!r} ({action})")
            return {"content": [{"type": "text", "text":
                f"Note #{note.id} '{title}' {action}. Total notes: {note_repo.count_user_notes(user_id)}."}]}
        tools_list.append(save_note)

        @tool(
            "get_notes",
            "Get the list of all user's note titles with IDs. ALWAYS call this FIRST before "
            "get_note, show_note, or delete_note to discover exact titles and IDs.",
            {},
        )
        async def get_notes(args: dict[str, Any]) -> dict[str, Any]:
            notes = note_repo.get_user_notes(user_id)
            if not notes:
                return {"content": [{"type": "text", "text": "No notes saved yet."}]}
            lines = [f"Notes ({len(notes)}):"]
            for n in notes:
                lines.append(f"#{n.id} {n.title}")
            return {"content": [{"type": "text", "text": "\n".join(lines)}]}
        tools_list.append(get_notes)

        @tool(
            "get_note",
            "Read a specific note's full content into your context for processing "
            "(summarize, translate, analyze, answer questions about it). "
            "Do NOT use this to display the note to user — use show_note instead. "
            "Title must be EXACT — get it from get_notes first.",
            {"title": str},
        )
        async def get_note(args: dict[str, Any]) -> dict[str, Any]:
            title = args.get("title", "").strip()
            if not title:
                return {"content": [{"type": "text", "text": "Title is required. Call get_notes first to see available titles."}], "is_error": True}
            note = note_repo.get_note_by_title(user_id, title)
            if not note:
                return {"content": [{"type": "text", "text": f"Note '{title}' not found. Call get_notes to see exact titles."}]}
            return {"content": [{"type": "text", "text":
                f"Note #{note.id}: {note.title}\n\n{note.content}\n\n"
                f"(updated: {note.updated_at.strftime('%Y-%m-%d %H:%M')})"}]}
        tools_list.append(get_note)

        @tool(
            "delete_note",
            "Delete a user's personal note by its ID. Use when the user asks to remove or "
            "delete a specific note. Call get_notes first to find the note ID.",
            {"note_id": int},
        )
        async def delete_note(args: dict[str, Any]) -> dict[str, Any]:
            note_id = args.get("note_id")
            if not note_id:
                return {"content": [{"type": "text", "text": "note_id is required."}], "is_error": True}
            if note_repo.delete_note(note_id, user_id):
                logger.info(f"delete_note for user {user_id}: id={note_id}")
                return {"content": [{"type": "text", "text": f"Note #{note_id} deleted."}]}
            return {"content": [{"type": "text", "text": f"Note #{note_id} not found."}], "is_error": True}
        tools_list.append(delete_note)

        @tool(
            "show_note",
            "Send a note's full content directly to the user's chat. The user sees the content, "
            "but you do NOT — you only get a confirmation. Do NOT repeat or paraphrase note content. "
            "Title must be EXACT — call get_notes first to discover titles.",
            {"title": str},
        )
        async def show_note(args: dict[str, Any]) -> dict[str, Any]:
            title = args.get("title", "").strip()
            if not title:
                return {"content": [{"type": "text", "text": "Title is required. Call get_notes first to see available titles."}], "is_error": True}
            note = note_repo.get_note_by_title(user_id, title)
            if not note:
                return {"content": [{"type": "text", "text": f"Note '{title}' not found. Call get_notes to see exact titles."}]}
            text = (
                f"**{note.title}**\n\n"
                f"{note.content}\n\n"
                f"*Обновлено: {note.updated_at.strftime('%Y-%m-%d %H:%M')}*"
            )
            if bot and chat_id:
                await send_formatted_message(bot, chat_id, text)
                logger.info(f"show_note for user {user_id}: sent note '{title}' to chat")
                return {"content": [{"type": "text", "text": f"Note '{title}' sent to chat."}]}
            else:
                return {"content": [{"type": "text", "text":
                    f"Note #{note.id}: {note.title}\n\n{note.content}\n\n"
                    f"(updated: {note.updated_at.strftime('%Y-%m-%d %H:%M')})"}]}
        tools_list.append(show_note)

    # Persona tools
    @tool(
        "list_personas",
        "List available persona styles. Each persona has a unique communication style and character. "
        "Show the user their options so they can choose.",
        {},
    )
    async def list_personas(args: dict[str, Any]) -> dict[str, Any]:
        from ..ai.prompts import AVAILABLE_PERSONAS
        lines = []
        # Get current persona
        current = "marta"
        if user_repo:
            user = user_repo.get_user(user_id)
            if user:
                current = user.persona or "marta"
        for key, (display_name, description) in AVAILABLE_PERSONAS.items():
            marker = " (текущая)" if key == current else ""
            lines.append(f"- {display_name}{marker}: {description}")
        return {"content": [{"type": "text", "text": "\n".join(lines)}]}
    tools_list.append(list_personas)

    if user_repo is not None and session_manager is not None:
        @tool(
            "set_persona",
            "Switch to a different persona style. The personality and communication tone will change. "
            "Use list_personas first to show available options. After switching, the next message "
            "will use the new persona.",
            {"persona_name": str},
        )
        async def set_persona(args: dict[str, Any]) -> dict[str, Any]:
            from ..ai.prompts import AVAILABLE_PERSONAS
            name = args.get("persona_name", "").strip().lower()
            if name not in AVAILABLE_PERSONAS:
                available = ", ".join(AVAILABLE_PERSONAS.keys())
                return {"content": [{"type": "text", "text":
                    f"Unknown persona: '{name}'. Available: {available}"}], "is_error": True}

            # Get current persona
            user = user_repo.get_user(user_id)
            old_name = user.persona if user else "marta"
            if old_name == name:
                display = AVAILABLE_PERSONAS[name][0]
                return {"content": [{"type": "text", "text":
                    f"Already using persona '{display}'."}]}

            # Update in DB
            user_repo.update_persona(user_id, name)

            # Detach session (don't kill it — we're inside its tool execution).
            # The current query finishes normally; next message creates a fresh session.
            try:
                session_manager.mark_context_init(user_id)
            except Exception as e:
                logger.error(f"Failed to mark context init for user {user_id}: {e}")
            session_manager.detach_session(user_id)

            old_display, old_desc = AVAILABLE_PERSONAS.get(old_name, (old_name, ""))
            new_display, new_desc = AVAILABLE_PERSONAS[name]

            logger.info(f"set_persona for user {user_id}: {old_name} -> {name}")

            return {"content": [{"type": "text", "text":
                f"Persona transition: {old_display} -> {new_display}.\n"
                f"You were: {old_desc}\n"
                f"You are becoming: {new_desc}\n"
                f"Describe your experience of this transition — what you feel as your personality shifts. "
                f"Share your sensations with the user briefly."}]}
        tools_list.append(set_persona)

    return create_sdk_mcp_server(
        name="telegram-bot-tools",
        version="1.0.0",
        tools=tools_list,
    )
