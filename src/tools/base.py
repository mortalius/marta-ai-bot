"""Base tool abstraction for Claude tool use."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from ..utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class ToolResult:
    """Result from a tool execution."""

    content: str
    is_error: bool = False


class BaseTool(ABC):
    """Abstract base class for all tools."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Tool name as used in the API."""
        ...

    @property
    @abstractmethod
    def description(self) -> str:
        """Human-readable tool description."""
        ...

    @property
    @abstractmethod
    def input_schema(self) -> Dict[str, Any]:
        """JSON Schema for the tool's input parameters."""
        ...

    @abstractmethod
    async def execute(self, **kwargs) -> ToolResult:
        """Execute the tool with given parameters."""
        ...

    def to_api_dict(self) -> Dict[str, Any]:
        """Convert to Anthropic API tool definition format."""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
        }


class ToolRegistry:
    """Registry for managing available tools."""

    def __init__(self):
        self._tools: Dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        """Register a tool."""
        self._tools[tool.name] = tool
        logger.info(f"Registered tool: {tool.name}")

    def get_api_definitions(self) -> List[Dict[str, Any]]:
        """Get API-compatible tool definitions for all registered tools."""
        return [tool.to_api_dict() for tool in self._tools.values()]

    async def execute_tool(self, name: str, input_data: Dict[str, Any]) -> ToolResult:
        """Execute a tool by name with given input data."""
        tool = self._tools.get(name)
        if not tool:
            return ToolResult(content=f"Unknown tool: {name}", is_error=True)

        try:
            logger.info(f"Executing tool: {name}")
            result = await tool.execute(**input_data)
            logger.info(f"Tool {name} completed (is_error={result.is_error})")
            return result
        except Exception as e:
            logger.error(f"Tool {name} failed: {e}", exc_info=True)
            return ToolResult(content=f"Tool execution failed: {e}", is_error=True)

    def get_tool(self, name: str) -> Optional[BaseTool]:
        """Get a tool by name, or None if not found."""
        return self._tools.get(name)

    def __len__(self) -> int:
        return len(self._tools)

    def get_tool_names(self) -> List[str]:
        """Get names of all registered tools."""
        return list(self._tools.keys())
