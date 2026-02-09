"""Web search tool using Tavily API."""

from typing import Any, Dict

from .base import BaseTool, ToolResult
from ..utils.logger import get_logger

logger = get_logger(__name__)


class WebSearchTool(BaseTool):
    """Search the web for current information using Tavily."""

    def __init__(self, api_key: str):
        self._api_key = api_key

    @property
    def name(self) -> str:
        return "web_search"

    @property
    def description(self) -> str:
        return (
            "Search the web for current information, news, or facts. "
            "Use this when the user asks about recent events or information "
            "beyond your knowledge cutoff."
        )

    @property
    def input_schema(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "The search query",
                },
                "max_results": {
                    "type": "integer",
                    "description": "Maximum number of results to return (default: 5)",
                    "default": 5,
                },
            },
            "required": ["query"],
        }

    async def execute(self, **kwargs) -> ToolResult:
        query = kwargs.get("query", "")
        max_results = kwargs.get("max_results", 5)

        if not query:
            return ToolResult(content="Search query is required", is_error=True)

        try:
            from tavily import AsyncTavilyClient
        except ImportError:
            return ToolResult(
                content="Web search is unavailable: tavily-python package is not installed",
                is_error=True,
            )

        try:
            client = AsyncTavilyClient(api_key=self._api_key)
            response = await client.search(
                query=query,
                max_results=max_results,
                include_answer=True,
            )

            parts = []

            # Include the AI-generated answer summary if available
            answer = response.get("answer")
            if answer:
                parts.append(f"Summary: {answer}\n")

            # Format individual results
            results = response.get("results", [])
            if results:
                parts.append("Search Results:")
                for i, r in enumerate(results, 1):
                    title = r.get("title", "No title")
                    url = r.get("url", "")
                    snippet = r.get("content", "")[:300]
                    parts.append(f"{i}. {title}\n   URL: {url}\n   {snippet}")

            if not parts:
                return ToolResult(content=f"No results found for: {query}")

            return ToolResult(content="\n\n".join(parts))

        except Exception as e:
            logger.error(f"Web search failed: {e}", exc_info=True)
            return ToolResult(content=f"Search failed: {e}", is_error=True)
