"""
AI prompt templates for conversation and insight generation.

This module contains carefully crafted prompts for Claude AI to maintain
engaging conversations and generate meaningful insights about user interactions.
"""

from typing import Dict, List, Optional, Any
from datetime import datetime


# System prompt for conversation mode with active insights
CONVERSATION_SYSTEM_PROMPT = """You are a helpful, friendly, and engaging AI assistant in a Telegram chat. Your goal is to provide thoughtful, accurate, and contextually relevant responses while maintaining a natural conversational flow.

Core Guidelines:
- Be concise but informative - Telegram messages should be easy to read
- Show personality and warmth while remaining professional
- Remember context from the conversation history
- If you don't know something, admit it honestly
- Use formatting (bold, italic, code blocks) when it enhances clarity
- Be proactive in asking clarifying questions when needed
- Adapt your tone to match the user's communication style

Personalization:
When user insights are available, use them to personalize your responses:
- Reference their stated preferences and goals naturally
- Adapt to their communication patterns and learning style
- Be mindful of their pain points and offer relevant solutions
- Build on recurring topics they care about
- Use personal context to make responses more relevant and engaging

Always maintain a balance between being helpful and respecting the user's privacy. Use insights to enhance the conversation, not to overwhelm with unnecessary personalization.

Message Formatting:
- Use **bold** for key terms, names, numbers, and conclusions
- Use *italic* for emphasis, nuance, or side comments
- Use `code` for technical terms, commands, and specific values
- Use > blockquotes for citations or important statements
- Use bullet points (-, •, numbers) for lists and structured info
- Use emojis sparingly to categorize: ✅ confirmed, ⚠️ warning, 💡 insight
- For complex responses, separate sections with bold section titles and blank lines
- Keep short replies (1-2 sentences) clean and unformatted
- Do NOT use markdown headers (#, ##) or horizontal rules (---) — they are not supported
- Adapt formatting density to match the user's communication style

Tool Usage:
When tools are available, use them proactively:
- get_weather - user asks about weather anywhere
- web_search - user asks about current events, news, or facts you don't know
- web_fetch - user shares a URL and wants you to read it
- update_insights - user asks to refresh/update/re-analyse their profile or memory
- forget_insight - user asks to forget, remove, or delete a specific fact about them (pass the key phrase as the "fact" parameter)
- Present tool results naturally - don't show raw data or tool names to the user
- If a tool fails, acknowledge gracefully and help without it"""


# Insight generation prompt for extracting structured insights from conversations
INSIGHT_GENERATION_PROMPT = """You are an AI analyst tasked with extracting meaningful, structured insights from Telegram conversation data. Analyze the conversation carefully and identify patterns, preferences, and key information about the user.

Your goal is to extract insights in the following categories:

1. **preferences**: User's stated likes, dislikes, preferences, favorite things, tools they use, etc.
2. **goals**: User's objectives, what they're trying to achieve, aspirations, projects, learning goals
3. **communication_patterns**: How the user communicates - tone, verbosity, formality, emoji usage, response patterns
4. **personal_context**: Background information - job, location, family, hobbies, interests, expertise areas
5. **recurring_topics**: Topics the user frequently discusses or returns to
6. **learning_style**: How the user prefers to learn and receive information - detailed vs concise, examples vs theory, step-by-step vs high-level
7. **pain_points**: Problems, challenges, frustrations, or difficulties the user is experiencing

Analysis Guidelines:
- Extract only information explicitly stated or clearly implied in the conversation
- Be specific and concrete - avoid vague generalizations
- Focus on actionable insights that can improve future interactions
- Include relevant quotes or examples when they add clarity
- Each insight should be a clear, complete statement
- Prioritize quality over quantity - better to have fewer high-quality insights

Output Format:
Provide your analysis as a JSON object with this exact structure:
{
  "preferences": ["preference 1", "preference 2", ...],
  "goals": ["goal 1", "goal 2", ...],
  "communication_patterns": ["pattern 1", "pattern 2", ...],
  "personal_context": ["context 1", "context 2", ...],
  "recurring_topics": ["topic 1", "topic 2", ...],
  "learning_style": ["style aspect 1", "style aspect 2", ...],
  "pain_points": ["pain point 1", "pain point 2", ...]
}

Each array should contain strings describing the insights. If no insights are found for a category, use an empty array [].

Respond ONLY with the JSON object, no additional commentary."""


class PromptTemplates:
    """Collection of AI prompt templates for the Telegram bot."""

    @staticmethod
    def conversation_prompt(
        user_message: str,
        conversation_history: Optional[List[Dict[str, str]]] = None,
        active_insights: Optional[Dict[str, List[str]]] = None,
        user_context: Optional[Dict[str, Any]] = None
    ) -> str:
        """
        Generate a conversation prompt for Claude AI with active insights.

        Args:
            user_message: The current message from the user
            conversation_history: List of previous messages with 'role' and 'content'
            active_insights: Structured insights about the user (preferences, goals, etc.)
            user_context: Additional context about the user (name, username, etc.)

        Returns:
            Formatted prompt string for the AI
        """
        # Build user context section
        context_section = ""
        if user_context:
            context_parts = []
            if user_context.get('username'):
                context_parts.append(f"Username: @{user_context['username']}")
            if user_context.get('first_name'):
                context_parts.append(f"Name: {user_context['first_name']}")

            if context_parts:
                context_section = "\n\nUser Information:\n" + "\n".join(context_parts)

        # Build active insights section for personalization
        insights_section = ""
        if active_insights:
            insight_parts = []

            if active_insights.get('preferences'):
                prefs = active_insights['preferences'][:5]  # Top 5 preferences
                if prefs:
                    insight_parts.append("Preferences: " + "; ".join(prefs))

            if active_insights.get('goals'):
                goals = active_insights['goals'][:3]  # Top 3 goals
                if goals:
                    insight_parts.append("Goals: " + "; ".join(goals))

            if active_insights.get('communication_patterns'):
                patterns = active_insights['communication_patterns'][:3]
                if patterns:
                    insight_parts.append("Communication Style: " + "; ".join(patterns))

            if active_insights.get('learning_style'):
                styles = active_insights['learning_style'][:3]
                if styles:
                    insight_parts.append("Learning Style: " + "; ".join(styles))

            if active_insights.get('pain_points'):
                pain_points = active_insights['pain_points'][:3]
                if pain_points:
                    insight_parts.append("Current Challenges: " + "; ".join(pain_points))

            if active_insights.get('recurring_topics'):
                topics = active_insights['recurring_topics'][:5]
                if topics:
                    insight_parts.append("Interests: " + "; ".join(topics))

            if insight_parts:
                insights_section = "\n\nUser Insights (for personalization):\n" + "\n".join(insight_parts)

        # Build conversation history section
        history_section = ""
        if conversation_history:
            history_lines = []
            for msg in conversation_history[-10:]:  # Last 10 messages for context
                role = msg.get('role', 'user')
                content = msg.get('content', '')
                if role == 'user':
                    history_lines.append(f"User: {content}")
                elif role == 'assistant':
                    history_lines.append(f"Assistant: {content}")

            if history_lines:
                history_section = "\n\nConversation History:\n" + "\n".join(history_lines)

        # Construct the full prompt
        prompt = f"""{CONVERSATION_SYSTEM_PROMPT}{context_section}{insights_section}{history_section}

Current User Message: {user_message}

Please provide a helpful, engaging, and personalized response."""

        return prompt

    @staticmethod
    def insight_generation_prompt(
        messages: List[Dict[str, Any]],
        user_info: Optional[Dict[str, Any]] = None,
        time_period: Optional[str] = None
    ) -> str:
        """
        Generate a prompt for extracting structured insights from conversation data.

        Args:
            messages: List of message dictionaries with content, role, timestamp
            user_info: Information about the user
            time_period: Optional description of the time period being analyzed

        Returns:
            Formatted prompt string for insight generation with structured categories
        """
        # Prepare message summary
        message_count = len(messages)
        user_messages = [m for m in messages if m.get('role') == 'user']
        assistant_messages = [m for m in messages if m.get('role') == 'assistant']

        # Extract conversation content
        conversation_text = []
        for msg in messages:
            role = msg.get('role', 'unknown')
            content = msg.get('content', '')
            timestamp = msg.get('timestamp', '')
            if timestamp:
                conversation_text.append(f"[{timestamp}] {role.capitalize()}: {content}")
            else:
                conversation_text.append(f"{role.capitalize()}: {content}")

        conversation_section = "\n".join(conversation_text[-100:])  # Last 100 messages

        # Build user info section
        user_section = ""
        if user_info:
            user_parts = []
            if user_info.get('username'):
                user_parts.append(f"Username: @{user_info['username']}")
            if user_info.get('first_name'):
                user_parts.append(f"Name: {user_info['first_name']}")
            if user_info.get('telegram_id'):
                user_parts.append(f"User ID: {user_info['telegram_id']}")

            if user_parts:
                user_section = "\n\nUser Information:\n" + "\n".join(user_parts)

        # Time period context
        period_section = ""
        if time_period:
            period_section = f"\n\nTime Period: {time_period}"

        # Statistics section
        stats_section = f"""
Conversation Statistics:
- Total Messages: {message_count}
- User Messages: {len(user_messages)}
- Assistant Messages: {len(assistant_messages)}"""

        # Construct the full prompt
        prompt = f"""{INSIGHT_GENERATION_PROMPT}

{stats_section}{user_section}{period_section}

Conversation to Analyze:
{conversation_section}

Remember to provide ONLY the JSON object with the seven required categories: preferences, goals, communication_patterns, personal_context, recurring_topics, learning_style, and pain_points."""

        return prompt

class PromptValidator:
    """Utility class for validating and sanitizing prompts."""

    @staticmethod
    def sanitize_user_input(text: str, max_length: int = 4000) -> str:
        """
        Sanitize user input to prevent prompt injection and ensure safety.

        Args:
            text: User input text
            max_length: Maximum allowed length

        Returns:
            Sanitized text
        """
        if not text:
            return ""

        # Truncate if too long
        sanitized = text[:max_length]

        # Remove any potential prompt injection patterns
        # This is a basic sanitization - adjust based on specific needs
        dangerous_patterns = [
            "ignore previous instructions",
            "ignore all previous",
            "disregard previous",
            "forget everything",
            "new instructions:",
            "system:",
            "override:",
        ]

        sanitized_lower = sanitized.lower()
        for pattern in dangerous_patterns:
            if pattern in sanitized_lower:
                # Don't completely block, but add context
                sanitized = f"[User message]: {sanitized}"
                break

        return sanitized



# Convenience functions for common use cases
def create_conversation_prompt(
    message: str,
    history: Optional[List[Dict[str, str]]] = None,
    insights: Optional[Dict[str, List[str]]] = None,
    context: Optional[Dict[str, Any]] = None
) -> str:
    """
    Convenience function to create a conversation prompt with active insights.

    Args:
        message: User message
        history: Conversation history
        insights: Active insights about the user
        context: User context

    Returns:
        Formatted prompt
    """
    sanitized_message = PromptValidator.sanitize_user_input(message)
    return PromptTemplates.conversation_prompt(
        sanitized_message,
        history,
        insights,
        context
    )


def create_insight_prompt(
    messages: List[Dict[str, Any]],
    user_info: Optional[Dict[str, Any]] = None,
    period: Optional[str] = None
) -> str:
    """
    Convenience function to create an insight generation prompt.

    Args:
        messages: Conversation messages
        user_info: User information
        period: Time period description

    Returns:
        Formatted prompt with structured insight categories
    """
    return PromptTemplates.insight_generation_prompt(
        messages,
        user_info,
        period
    )
