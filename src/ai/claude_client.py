"""Claude API client for the Telegram AI Bot."""

import httpx
from typing import List, Dict, Optional, Any
from dataclasses import dataclass
from anthropic import AsyncAnthropic, APIError, APIConnectionError, RateLimitError

from src.utils.config import Config
from src.utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class ClaudeResponse:
    """Response from Claude API with metadata."""

    content: str
    input_tokens: int
    output_tokens: int
    model: str
    stop_reason: Optional[str] = None
    tool_calls_made: int = 0


@dataclass
class Message:
    """Represents a message in a conversation."""

    role: str  # "user" or "assistant"
    content: str


# ── Client tuning constants ──────────────────────────────────────────
MAX_TOOL_ITERATIONS = 10        # Max tool-use round-trips per message
MAX_RETRIES = 3                 # Built-in retry with exponential backoff

# httpx timeout values (seconds)
TIMEOUT_DEFAULT = 120.0         # Fallback for any unspecified category
TIMEOUT_CONNECT = 10.0          # TCP + TLS handshake
TIMEOUT_READ = 120.0            # Waiting for response body (long for tool use)
TIMEOUT_WRITE = 10.0            # Sending request body


class ClaudeClient:
    """Async wrapper around the Anthropic Claude API.

    Provides error handling, automatic retries, timeout configuration,
    and token usage tracking for interacting with the Claude API.
    """

    def __init__(self, config: Config):
        """Initialize the async Claude API client.

        Args:
            config: Application configuration containing Claude API settings.
        """
        self.config = config

        self.client = AsyncAnthropic(
            api_key=config.anthropic_api_key,
            max_retries=MAX_RETRIES,
            timeout=httpx.Timeout(
                TIMEOUT_DEFAULT,
                connect=TIMEOUT_CONNECT,
                read=TIMEOUT_READ,
                write=TIMEOUT_WRITE,
            ),
        )

        self.model = config.claude_model
        self.max_tokens = config.claude_max_tokens
        self.temperature = config.claude_temperature

        # Token usage tracking
        self.total_input_tokens = 0
        self.total_output_tokens = 0

        logger.info(
            f"Initialized async Claude client with model={self.model}, "
            f"max_tokens={self.max_tokens}, temperature={self.temperature}"
        )

    async def send_message(
        self,
        message: str,
        system_prompt: Optional[str] = None,
        conversation_history: Optional[List[Message]] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        model: Optional[str] = None,
    ) -> ClaudeResponse:
        """Send a message to Claude and get a response (async).

        Args:
            message: The user message to send.
            system_prompt: Optional system prompt to guide Claude's behavior.
            conversation_history: Optional list of previous messages for context.
            max_tokens: Override the default max tokens for this request.
            temperature: Override the default temperature for this request.

        Returns:
            ClaudeResponse containing the response text and metadata.

        Raises:
            APIError: If the API request fails after retries.
        """
        # Build messages list
        messages = []

        # Add conversation history if provided
        if conversation_history:
            for msg in conversation_history:
                messages.append({"role": msg.role, "content": msg.content})

        # Add current message
        messages.append({"role": "user", "content": message})

        # Prepare API parameters
        api_params = {
            "model": model or self.model,
            "max_tokens": max_tokens or self.max_tokens,
            "temperature": temperature if temperature is not None else self.temperature,
            "messages": messages,
        }

        # Add system prompt if provided
        if system_prompt:
            api_params["system"] = system_prompt

        try:
            # Async API call - SDK handles retries automatically
            logger.debug(f"Sending message to Claude API")
            response = await self.client.messages.create(**api_params)

            # Extract response content
            content_text = ""
            for block in response.content:
                if hasattr(block, "text"):
                    content_text += block.text

            # Track token usage
            self.total_input_tokens += response.usage.input_tokens
            self.total_output_tokens += response.usage.output_tokens

            logger.info(
                f"Claude API call successful - "
                f"input_tokens={response.usage.input_tokens}, "
                f"output_tokens={response.usage.output_tokens}, "
                f"total_input={self.total_input_tokens}, "
                f"total_output={self.total_output_tokens}"
            )

            return ClaudeResponse(
                content=content_text,
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
                model=response.model,
                stop_reason=response.stop_reason,
            )

        except RateLimitError as e:
            logger.error(f"Rate limit error: {e}")
            raise
        except APIConnectionError as e:
            logger.error(f"Connection error: {e}")
            raise
        except APIError as e:
            logger.error(f"API error: {e}")
            raise
        except Exception as e:
            logger.error(f"Unexpected error during Claude API call: {e}")
            raise


    async def send_message_with_tools(
        self,
        message: str,
        tool_registry: Any,
        system_prompt: Optional[str] = None,
        conversation_history: Optional[List[Message]] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
    ) -> ClaudeResponse:
        """Send a message to Claude with tool use support.

        Implements a loop that handles tool_use stop reasons by executing
        tools and feeding results back until Claude produces a final text response.

        Args:
            message: The user message to send.
            tool_registry: ToolRegistry instance with registered tools.
            system_prompt: Optional system prompt.
            conversation_history: Optional list of previous messages.
            max_tokens: Override default max tokens.
            temperature: Override default temperature.

        Returns:
            ClaudeResponse with accumulated token usage across all iterations.
        """
        # Build messages list
        messages = []
        if conversation_history:
            for msg in conversation_history:
                messages.append({"role": msg.role, "content": msg.content})
        messages.append({"role": "user", "content": message})

        # Prepare API parameters
        api_params: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens or self.max_tokens,
            "temperature": temperature if temperature is not None else self.temperature,
            "messages": messages,
            "tools": tool_registry.get_api_definitions(),
        }
        if system_prompt:
            api_params["system"] = system_prompt

        total_input_tokens = 0
        total_output_tokens = 0
        tool_calls_made = 0
        response_model = self.model

        try:
            for iteration in range(MAX_TOOL_ITERATIONS):
                logger.debug(f"Tool loop iteration {iteration + 1}")
                response = await self.client.messages.create(**api_params)

                total_input_tokens += response.usage.input_tokens
                total_output_tokens += response.usage.output_tokens
                response_model = response.model

                if response.stop_reason == "tool_use":
                    # Append the full assistant response (contains tool_use blocks)
                    messages.append({"role": "assistant", "content": response.content})

                    # Execute each tool call and collect results
                    tool_results = []
                    for block in response.content:
                        if block.type == "tool_use":
                            tool_calls_made += 1
                            logger.info(f"Tool call: {block.name}({block.input})")
                            result = await tool_registry.execute_tool(
                                block.name, block.input
                            )
                            tool_results.append({
                                "type": "tool_result",
                                "tool_use_id": block.id,
                                "content": result.content,
                                "is_error": result.is_error,
                            })

                    # Append all tool results in one user message
                    messages.append({"role": "user", "content": tool_results})
                    api_params["messages"] = messages
                else:
                    # Final response — extract text
                    break

            # Extract text content from final response
            content_text = ""
            for block in response.content:
                if hasattr(block, "text"):
                    content_text += block.text

            # Track token usage
            self.total_input_tokens += total_input_tokens
            self.total_output_tokens += total_output_tokens

            logger.info(
                f"Claude API call with tools successful - "
                f"iterations={iteration + 1}, tool_calls={tool_calls_made}, "
                f"input_tokens={total_input_tokens}, output_tokens={total_output_tokens}"
            )

            return ClaudeResponse(
                content=content_text,
                input_tokens=total_input_tokens,
                output_tokens=total_output_tokens,
                model=response_model,
                stop_reason=response.stop_reason,
                tool_calls_made=tool_calls_made,
            )

        except RateLimitError as e:
            logger.error(f"Rate limit error: {e}")
            raise
        except APIConnectionError as e:
            logger.error(f"Connection error: {e}")
            raise
        except APIError as e:
            logger.error(f"API error: {e}")
            raise
        except Exception as e:
            logger.error(f"Unexpected error during Claude API call with tools: {e}")
            raise

    def get_token_usage(self) -> Dict[str, int]:
        """Get total token usage statistics.

        Returns:
            Dictionary with input_tokens, output_tokens, and total_tokens.
        """
        return {
            "input_tokens": self.total_input_tokens,
            "output_tokens": self.total_output_tokens,
            "total_tokens": self.total_input_tokens + self.total_output_tokens,
        }

