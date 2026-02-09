"""
Command handlers for the Telegram bot.

This module contains handlers for bot commands like /start, /insights, /stats,
/help, and /set_frequency.
"""

from telegram import Update
from telegram.ext import ContextTypes

from ..services.conversation_service import ConversationService
from ..database.repository import UserRepository
from ..utils.config import Config
from ..utils.logger import get_logger

logger = get_logger(__name__)


class CommandHandler:
    """Handler for bot commands."""

    def __init__(
        self,
        conversation_service: ConversationService,
        user_repository: UserRepository,
        config: Config,
    ):
        """
        Initialize the command handler.

        Args:
            conversation_service: ConversationService instance
            user_repository: UserRepository instance
            config: Configuration instance
        """
        self.conversation_service = conversation_service
        self.user_repository = user_repository
        self.config = config
        logger.info("CommandHandler initialized")

    def _is_user_authorized(self, user_id: int) -> bool:
        """Check if user is authorized to use the bot."""
        if self.config.allowed_user_ids is None:
            return True  # No whitelist = everyone allowed
        return user_id in self.config.allowed_user_ids

    async def start_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """
        Handle /start command - welcome message and bot introduction.

        Args:
            update: Telegram update object
            context: Telegram context object
        """
        user = update.effective_user
        if not user:
            return

        user_id = user.id
        username = user.username

        # Security check
        if not self._is_user_authorized(user_id):
            await update.message.reply_text("⛔ Access Denied. This bot is private.")
            logger.warning(f"⛔ Unauthorized /start attempt from user {user_id} (@{username})")
            return

        logger.info(f"User {user_id} started the bot")

        # Ensure user exists in database
        self.user_repository.get_or_create_user(user_id, username)

        welcome_message = f"""
👋 Hello {user.first_name}! Welcome to your AI conversation bot.

I'm powered by Claude AI and designed to have natural, context-aware conversations with you. I remember our previous discussions and learn about your preferences over time.

**Key Features:**
• Natural conversations with context awareness
• Automatic insight generation about your preferences
• Conversation statistics and history tracking

**Available Commands:**
/help - Show all available commands
/insights - View current insights about you
/stats - View conversation statistics
/set_frequency <number> - Set insight generation frequency

Let's start chatting! Just send me a message.
"""
        await update.message.reply_text(welcome_message)

    async def help_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """
        Handle /help command - show available commands and usage info.

        Args:
            update: Telegram update object
            context: Telegram context object
        """
        user = update.effective_user
        if not user:
            return

        user_id = user.id

        # Security check
        if not self._is_user_authorized(user_id):
            await update.message.reply_text("⛔ Access Denied. This bot is private.")
            logger.warning(f"⛔ Unauthorized /help attempt from user {user_id}")
            return

        logger.info(f"User {user_id} requested help")

        help_message = """
📚 **Available Commands**

**Basic Commands:**
/start - Start the bot and see welcome message
/help - Show this help message

**Insights & Statistics:**
/insights - View current insights about your preferences and patterns
/stats - View detailed conversation statistics

**Configuration:**
/set_frequency <number> - Set how often insights are generated
  Example: /set_frequency 15 (generates insights every 15 messages)
  Default: 10 messages

**How It Works:**
I use advanced AI to have natural conversations with you. As we chat, I automatically learn about your preferences, interests, and communication style. These insights help me provide more personalized and relevant responses.

**Privacy:**
All conversations are stored locally and used only to improve our interactions. Your data is never shared with third parties.

**Tips:**
• Be natural - just chat with me like you would with a friend
• Ask questions, share thoughts, or discuss topics you're interested in
• Use /insights regularly to see what I've learned about you
• Adjust /set_frequency based on how often you want insights updated

Need more help? Just ask me anything!
"""
        await update.message.reply_text(help_message)

    async def insights_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """
        Handle /insights command - display current user insights.

        Args:
            update: Telegram update object
            context: Telegram context object
        """
        user = update.effective_user
        if not user:
            return

        user_id = user.id

        # Security check
        if not self._is_user_authorized(user_id):
            await update.message.reply_text("⛔ Access Denied. This bot is private.")
            logger.warning(f"⛔ Unauthorized /insights attempt from user {user_id}")
            return

        logger.info(f"User {user_id} requested insights")

        try:
            # Get user insights
            result = self.conversation_service.get_user_insights(user_id)

            if not result.get("success", False):
                error_msg = "Sorry, I couldn't retrieve your insights at this time."
                await update.message.reply_text(error_msg)
                return

            insights = result.get("insights", {})
            summary = result.get("summary", {})

            if not insights:
                no_insights_msg = """
🤔 **No Insights Yet**

I haven't generated any insights about you yet. This happens when:
• We haven't had enough conversations
• Not enough messages since the last insight generation

Keep chatting with me, and I'll start learning about your preferences and patterns!
"""
                await update.message.reply_text(no_insights_msg)
                return

            # Build insights message
            insights_message = "💡 **Your Current Insights**\n\n"

            # Add summary statistics
            total_insights = summary.get("total_active_insights", 0)
            last_generated = summary.get("last_generated", "Never")
            insights_message += f"📊 Total Active Insights: {total_insights}\n"
            insights_message += f"🕒 Last Updated: {last_generated}\n\n"

            # Add insights by category
            for category, category_insights in insights.items():
                if not category_insights:
                    continue

                # Format category name
                category_display = category.replace("_", " ").title()
                insights_message += f"**{category_display}:**\n"

                for insight in category_insights:
                    key = insight.get("key", "").replace("_", " ").title()
                    value = insight.get("value", "")
                    confidence = insight.get("confidence", 0.0)

                    # Add confidence indicator
                    if confidence >= 0.8:
                        confidence_indicator = "🔵"  # High confidence
                    elif confidence >= 0.6:
                        confidence_indicator = "🟢"  # Medium confidence
                    else:
                        confidence_indicator = "🟡"  # Lower confidence

                    insights_message += f"{confidence_indicator} {key}: {value}\n"

                insights_message += "\n"

            insights_message += (
                "\n💬 These insights help me understand you better and provide "
                "more personalized responses!"
            )

            await update.message.reply_text(insights_message)

        except Exception as e:
            logger.error(f"Error retrieving insights for user {user_id}: {e}", exc_info=True)
            error_msg = "Sorry, I encountered an error retrieving your insights."
            await update.message.reply_text(error_msg)

    async def stats_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """
        Handle /stats command - display conversation statistics.

        Args:
            update: Telegram update object
            context: Telegram context object
        """
        user = update.effective_user
        if not user:
            return

        user_id = user.id

        # Security check
        if not self._is_user_authorized(user_id):
            await update.message.reply_text("⛔ Access Denied. This bot is private.")
            logger.warning(f"⛔ Unauthorized /stats attempt from user {user_id}")
            return

        logger.info(f"User {user_id} requested statistics")

        try:
            # Get conversation summary
            summary = self.conversation_service.get_conversation_summary(user_id)

            if not summary.get("exists", False):
                no_data_msg = (
                    "No conversation data found. Start chatting to see statistics!"
                )
                await update.message.reply_text(no_data_msg)
                return

            # Build statistics message
            stats_message = "📊 **Your Conversation Statistics**\n\n"

            # Basic stats
            total_messages = summary.get("total_messages", 0)
            stats_message += f"💬 Total Messages: {total_messages}\n"

            # Insight stats
            messages_since_insight = summary.get("messages_since_last_insight", 0)
            insight_frequency = summary.get("insight_generation_frequency", 10)
            stats_message += f"📈 Messages Since Last Insight: {messages_since_insight}/{insight_frequency}\n"

            # Last activity
            last_message = summary.get("last_message_timestamp")
            if last_message:
                stats_message += f"🕒 Last Message: {last_message}\n"

            # Insight summary
            insight_summary = summary.get("insight_summary", {})
            total_insights = insight_summary.get("total_active_insights", 0)
            stats_message += f"\n💡 **Insights**\n"
            stats_message += f"Active Insights: {total_insights}\n"

            if insight_summary.get("last_generated"):
                stats_message += f"Last Generated: {insight_summary['last_generated']}\n"

            # Categories breakdown
            categories = insight_summary.get("categories", {})
            if categories:
                stats_message += f"\n📂 **Insights by Category:**\n"
                for category, count in categories.items():
                    category_display = category.replace("_", " ").title()
                    stats_message += f"• {category_display}: {count}\n"

            # Recent activity
            recent_count = summary.get("recent_message_count", 0)
            if recent_count > 0:
                stats_message += f"\n📝 Recent Messages: {recent_count}\n"

            stats_message += (
                f"\n⚙️ **Settings**\n"
                f"Insight Frequency: Every {insight_frequency} messages\n"
            )

            stats_message += (
                "\n💡 Tip: Use /set_frequency to adjust how often insights are generated!"
            )

            await update.message.reply_text(stats_message)

        except Exception as e:
            logger.error(f"Error retrieving stats for user {user_id}: {e}", exc_info=True)
            error_msg = "Sorry, I encountered an error retrieving your statistics."
            await update.message.reply_text(error_msg)

    async def set_frequency_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """
        Handle /set_frequency command - adjust insight generation frequency.

        Args:
            update: Telegram update object
            context: Telegram context object
        """
        user = update.effective_user
        if not user:
            return

        user_id = user.id

        # Security check
        if not self._is_user_authorized(user_id):
            await update.message.reply_text("⛔ Access Denied. This bot is private.")
            logger.warning(f"⛔ Unauthorized /set_frequency attempt from user {user_id}")
            return

        logger.info(f"User {user_id} requested to set frequency")

        # Check if frequency argument is provided
        if not context.args or len(context.args) == 0:
            usage_msg = """
⚙️ **Set Insight Generation Frequency**

**Usage:** /set_frequency <number>

**Example:** /set_frequency 15

This sets how many messages should be exchanged before I generate new insights about you.

**Recommended Values:**
• 5-10: Frequent updates (more insights, potentially less stable)
• 10-15: Balanced (default: 10)
• 15-25: Less frequent (more stable insights)

Current frequency: You can check this with /stats
"""
            await update.message.reply_text(usage_msg)
            return

        try:
            # Parse frequency value
            frequency = int(context.args[0])

            # Validate frequency
            if frequency < 5:
                error_msg = (
                    "⚠️ Frequency must be at least 5 messages. "
                    "Lower values may generate unstable insights."
                )
                await update.message.reply_text(error_msg)
                return

            if frequency > 50:
                error_msg = (
                    "⚠️ Frequency cannot exceed 50 messages. "
                    "Higher values may delay important insights."
                )
                await update.message.reply_text(error_msg)
                return

            # Update user frequency
            updated_user = self.user_repository.update_insight_frequency(
                user_id, frequency
            )

            if updated_user:
                success_msg = f"""
✅ **Frequency Updated Successfully**

New insight generation frequency: Every {frequency} messages

Current progress: {updated_user.messages_since_last_insight}/{frequency} messages

I'll generate new insights about you after {frequency - updated_user.messages_since_last_insight} more messages.
"""
                await update.message.reply_text(success_msg)
                logger.info(f"Updated insight frequency for user {user_id} to {frequency}")
            else:
                error_msg = "Sorry, I couldn't update your frequency setting. Please try again."
                await update.message.reply_text(error_msg)

        except ValueError:
            error_msg = (
                "⚠️ Invalid frequency value. Please provide a number.\n\n"
                "Example: /set_frequency 15"
            )
            await update.message.reply_text(error_msg)
        except Exception as e:
            logger.error(
                f"Error setting frequency for user {user_id}: {e}", exc_info=True
            )
            error_msg = "Sorry, I encountered an error updating your frequency setting."
            await update.message.reply_text(error_msg)


def create_command_handler(
    conversation_service: ConversationService,
    user_repository: UserRepository,
    config: Config,
) -> CommandHandler:
    """
    Factory function to create a CommandHandler instance.

    Args:
        conversation_service: ConversationService instance
        user_repository: UserRepository instance
        config: Configuration instance

    Returns:
        CommandHandler instance
    """
    return CommandHandler(conversation_service, user_repository, config)
