"""
Command handlers for the Telegram bot.

This module contains handlers for bot commands like /start, /memory, /stats,
and /help.
"""

from telegram import Update
from telegram.ext import ContextTypes

from datetime import timezone

from ..database.repository import UserRepository, UserMemoryRepository, ConversationRepository
from ..services.session_manager import HistoryManager
from ..utils.config import Config
from ..utils.logger import get_logger

logger = get_logger(__name__)


class CommandHandler:
    """Handler for bot commands."""

    def __init__(
        self,
        user_repository: UserRepository,
        memory_repo: UserMemoryRepository,
        conversation_repo: ConversationRepository,
        config: Config,
        history_manager: HistoryManager = None,
        trigger_repo=None,
        note_repo=None,
        event_repo=None,
    ):
        self.user_repository = user_repository
        self.memory_repo = memory_repo
        self.conversation_repo = conversation_repo
        self.config = config
        self.history_manager = history_manager
        self.trigger_repo = trigger_repo
        self.note_repo = note_repo
        self.event_repo = event_repo
        logger.info("CommandHandler initialized")

    async def _is_user_authorized(self, user_id: int) -> bool:
        """Check if user is authorized to use the bot."""
        return await self.user_repository.is_user_allowed(user_id)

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
        await self.user_repository.get_or_create_user(
            user_id, username,
            first_name=user.first_name,
            last_name=user.last_name,
        )

        # Security check
        if not await self._is_user_authorized(user_id):
            await update.message.reply_text(
                "Доступ закрыт. Это приватный бот.\n"
                "Запрос на доступ отправлен администратору."
            )
            logger.warning(f"⛔ Unauthorized /start attempt from user {user_id} (@{username})")
            return

        logger.info(f"User {user_id} started the bot")

        # Set menu button emoji for user's current persona
        db_user = await self.user_repository.get_user(user_id)
        persona = (db_user.persona if db_user else None) or "marta"
        from ..utils.telegram import update_menu_button_emoji
        await update_menu_button_emoji(context.bot, user_id, persona, self.config.webapp_url)

        welcome_message = (
            f"Привет, {user.first_name}! Я Марта — твой персональный AI-ассистент.\n\n"
            "Напиши /help чтобы узнать, что я умею, или просто отправь мне сообщение."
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
        if not await self._is_user_authorized(user_id):
            await update.message.reply_text("Доступ закрыт. Это приватный бот.")
            logger.warning(f"⛔ Unauthorized /help attempt from user {user_id}")
            return

        logger.info(f"User {user_id} requested help")

        help_message = (
            "<b>Марта — персональный AI-ассистент</b>\n\n"
            "<b>Общение:</b>\n"
            "• Отвечаю на вопросы и веду диалог\n"
            "• Распознаю голосовые сообщения\n"
            "• Понимаю фотографии и изображения\n"
            "• Переключение персоны — попроси сменить стиль общения "
            "(Марта, Профессионал, Бунтарка, Философ, Хаос)\n\n"
            "<b>Память:</b>\n"
            "• Запоминаю факты о тебе между разговорами\n"
            "• Веду нарратив разговора — не теряю контекст в длинных диалогах\n"
            "• Помню значимые моменты из твоей жизни\n\n"
            "<b>Инструменты:</b>\n"
            "• Поиск в интернете и открытие ссылок\n"
            "• Погода и поиск картинок\n"
            "• Саммари YouTube видео по ссылке\n"
            "• Персональные заметки (списки, идеи, ссылки)\n"
            "• Напоминания и расписание — попроси напомнить о чём-то "
            "или присылать регулярные сообщения (поддерживается cron)\n\n"
            "<b>Команды:</b>\n"
            "/memory — факты, которые я о тебе помню\n"
            "/stats — статистика общения\n"
            "/notes — твои заметки\n"
            "/calendar — календарь, события и напоминания\n"
            "/reset — начать диалог заново (память сохраняется)\n"
            "/help — эта справка"
        )
        await update.message.reply_text(help_message, parse_mode="HTML")

    async def memory_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Show known facts about the user (/memory)."""
        if not update.message or not update.effective_user:
            return

        user_id = update.effective_user.id

        if not await self.user_repository.is_user_allowed(user_id):
            await update.message.reply_text("Доступ закрыт.")
            return

        memory_text = await self.memory_repo.get_memory_text(user_id)

        if not memory_text:
            await update.message.reply_text(
                "Пока ничего не запомнила.\n\n"
                "Чем больше общаемся, тем больше узнаю. "
                "Можешь попросить меня запомнить что-нибудь конкретное."
            )
            return

        lines = [l for l in memory_text.split("\n") if l.strip()]
        response = f"Факты о тебе ({len(lines)}):\n\n{memory_text}"

        if len(response) > 4000:
            response = response[:4000] + "\n\n... (truncated)"

        await update.message.reply_text(response)

    async def stats_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Show conversation statistics."""
        if not update.message or not update.effective_user:
            return

        user_id = update.effective_user.id

        if not await self.user_repository.is_user_allowed(user_id):
            await update.message.reply_text("Доступ закрыт.")
            return

        user = await self.user_repository.get_user(user_id)
        if not user:
            await update.message.reply_text("Статистика пока недоступна.")
            return

        memory_text = await self.memory_repo.get_memory_text(user_id)
        memory_lines = [l for l in memory_text.split("\n") if l.strip()] if memory_text else []

        stats_text = (
            f"Статистика\n\n"
            f"Сообщений: {user.total_messages}\n"
            f"Фактов в памяти: {len(memory_lines)}\n"
            f"Общаемся с: {user.created_at.strftime('%Y-%m-%d') if user.created_at else '—'}\n"
            f"Последняя активность: {user.last_message_timestamp.strftime('%Y-%m-%d %H:%M') if user.last_message_timestamp else '—'}"
        )

        await update.message.reply_text(stats_text)

    async def reset_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle /reset command — clear agent session and start fresh."""
        if not update.message or not update.effective_user:
            return

        user_id = update.effective_user.id

        if not await self._is_user_authorized(user_id):
            await update.message.reply_text("Доступ закрыт.")
            return

        # Clear all history (agent messages + conversation log)
        if self.history_manager:
            await self.history_manager.full_reset(user_id)

        logger.info(f"User {user_id} reset their session")
        await update.message.reply_text(
            "Сессия сброшена. Следующее сообщение начнёт новый диалог.\n"
            "Память сохранена — проверь через /memory."
        )


    async def calendar_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle /calendar command — show upcoming events and active reminders/tasks."""
        from datetime import datetime
        if not update.message or not update.effective_user:
            return
        user_id = update.effective_user.id
        if not await self._is_user_authorized(user_id):
            await update.message.reply_text("Доступ закрыт.")
            return

        # Get user timezone for local time display
        user = await self.user_repository.get_user(user_id)
        user_tz = None
        if user and user.timezone:
            try:
                import pytz
                user_tz = pytz.timezone(user.timezone)
            except Exception:
                pass

        # Fetch events (future only)
        events = []
        if self.event_repo:
            now_utc = datetime.now(timezone.utc)
            events = await self.event_repo.get_user_events(user_id, from_date=now_utc)

        # Fetch active triggers
        triggers = []
        if self.trigger_repo:
            triggers = await self.trigger_repo.get_user_triggers(user_id, active_only=True)

        if not events and not triggers:
            await update.message.reply_text(
                "Календарь пуст. Попроси меня создать событие или напоминание!"
            )
            return

        lines = ["<b>📅 Календарь</b>"]

        # Events section
        if events:
            lines.append("\n🔵 <b>События:</b>")
            for e in events:
                if user_tz and e.start_at:
                    start_local = e.start_at.astimezone(user_tz)
                    time_str = start_local.strftime("%d.%m %H:%M")
                    if e.end_at:
                        end_local = e.end_at.astimezone(user_tz)
                        time_str += f"–{end_local.strftime('%H:%M')}"
                elif e.all_day:
                    time_str = e.start_at.strftime("%d.%m") + " (весь день)"
                else:
                    time_str = e.start_at.strftime("%d.%m %H:%M") + " UTC"
                    if e.end_at:
                        time_str += f"–{e.end_at.strftime('%H:%M')} UTC"
                loc = f", 📍 {e.location}" if e.location else ""
                lines.append(f"  • <b>{e.title}</b> — {time_str}{loc}")

        # Triggers section
        if triggers:
            lines.append("\n⏰ <b>Напоминания и задачи:</b>")
            for t in triggers:
                if user_tz and t.next_fire_at:
                    local_time = t.next_fire_at.astimezone(user_tz)
                    time_str = local_time.strftime("%d.%m %H:%M")
                else:
                    time_str = t.next_fire_at.strftime("%d.%m %H:%M") + " UTC"

                schedule = f" 🔁 {t.cron_expression}" if t.cron_expression else ""
                icon = "📋" if t.action_type == "agent_process" else "💬"
                lines.append(
                    f"  {icon} <b>{t.name}</b> — ⏰ {time_str}{schedule}"
                )

        await update.message.reply_text("\n".join(lines), parse_mode="HTML")

    async def notes_command(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle /notes command — list user's notes."""
        import html as html_module
        if not update.message or not update.effective_user:
            return
        user_id = update.effective_user.id
        if not await self._is_user_authorized(user_id):
            await update.message.reply_text("Доступ закрыт.")
            return
        if not self.note_repo:
            await update.message.reply_text("Заметки не настроены.")
            return
        notes = await self.note_repo.get_user_notes(user_id)
        if not notes:
            await update.message.reply_text(
                "Нет сохранённых заметок.\n\n"
                "Попроси меня сохранить заметку — например:\n"
                "«Сохрани заметку Покупки: молоко, хлеб, сыр»"
            )
            return
        lines = [f"<b>Твои заметки ({len(notes)}):</b>\n"]
        for n in notes:
            title_escaped = html_module.escape(n.title)
            preview = html_module.escape(n.content[:60].replace("\n", " "))
            if len(n.content) > 60:
                preview += "..."
            label_html = ""
            if n.labels:
                labels_escaped = [html_module.escape(l) for l in n.labels]
                label_html = " " + " ".join(f"<code>{l}</code>" for l in labels_escaped)
            lines.append(f"#{n.id} <b>{title_escaped}</b>{label_html} — {preview}")
        await update.message.reply_text("\n".join(lines), parse_mode="HTML")


def create_command_handler(
    user_repository: UserRepository,
    memory_repo: UserMemoryRepository,
    conversation_repo: ConversationRepository,
    config: Config,
    history_manager: HistoryManager = None,
    trigger_repo=None,
    note_repo=None,
    event_repo=None,
) -> CommandHandler:
    return CommandHandler(user_repository, memory_repo, conversation_repo, config, history_manager, trigger_repo, note_repo, event_repo)
