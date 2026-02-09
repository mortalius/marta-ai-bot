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
from ..utils.formatter import markdown_to_telegram_html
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
        return self.user_repository.is_user_allowed(
            user_id, self.config.allowed_user_ids
        )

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

        # Register user in DB (so admin can see them even if unapproved)
        self.user_repository.get_or_create_user(
            user_id, username,
            first_name=user.first_name,
            last_name=user.last_name,
        )

        # Security check
        if not self._is_user_authorized(user_id):
            await update.message.reply_text(
                "⛔ Access Denied. This bot is private.\n"
                "Your access request is pending approval."
            )
            logger.warning(f"⛔ Unauthorized /start attempt from user {user_id} (@{username})")
            return

        logger.info(f"User {user_id} started the bot")

        welcome_message = (
            f"👋 Hello {user.first_name}! Welcome to your AI conversation bot.\n\n"
            "I'm powered by Claude AI and designed to have natural, context-aware "
            "conversations with you. I remember our previous discussions and learn "
            "about your preferences over time.\n\n"
            "<b>Key Features:</b>\n"
            "• Natural conversations with context awareness\n"
            "• Automatic insight generation about your preferences\n"
            "• Conversation statistics and history tracking\n\n"
            "<b>Available Commands:</b>\n"
            "/help - Show all available commands\n"
            "/insights - View current insights about you\n"
            "/stats - View conversation statistics\n"
            "/set_frequency &lt;number&gt; - Set insight generation frequency\n\n"
            "Let's start chatting! Just send me a message."
        )
        await update.message.reply_text(welcome_message, parse_mode="HTML")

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

        help_message = (
            "📚 <b>Available Commands</b>\n\n"
            "<b>Basic Commands:</b>\n"
            "/start - Start the bot and see welcome message\n"
            "/help - Show this help message\n\n"
            "<b>Insights &amp; Statistics:</b>\n"
            "/insights - View current insights about your preferences and patterns\n"
            "/stats - View detailed conversation statistics\n\n"
            "<b>Configuration:</b>\n"
            "/set_frequency &lt;number&gt; - Set how often insights are generated\n"
            "  Example: /set_frequency 15 (generates insights every 15 messages)\n"
            "  Default: 10 messages\n\n"
            "<b>How It Works:</b>\n"
            "I use advanced AI to have natural conversations with you. As we chat, "
            "I automatically learn about your preferences, interests, and communication "
            "style. These insights help me provide more personalized and relevant responses.\n\n"
            "<b>Privacy:</b>\n"
            "All conversations are stored locally and used only to improve our interactions. "
            "Your data is never shared with third parties.\n\n"
            "<b>Tips:</b>\n"
            "• Be natural - just chat with me like you would with a friend\n"
            "• Ask questions, share thoughts, or discuss topics you're interested in\n"
            "• Use /insights regularly to see what I've learned about you\n"
            "• Adjust /set_frequency based on how often you want insights updated\n\n"
            "Need more help? Just ask me anything!"
        )
        await update.message.reply_text(help_message, parse_mode="HTML")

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
                no_insights_msg = (
                    "🤔 <b>No Insights Yet</b>\n\n"
                    "I haven't generated any insights about you yet. This happens when:\n"
                    "• We haven't had enough conversations\n"
                    "• Not enough messages since the last insight generation\n\n"
                    "Keep chatting with me, and I'll start learning about your "
                    "preferences and patterns!"
                )
                await update.message.reply_text(no_insights_msg, parse_mode="HTML")
                return

            # Build insights message
            insights_message = "💡 <b>Your Current Insights</b>\n\n"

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
                insights_message += f"<b>{category_display}:</b>\n"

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

            await update.message.reply_text(insights_message, parse_mode="HTML")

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
            stats_message = "📊 <b>Your Conversation Statistics</b>\n\n"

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
            stats_message += f"\n💡 <b>Insights</b>\n"
            stats_message += f"Active Insights: {total_insights}\n"

            if insight_summary.get("last_generated"):
                stats_message += f"Last Generated: {insight_summary['last_generated']}\n"

            # Categories breakdown
            categories = insight_summary.get("categories", {})
            if categories:
                stats_message += f"\n📂 <b>Insights by Category:</b>\n"
                for category, count in categories.items():
                    category_display = category.replace("_", " ").title()
                    stats_message += f"• {category_display}: {count}\n"

            # Recent activity
            recent_count = summary.get("recent_message_count", 0)
            if recent_count > 0:
                stats_message += f"\n📝 Recent Messages: {recent_count}\n"

            is_custom = summary.get("is_custom_frequency", False)
            freq_label = f"Every {insight_frequency} messages"
            if is_custom:
                freq_label += " (custom)"
            else:
                freq_label += " (global default)"
            stats_message += (
                f"\n⚙️ <b>Settings</b>\n"
                f"Insight Frequency: {freq_label}\n"
            )

            stats_message += (
                "\n💡 Tip: Use /set_frequency to adjust how often insights are generated!"
            )

            await update.message.reply_text(stats_message, parse_mode="HTML")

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

        # Get current user state
        db_user = self.user_repository.get_user(user_id)
        current_is_custom = db_user and db_user.insight_generation_frequency is not None
        global_default = self.config.insight_generation_frequency

        # Check if frequency argument is provided
        if not context.args or len(context.args) == 0:
            current_freq = db_user.insight_generation_frequency if current_is_custom else global_default
            freq_source = "custom" if current_is_custom else f"global default"
            usage_msg = (
                "⚙️ <b>Set Insight Generation Frequency</b>\n\n"
                "<b>Usage:</b>\n"
                "  /set_frequency &lt;number&gt; — set custom frequency\n"
                "  /set_frequency default — reset to global default\n\n"
                "<b>Example:</b> /set_frequency 15\n\n"
                "This sets how many messages should be exchanged before I generate "
                "new insights about you.\n\n"
                "<b>Recommended Values:</b>\n"
                "• 5-10: Frequent updates (more insights, potentially less stable)\n"
                f"• 10-15: Balanced (global default: {global_default})\n"
                "• 15-25: Less frequent (more stable insights)\n\n"
                f"Current frequency: {current_freq} ({freq_source})"
            )
            await update.message.reply_text(usage_msg, parse_mode="HTML")
            return

        try:
            arg = context.args[0].strip().lower()

            # Handle reset to default
            if arg == "default":
                updated_user = self.user_repository.reset_insight_frequency(user_id)
                if updated_user:
                    success_msg = (
                        "✅ <b>Frequency Reset to Default</b>\n\n"
                        f"Now using global default: Every {global_default} messages\n\n"
                        f"Current progress: {updated_user.messages_since_last_insight}/{global_default} messages"
                    )
                    await update.message.reply_text(success_msg, parse_mode="HTML")
                    logger.info(f"Reset insight frequency for user {user_id} to global default")
                else:
                    await update.message.reply_text("Sorry, I couldn't reset your frequency setting.")
                return

            # Parse frequency value
            frequency = int(arg)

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
                success_msg = (
                    "✅ <b>Frequency Updated Successfully</b>\n\n"
                    f"New insight generation frequency: Every {frequency} messages (custom)\n\n"
                    f"Current progress: {updated_user.messages_since_last_insight}/{frequency} messages\n\n"
                    f"I'll generate new insights about you after "
                    f"{frequency - updated_user.messages_since_last_insight} more messages.\n\n"
                    f"Use /set_frequency default to reset to global default ({global_default})."
                )
                await update.message.reply_text(success_msg, parse_mode="HTML")
                logger.info(f"Updated insight frequency for user {user_id} to {frequency}")
            else:
                error_msg = "Sorry, I couldn't update your frequency setting. Please try again."
                await update.message.reply_text(error_msg)

        except ValueError:
            error_msg = (
                "⚠️ Invalid frequency value. Please provide a number or 'default'.\n\n"
                "Examples:\n"
                "  /set_frequency 15\n"
                "  /set_frequency default"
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
