"""MCP tools for the Telegram AI Bot — registered via Claude Agent SDK."""

from typing import Any, Optional
from claude_agent_sdk import tool, create_sdk_mcp_server

from ..utils.logger import get_logger

logger = get_logger(__name__)


def create_bot_mcp_server(
    user_id: int,
    memory_repo: Any,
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
        logger.info(f"remember_fact for user {user_id}: '{fact}'")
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

    return create_sdk_mcp_server(
        name="telegram-bot-tools",
        version="1.0.0",
        tools=tools_list,
    )
