"""
Insight generator for extracting structured insights from conversation data.

This module uses Claude AI to analyze user conversations and extract meaningful
insights about user preferences, goals, communication patterns, and more.
"""

import json
import time
from typing import Dict, List, Optional, Any


from .claude_client import ClaudeClient, Message
from .prompts import create_insight_prompt, PromptTemplates
from ..utils.logger import get_logger

logger = get_logger(__name__)


class InsightGenerator:
    """
    Generates structured insights from conversation data using Claude AI.

    This class analyzes conversations and extracts insights in multiple categories:
    - preferences: User likes/dislikes, favorite tools, etc.
    - goals: User objectives and aspirations
    - communication_patterns: How the user communicates
    - personal_context: Background information (job, location, interests)
    - recurring_topics: Frequently discussed topics
    - learning_style: How the user prefers to learn
    - pain_points: Problems and challenges the user faces
    """

    # Valid insight categories
    INSIGHT_CATEGORIES = [
        "preferences",
        "goals",
        "communication_patterns",
        "personal_context",
        "recurring_topics",
        "learning_style",
        "pain_points",
    ]

    def __init__(self, claude_client: ClaudeClient):
        """
        Initialize the insight generator.

        Args:
            claude_client: Claude API client instance
        """
        self.claude_client = claude_client
        logger.info("InsightGenerator initialized")

    async def generate_insights(
        self,
        messages: List[Dict[str, Any]],
        user_info: Optional[Dict[str, Any]] = None,
        time_period: Optional[str] = None,
    ) -> Dict[str, List[str]]:
        """
        Generate structured insights from conversation messages (async).

        Args:
            messages: List of message dictionaries with 'content', 'role', 'timestamp'
            user_info: Optional user information (username, first_name, etc.)
            time_period: Optional description of the time period being analyzed

        Returns:
            Dictionary mapping insight categories to lists of insight strings

        Raises:
            ValueError: If messages list is empty
            Exception: If insight generation fails
        """
        if not messages:
            raise ValueError("Cannot generate insights from empty message list")

        start_time = time.time()
        logger.info(
            f"Generating insights from {len(messages)} messages "
            f"(user_info: {bool(user_info)}, time_period: {time_period})"
        )

        try:
            # Create the insight generation prompt
            prompt = create_insight_prompt(messages, user_info, time_period)

            # Call Claude API (async)
            logger.debug("Calling Claude API for insight generation")
            response = await self.claude_client.send_message(
                message=prompt,
                system_prompt="You are an expert AI analyst extracting structured insights from conversation data. Always respond with valid JSON.",
                max_tokens=4000,
                temperature=0.3,  # Lower temperature for more consistent structured output
            )

            # Parse the JSON response
            insights = self._parse_insight_response(response.content)

            # Validate and clean insights
            insights = self._validate_insights(insights)

            elapsed_time = time.time() - start_time
            total_insights = sum(len(v) for v in insights.values())
            logger.info(
                f"Generated {total_insights} insights across {len(insights)} categories "
                f"in {elapsed_time:.2f}s (tokens: {response.output_tokens})"
            )

            return insights

        except Exception as e:
            elapsed_time = time.time() - start_time
            logger.error(
                f"Failed to generate insights after {elapsed_time:.2f}s: {e}",
                exc_info=True,
            )
            raise

    def _parse_insight_response(self, response_text: str) -> Dict[str, List[str]]:
        """
        Parse Claude's JSON response into structured insights.

        Args:
            response_text: Raw response text from Claude

        Returns:
            Dictionary of insights by category

        Raises:
            ValueError: If response is not valid JSON or has incorrect structure
        """
        try:
            # Clean the response text (remove markdown code blocks if present)
            cleaned_text = response_text.strip()
            if cleaned_text.startswith("```json"):
                cleaned_text = cleaned_text[7:]
            if cleaned_text.startswith("```"):
                cleaned_text = cleaned_text[3:]
            if cleaned_text.endswith("```"):
                cleaned_text = cleaned_text[:-3]
            cleaned_text = cleaned_text.strip()

            # Parse JSON
            insights = json.loads(cleaned_text)

            # Validate structure
            if not isinstance(insights, dict):
                raise ValueError("Response is not a JSON object")

            logger.debug(f"Successfully parsed insights JSON with {len(insights)} categories")
            return insights

        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse insights JSON: {e}\nResponse: {response_text[:500]}")
            raise ValueError(f"Invalid JSON response from Claude: {e}")

    def _validate_insights(self, insights: Dict[str, List[str]]) -> Dict[str, List[str]]:
        """
        Validate and clean the insights dictionary.

        Args:
            insights: Raw insights dictionary from parsing

        Returns:
            Validated and cleaned insights dictionary
        """
        validated = {}

        for category in self.INSIGHT_CATEGORIES:
            if category in insights:
                category_insights = insights[category]

                # Ensure it's a list
                if not isinstance(category_insights, list):
                    logger.warning(
                        f"Category '{category}' is not a list, converting: {type(category_insights)}"
                    )
                    category_insights = [str(category_insights)]

                # Filter and clean insights
                cleaned_insights = []
                for insight in category_insights:
                    # Convert to string if not already
                    insight_str = str(insight).strip()

                    # Skip empty or very short insights
                    if len(insight_str) < 5:
                        continue

                    # Truncate very long insights
                    if len(insight_str) > 500:
                        insight_str = insight_str[:497] + "..."
                        logger.debug(f"Truncated long insight in category '{category}'")

                    cleaned_insights.append(insight_str)

                validated[category] = cleaned_insights
            else:
                # Category not present in response
                logger.debug(f"Category '{category}' not found in insights, using empty list")
                validated[category] = []

        # Log summary
        for category, items in validated.items():
            logger.debug(f"  {category}: {len(items)} insights")

        return validated

    def get_insight_summary(self, insights: Dict[str, List[str]]) -> str:
        """
        Generate a human-readable summary of insights.

        Args:
            insights: Insights dictionary

        Returns:
            Formatted summary string
        """
        lines = ["Insight Summary:"]
        lines.append("-" * 40)

        total_insights = 0
        for category in self.INSIGHT_CATEGORIES:
            category_insights = insights.get(category, [])
            count = len(category_insights)
            total_insights += count

            # Format category name (replace underscores with spaces, title case)
            category_display = category.replace("_", " ").title()
            lines.append(f"{category_display}: {count}")

            # Show first 2 insights as examples
            for i, insight in enumerate(category_insights[:2]):
                lines.append(f"  - {insight}")
            if count > 2:
                lines.append(f"  ... and {count - 2} more")

        lines.append("-" * 40)
        lines.append(f"Total Insights: {total_insights}")

        return "\n".join(lines)
