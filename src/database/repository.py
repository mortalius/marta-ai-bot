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

from .models import Base, User, Conversation, UserMemory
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
        """Run ad-hoc schema migrations for SQLite. Currently a no-op."""
        pass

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

    def append_to_memory(self, user_id: int, fact: str) -> str:
        """Append a fact to memory. Returns updated text."""
        current = self.get_memory_text(user_id)
        if current:
            updated = f"{current}\n- {fact}"
        else:
            updated = f"- {fact}"
        self.set_memory_text(user_id, updated)
        return updated
