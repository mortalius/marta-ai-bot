"""Web page content extraction tool using trafilatura."""

from typing import Any, Dict

import httpx

from .base import BaseTool, ToolResult
from ..utils.logger import get_logger

logger = get_logger(__name__)

DEFAULT_MAX_CONTENT_LENGTH = 5000


class WebFetchTool(BaseTool):
    """Fetch and extract readable content from a web page."""

    def __init__(self, max_length: int = DEFAULT_MAX_CONTENT_LENGTH):
        self._max_length = max_length

    @property
    def name(self) -> str:
        return "web_fetch"

    @property
    def description(self) -> str:
        return (
            "Fetch and extract the main text content from a web page URL. "
            "Use this when the user shares a link and wants you to read or summarize it."
        )

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The URL of the web page to fetch",
                }
            },
            "required": ["url"],
        }

    async def execute(self, **kwargs) -> ToolResult:
        url = kwargs.get("url", "")
        if not url:
            return ToolResult(content="URL is required", is_error=True)

        try:
            import trafilatura
        except ImportError:
            return ToolResult(
                content="Web fetch is unavailable: trafilatura package is not installed",
                is_error=True,
            )

        try:
            async with httpx.AsyncClient(
                timeout=15.0, follow_redirects=True
            ) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                html = resp.text

            content = trafilatura.extract(
                html, include_tables=True, favor_recall=True
            )

            if not content:
                return ToolResult(
                    content=f"Could not extract readable content from: {url}",
                    is_error=True,
                )

            # Truncate to prevent context bloat
            if len(content) > self._max_length:
                content = content[:self._max_length] + "\n\n[Content truncated]"

            return ToolResult(content=f"Content from {url}:\n\n{content}")

        except httpx.HTTPStatusError as e:
            return ToolResult(
                content=f"HTTP error fetching {url}: {e.response.status_code}",
                is_error=True,
            )
        except Exception as e:
            logger.error(f"Web fetch failed for {url}: {e}", exc_info=True)
            return ToolResult(content=f"Failed to fetch {url}: {e}", is_error=True)
