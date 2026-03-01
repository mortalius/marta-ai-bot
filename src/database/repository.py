"""
Database repository layer for the Telegram AI Bot.

This module provides repository classes for database operations on User, Conversation,
and UserMemory models. Repositories handle CRUD operations and complex queries
while abstracting SQLAlchemy session management.
"""

from datetime import datetime
from typing import List, Optional
from sqlalchemy import create_engine, desc
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from .models import Base, User, Conversation, UserMemory, ScheduledTrigger, UserNote, AgentMessageHistory, UserNarrative, UserEpisode
from ..utils.logger import get_logger

logger = get_logger(__name__)


class DatabaseManager:
    """
    Database manager for handling database connections and sessions.
    """

    def __init__(self, database_url: str):
        """
        Initialize database manager.

        Args:
            database_url: SQLAlchemy database URL
        """
        self.database_url = database_url
        self.engine = create_engine(database_url, echo=False)
        self.SessionLocal = sessionmaker(
            autocommit=False, autoflush=False, bind=self.engine
        )
        logger.info(f"Database manager initialized with URL: {database_url}")

    def create_tables(self):
        """Create all database tables."""
        Base.metadata.create_all(bind=self.engine)
        logger.info("Database tables created successfully")

    def run_migrations(self):
        """Run ad-hoc schema migrations for SQLite."""
        from sqlalchemy import text
        try:
            with self.engine.connect() as conn:
                try:
                    conn.execute(text("ALTER TABLE users ADD COLUMN timezone VARCHAR(50)"))
                    conn.commit()
                except Exception:
                    pass
            with self.engine.connect() as conn:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS scheduled_triggers (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(user_id),
                        name VARCHAR(255) NOT NULL,
                        action_type VARCHAR(50) NOT NULL,
                        action_payload TEXT NOT NULL,
                        cron_expression VARCHAR(255),
                        next_fire_at DATETIME NOT NULL,
                        fire_status VARCHAR(20) NOT NULL DEFAULT 'pending',
                        is_active BOOLEAN NOT NULL DEFAULT 1,
                        last_fired_at DATETIME,
                        fire_count INTEGER NOT NULL DEFAULT 0,
                        last_error TEXT,
                        max_fires INTEGER,
                        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                """))
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS idx_trigger_active_fire ON scheduled_triggers(is_active, next_fire_at)"
                ))
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS idx_trigger_user_active ON scheduled_triggers(user_id, is_active)"
                ))
                conn.commit()
            with self.engine.connect() as conn:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS user_notes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(user_id),
                        title VARCHAR(255) NOT NULL,
                        content TEXT NOT NULL DEFAULT '',
                        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                """))
                conn.execute(text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_note_user_title "
                    "ON user_notes(user_id, title COLLATE NOCASE)"
                ))
                conn.commit()
            with self.engine.connect() as conn:
                try:
                    conn.execute(text("ALTER TABLE users ADD COLUMN persona VARCHAR(50) DEFAULT 'marta' NOT NULL"))
                    conn.commit()
                except Exception:
                    pass
            with self.engine.connect() as conn:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS agent_message_history (
                        user_id INTEGER PRIMARY KEY REFERENCES users(user_id),
                        messages_json TEXT NOT NULL DEFAULT '[]',
                        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                """))
                conn.commit()
            with self.engine.connect() as conn:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS user_narrative (
                        user_id INTEGER PRIMARY KEY REFERENCES users(user_id),
                        narrative_text TEXT NOT NULL DEFAULT '',
                        message_count_at_update INTEGER NOT NULL DEFAULT 0,
                        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                """))
                conn.commit()
            with self.engine.connect() as conn:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS user_episodes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(user_id),
                        event_date DATETIME NOT NULL,
                        content TEXT NOT NULL,
                        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                """))
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS idx_episode_user_date ON user_episodes(user_id, event_date)"
                ))
                conn.commit()
            logger.info("Migrations applied successfully")
        except Exception as e:
            logger.error(f"Migration error: {e}")

    def get_session(self) -> Session:
        """
        Get a new database session.

        Returns:
            SQLAlchemy session instance
        """
        return self.SessionLocal()


class BaseRepository:
    """
    Base repository class with common database operations.
    """

    def __init__(self, session: Session):
        """
        Initialize base repository.

        Args:
            session: SQLAlchemy session instance
        """
        self.session = session

    def commit(self):
        """Commit the current transaction."""
        try:
            self.session.commit()
        except SQLAlchemyError as e:
            self.session.rollback()
            logger.error(f"Error committing transaction: {e}")
            raise

    def rollback(self):
        """Rollback the current transaction."""
        self.session.rollback()

    def refresh(self, instance):
        """
        Refresh an instance from the database.

        Args:
            instance: Model instance to refresh
        """
        self.session.refresh(instance)


class UserRepository(BaseRepository):
    """
    Repository for User model operations.
    """

    def create_user(
        self,
        user_id: int,
        username: Optional[str] = None,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
    ) -> User:
        """
        Create a new user.

        Args:
            user_id: Telegram user ID
            username: Telegram username (optional)
            first_name: Telegram first name (optional)
            last_name: Telegram last name (optional)

        Returns:
            Created User instance

        Raises:
            IntegrityError: If user already exists
        """
        user = User(
            user_id=user_id,
            username=username,
            first_name=first_name,
            last_name=last_name,
        )
        self.session.add(user)
        try:
            self.commit()
            logger.info(f"Created user: {user_id} (username: {username})")
            return user
        except IntegrityError:
            self.rollback()
            logger.error(f"User {user_id} already exists")
            raise

    def get_user(self, user_id: int) -> Optional[User]:
        """
        Get user by ID.

        Args:
            user_id: Telegram user ID

        Returns:
            User instance or None if not found
        """
        return self.session.query(User).filter(User.user_id == user_id).first()

    def get_or_create_user(
        self, user_id: int, username: Optional[str] = None,
        first_name: Optional[str] = None, last_name: Optional[str] = None,
    ) -> User:
        """
        Get existing user or create if doesn't exist.
        Updates username, first_name, last_name if changed.

        Args:
            user_id: Telegram user ID
            username: Telegram username (optional)
            first_name: Telegram first name (optional)
            last_name: Telegram last name (optional)

        Returns:
            User instance
        """
        user = self.get_user(user_id)
        if not user:
            user = self.create_user(user_id, username, first_name, last_name)
        else:
            changed = False
            if username and user.username != username:
                user.username = username
                changed = True
            if first_name and user.first_name != first_name:
                user.first_name = first_name
                changed = True
            if last_name and user.last_name != last_name:
                user.last_name = last_name
                changed = True
            if changed:
                self.commit()
        return user

    def update_user_activity(self, user_id: int) -> Optional[User]:
        """
        Update user's last message timestamp and increment message count.

        Args:
            user_id: Telegram user ID

        Returns:
            Updated User instance or None if not found
        """
        user = self.get_user(user_id)
        if user:
            user.total_messages += 1
            user.last_message_timestamp = datetime.utcnow()
            user.updated_at = datetime.utcnow()
            self.commit()
            logger.debug(
                f"Updated activity for user {user_id}: total_messages={user.total_messages}"
            )
        return user

    def is_user_allowed(self, user_id: int, allowed_user_ids: Optional[List[int]] = None) -> bool:
        """
        Check if a user is allowed to interact with the bot.

        Logic:
        1. If user is in ALLOWED_USER_IDS env → auto-approve in DB + allow
        2. If is_blocked → deny
        3. If is_approved → allow
        4. Otherwise → deny (pending approval)

        Args:
            user_id: Telegram user ID
            allowed_user_ids: Optional list of whitelisted user IDs from env

        Returns:
            True if user is allowed, False otherwise
        """
        user = self.get_user(user_id)

        # If user is in env whitelist, auto-approve and allow
        if allowed_user_ids is not None and user_id in allowed_user_ids:
            if user and not user.is_approved:
                user.is_approved = True
                self.commit()
            return True

        if not user:
            return False

        # Blocked takes priority
        if user.is_blocked:
            return False

        # Check approval
        return user.is_approved

    def approve_user(self, user_id: int) -> Optional[User]:
        """Approve a user for bot access."""
        user = self.get_user(user_id)
        if user:
            user.is_approved = True
            self.commit()
            logger.info(f"Approved user {user_id}")
        return user

    def block_user(self, user_id: int) -> Optional[User]:
        """Block a user from bot access."""
        user = self.get_user(user_id)
        if user:
            user.is_blocked = True
            user.is_active = False
            self.commit()
            logger.info(f"Blocked user {user_id}")
        return user

    def unblock_user(self, user_id: int) -> Optional[User]:
        """Unblock a user."""
        user = self.get_user(user_id)
        if user:
            user.is_blocked = False
            user.is_active = True
            self.commit()
            logger.info(f"Unblocked user {user_id}")
        return user

    def get_all_users(self, status_filter: Optional[str] = None) -> List[User]:
        """
        Get all users with optional status filter.

        Args:
            status_filter: Optional filter - 'approved', 'pending', 'blocked'

        Returns:
            List of User instances
        """
        query = self.session.query(User)

        if status_filter == "approved":
            query = query.filter(User.is_approved == True, User.is_blocked == False)
        elif status_filter == "pending":
            query = query.filter(User.is_approved == False, User.is_blocked == False)
        elif status_filter == "blocked":
            query = query.filter(User.is_blocked == True)

        return query.order_by(desc(User.last_message_timestamp)).all()

    def update_persona(self, user_id: int, persona_name: str) -> Optional[str]:
        """Update user's active persona. Returns old persona name or None."""
        user = self.get_user(user_id)
        if not user:
            return None
        old = user.persona
        user.persona = persona_name
        self.commit()
        logger.info(f"User {user_id} persona changed: {old} -> {persona_name}")
        return old

    def delete_user(self, user_id: int) -> bool:
        """
        Delete a user and all related data.

        Args:
            user_id: Telegram user ID

        Returns:
            True if deleted, False if not found
        """
        user = self.get_user(user_id)
        if not user:
            return False

        self.session.delete(user)
        self.commit()
        logger.info(f"Deleted user {user_id} and all related data")
        return True


class ConversationRepository(BaseRepository):
    """
    Repository for Conversation model operations.
    """

    def add_message(
        self,
        user_id: int,
        username: Optional[str],
        message_role: str,
        message_content: str,
        tokens_used: int = 0,
    ) -> Conversation:
        """
        Add a new message to conversation history.

        Args:
            user_id: Telegram user ID
            username: Telegram username
            message_role: Role ('user' or 'assistant')
            message_content: Message text
            tokens_used: Number of tokens used in this message

        Returns:
            Created Conversation instance
        """
        conversation = Conversation(
            user_id=user_id,
            username=username,
            message_role=message_role,
            message_content=message_content,
            tokens_used=tokens_used,
        )
        self.session.add(conversation)
        self.commit()
        logger.debug(
            f"Added {message_role} message for user {user_id}, tokens: {tokens_used}"
        )
        return conversation

    def get_recent_messages(
        self, user_id: int, limit: int = 10
    ) -> List[Conversation]:
        """
        Get recent conversation messages for a user.

        Args:
            user_id: Telegram user ID
            limit: Maximum number of messages to retrieve

        Returns:
            List of Conversation instances, ordered by timestamp (newest first)
        """
        return (
            self.session.query(Conversation)
            .filter(Conversation.user_id == user_id)
            .order_by(desc(Conversation.timestamp))
            .limit(limit)
            .all()
        )


    def delete_user_conversations(self, user_id: int) -> int:
        """Delete all conversations for a user. Returns deleted count."""
        count = self.session.query(Conversation).filter(Conversation.user_id == user_id).delete()
        self.commit()
        logger.info(f"Deleted {count} conversations for user {user_id}")
        return count

    def delete_messages_before(self, user_id: int, before_timestamp: datetime) -> int:
        """Delete conversations older than cutoff. Used by Reflection cleanup."""
        count = (
            self.session.query(Conversation)
            .filter(Conversation.user_id == user_id, Conversation.timestamp < before_timestamp)
            .delete()
        )
        self.commit()
        return count


class UserMemoryRepository(BaseRepository):
    """CRUD for user_memory."""

    def get_memory_text(self, user_id: int) -> str:
        """Get the user's memory text."""
        memory = self.session.query(UserMemory).filter_by(user_id=user_id).first()
        return memory.memory_text if memory else ""

    def set_memory_text(self, user_id: int, text: str) -> None:
        """Set the full memory text."""
        memory = self.session.query(UserMemory).filter_by(user_id=user_id).first()
        if memory:
            memory.memory_text = text
        else:
            memory = UserMemory(user_id=user_id, memory_text=text)
            self.session.add(memory)
        self.session.commit()

    def count_memory_facts(self, user_id: int) -> int:
        """Count the number of fact lines in user memory."""
        text = self.get_memory_text(user_id)
        if not text:
            return 0
        return len([line for line in text.split("\n") if line.strip()])

    def append_to_memory(self, user_id: int, fact: str) -> str:
        """Append a fact to memory. Returns updated text."""
        current = self.get_memory_text(user_id)
        if current:
            updated = f"{current}\n- {fact}"
        else:
            updated = f"- {fact}"
        self.set_memory_text(user_id, updated)
        return updated


class TriggerRepository(BaseRepository):
    """Repository for ScheduledTrigger operations."""

    def create_trigger(
        self, user_id: int, name: str, action_type: str,
        action_payload: str, next_fire_at: datetime,
        cron_expression: Optional[str] = None, max_fires: Optional[int] = None,
    ) -> ScheduledTrigger:
        trigger = ScheduledTrigger(
            user_id=user_id, name=name, action_type=action_type,
            action_payload=action_payload, next_fire_at=next_fire_at,
            cron_expression=cron_expression, is_active=True,
            max_fires=max_fires if cron_expression else 1,
        )
        self.session.add(trigger)
        self.commit()
        logger.info(
            "DB trigger created: id=%s user=%s name=%r type=%s",
            trigger.id, user_id, name, action_type,
        )
        return trigger

    def get_due_triggers(self, now_utc: datetime) -> List[ScheduledTrigger]:
        return (
            self.session.query(ScheduledTrigger)
            .filter(
                ScheduledTrigger.is_active == True,
                ScheduledTrigger.next_fire_at <= now_utc,
                ScheduledTrigger.fire_status == "pending",
            )
            .order_by(ScheduledTrigger.next_fire_at).all()
        )

    def set_fire_status(self, trigger: ScheduledTrigger, status: str) -> None:
        """Set fire_status to 'pending', 'firing', or 'done'."""
        trigger.fire_status = status
        self.commit()

    def get_user_triggers(self, user_id: int, active_only: bool = True) -> List[ScheduledTrigger]:
        query = self.session.query(ScheduledTrigger).filter(ScheduledTrigger.user_id == user_id)
        if active_only:
            query = query.filter(ScheduledTrigger.is_active == True)
        return query.order_by(ScheduledTrigger.next_fire_at).all()

    def cancel_trigger(self, trigger_id: int, user_id: int) -> bool:
        trigger = (
            self.session.query(ScheduledTrigger)
            .filter(ScheduledTrigger.id == trigger_id, ScheduledTrigger.user_id == user_id,
                    ScheduledTrigger.is_active == True)
            .first()
        )
        if not trigger:
            logger.debug("Cancel trigger: id=%s user=%s — not found or already inactive", trigger_id, user_id)
            return False
        trigger.is_active = False
        self.commit()
        logger.info("Trigger cancelled: id=%s user=%s name=%r", trigger_id, user_id, trigger.name)
        return True

    def mark_fired(self, trigger: ScheduledTrigger, next_fire_at: Optional[datetime] = None,
                   error: Optional[str] = None) -> None:
        trigger.fire_count += 1
        trigger.last_fired_at = datetime.utcnow()
        trigger.last_error = error
        trigger.fire_status = "done"
        if error:
            logger.debug("Trigger #%s fired with error: %s (count=%s)", trigger.id, error, trigger.fire_count)
        if trigger.max_fires and trigger.fire_count >= trigger.max_fires:
            trigger.is_active = False
            logger.info("Trigger #%s deactivated: reached max_fires=%s", trigger.id, trigger.max_fires)
        elif next_fire_at:
            trigger.next_fire_at = next_fire_at
            trigger.fire_status = "pending"  # Reset for next cycle
            if error:
                logger.info("Trigger #%s rescheduled despite error: next_fire=%s (count=%s)", trigger.id, next_fire_at, trigger.fire_count)
            else:
                logger.info("Trigger #%s rescheduled: next_fire=%s (count=%s)", trigger.id, next_fire_at, trigger.fire_count)
        else:
            trigger.is_active = False
            if error:
                logger.info("Trigger #%s deactivated after error (count=%s)", trigger.id, trigger.fire_count)
            else:
                logger.info("Trigger #%s deactivated: one-shot completed (count=%s)", trigger.id, trigger.fire_count)
        self.commit()

    def recover_stale_firing(self) -> int:
        """On startup, find triggers stuck in 'firing' status (crash recovery)."""
        stale = (
            self.session.query(ScheduledTrigger)
            .filter(ScheduledTrigger.fire_status == "firing", ScheduledTrigger.is_active == True)
            .all()
        )
        for trigger in stale:
            logger.warning(f"Trigger #{trigger.id} '{trigger.name}' stuck in 'firing' (crash recovery), resetting to 'pending'")
            trigger.fire_status = "pending"
        if stale:
            self.commit()
        return len(stale)

    def cleanup_inactive(self, days: int = 30) -> int:
        """Remove inactive triggers older than `days`."""
        from datetime import timedelta
        cutoff = datetime.utcnow() - timedelta(days=days)
        count = (
            self.session.query(ScheduledTrigger)
            .filter(ScheduledTrigger.is_active == False, ScheduledTrigger.updated_at < cutoff)
            .delete()
        )
        self.commit()
        return count


class NoteRepository(BaseRepository):
    """Repository for UserNote operations."""

    def upsert_note(self, user_id: int, title: str, content: str) -> UserNote:
        """Create or update a note by title for the given user."""
        note = (
            self.session.query(UserNote)
            .filter(UserNote.user_id == user_id, UserNote.title == title)
            .first()
        )
        if note:
            note.content = content
            note.updated_at = datetime.utcnow()
        else:
            note = UserNote(user_id=user_id, title=title, content=content)
            self.session.add(note)
        self.commit()
        return note

    def get_user_notes(self, user_id: int) -> List[UserNote]:
        """Get all notes for a user, ordered by updated_at desc."""
        return (
            self.session.query(UserNote)
            .filter(UserNote.user_id == user_id)
            .order_by(UserNote.updated_at.desc())
            .all()
        )

    def get_note_by_title(self, user_id: int, title: str) -> Optional[UserNote]:
        """Get a specific note by title (exact match first, then case-insensitive substring)."""
        # Exact match
        note = (
            self.session.query(UserNote)
            .filter(UserNote.user_id == user_id, UserNote.title == title)
            .first()
        )
        if note:
            return note
        # Case-insensitive substring fallback
        from sqlalchemy import func
        return (
            self.session.query(UserNote)
            .filter(
                UserNote.user_id == user_id,
                func.lower(UserNote.title).contains(title.lower()),
            )
            .first()
        )

    def get_note_by_id(self, note_id: int, user_id: int) -> Optional[UserNote]:
        """Get note by ID (scoped to user)."""
        return (
            self.session.query(UserNote)
            .filter(UserNote.id == note_id, UserNote.user_id == user_id)
            .first()
        )

    def delete_note(self, note_id: int, user_id: int) -> bool:
        """Delete a note by ID. Returns True if deleted."""
        note = self.get_note_by_id(note_id, user_id)
        if not note:
            return False
        self.session.delete(note)
        self.commit()
        return True

    def count_user_notes(self, user_id: int) -> int:
        """Count notes for a user."""
        return self.session.query(UserNote).filter(UserNote.user_id == user_id).count()


class MessageHistoryRepository(BaseRepository):
    """Repository for AgentMessageHistory — stores pydantic-ai message history per user."""

    def get_history_json(self, user_id: int) -> str:
        """Get serialized message history JSON string."""
        row = self.session.query(AgentMessageHistory).filter_by(user_id=user_id).first()
        return row.messages_json if row else "[]"

    def save_history_json(self, user_id: int, json_str: str) -> None:
        """Save serialized message history JSON string."""
        row = self.session.query(AgentMessageHistory).filter_by(user_id=user_id).first()
        if row:
            row.messages_json = json_str
            row.updated_at = datetime.utcnow()
        else:
            row = AgentMessageHistory(user_id=user_id, messages_json=json_str)
            self.session.add(row)
        self.commit()

    def clear_history(self, user_id: int) -> None:
        """Clear message history for a user."""
        row = self.session.query(AgentMessageHistory).filter_by(user_id=user_id).first()
        if row:
            row.messages_json = "[]"
            row.updated_at = datetime.utcnow()
            self.commit()


class NarrativeRepository(BaseRepository):
    """Repository for UserNarrative — rolling conversation summary."""

    def get_narrative(self, user_id: int) -> Optional[UserNarrative]:
        return self.session.query(UserNarrative).filter_by(user_id=user_id).first()

    def get_narrative_text(self, user_id: int) -> str:
        row = self.get_narrative(user_id)
        return row.narrative_text if row else ""

    def get_message_count_at_update(self, user_id: int) -> int:
        row = self.get_narrative(user_id)
        return row.message_count_at_update if row else 0

    def save_narrative(self, user_id: int, text: str, message_count: int) -> None:
        row = self.get_narrative(user_id)
        if row:
            row.narrative_text = text
            row.message_count_at_update = message_count
            row.updated_at = datetime.utcnow()
        else:
            row = UserNarrative(
                user_id=user_id, narrative_text=text,
                message_count_at_update=message_count,
            )
            self.session.add(row)
        self.commit()


class EpisodeRepository(BaseRepository):
    """Repository for UserEpisode — time-stamped episodic memory."""

    def add_episodes(self, user_id: int, episodes: list) -> int:
        """Add multiple episodes. Each dict: {event_date: datetime, content: str}.
        Returns count of episodes added."""
        count = 0
        for ep in episodes:
            row = UserEpisode(
                user_id=user_id,
                event_date=ep["event_date"],
                content=ep["content"],
            )
            self.session.add(row)
            count += 1
        if count:
            self.commit()
        return count

    def get_recent_episodes(self, user_id: int, limit: int = 20) -> list:
        """Get most recent episodes for prompt injection."""
        return (
            self.session.query(UserEpisode)
            .filter_by(user_id=user_id)
            .order_by(UserEpisode.event_date.desc())
            .limit(limit)
            .all()
        )[::-1]  # Reverse to chronological order

    def get_old_episodes(self, user_id: int, older_than: datetime) -> list:
        """Get episodes older than a date (for consolidation)."""
        return (
            self.session.query(UserEpisode)
            .filter(
                UserEpisode.user_id == user_id,
                UserEpisode.event_date < older_than,
            )
            .order_by(UserEpisode.event_date)
            .all()
        )

    def delete_episodes(self, episode_ids: list) -> int:
        """Delete episodes by ID (after consolidation)."""
        if not episode_ids:
            return 0
        count = (
            self.session.query(UserEpisode)
            .filter(UserEpisode.id.in_(episode_ids))
            .delete(synchronize_session="fetch")
        )
        self.commit()
        return count

    def count_user_episodes(self, user_id: int) -> int:
        return self.session.query(UserEpisode).filter_by(user_id=user_id).count()
