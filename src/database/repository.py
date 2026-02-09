"""
Database repository layer for the Telegram AI Bot.

This module provides repository classes for database operations on User, Conversation,
Insight, and InsightGenerationLog models. Repositories handle CRUD operations and
complex queries while abstracting SQLAlchemy session management.
"""

from datetime import datetime, timedelta
from typing import List, Optional, Dict, Any
from sqlalchemy import create_engine, desc, and_, func
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from .models import Base, User, Conversation, Insight, InsightGenerationLog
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
        from sqlalchemy import text, inspect
        inspector = inspect(self.engine)

        if "users" in inspector.get_table_names():
            columns = {col["name"]: col for col in inspector.get_columns("users")}
            freq_col = columns.get("insight_generation_frequency")

            if freq_col is not None and freq_col.get("nullable") is False:
                # Migration: rebuild users table to make insight_generation_frequency
                # nullable and reset all values to NULL (use global default).
                # SQLite doesn't support ALTER COLUMN, so we rebuild the table.
                with self.engine.begin() as conn:
                    conn.execute(text("ALTER TABLE users RENAME TO _users_migrate"))
                    conn.execute(text("""
                        CREATE TABLE users (
                            user_id INTEGER NOT NULL PRIMARY KEY,
                            username VARCHAR(255),
                            first_name VARCHAR(255),
                            last_name VARCHAR(255),
                            total_messages INTEGER NOT NULL DEFAULT 0,
                            last_message_timestamp DATETIME,
                            insight_generation_frequency INTEGER,
                            messages_since_last_insight INTEGER NOT NULL DEFAULT 0,
                            is_approved BOOLEAN NOT NULL DEFAULT 0,
                            is_blocked BOOLEAN NOT NULL DEFAULT 0,
                            is_active BOOLEAN NOT NULL DEFAULT 1,
                            created_at DATETIME NOT NULL,
                            updated_at DATETIME NOT NULL
                        )
                    """))
                    conn.execute(text("""
                        INSERT INTO users (user_id, username, first_name, last_name,
                            total_messages, last_message_timestamp, insight_generation_frequency,
                            messages_since_last_insight, is_approved, is_blocked, is_active,
                            created_at, updated_at)
                        SELECT user_id, username, first_name, last_name,
                            total_messages, last_message_timestamp, NULL,
                            messages_since_last_insight, is_approved, is_blocked, is_active,
                            created_at, updated_at
                        FROM _users_migrate
                    """))
                    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_user_id ON users (user_id)"))
                    conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_username ON users (username)"))
                    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_user_active ON users (is_active)"))
                    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_user_last_message ON users (last_message_timestamp)"))
                    conn.execute(text("DROP TABLE _users_migrate"))
                logger.info(
                    "Migration: rebuilt users table with nullable insight_generation_frequency, "
                    "all values reset to NULL (will use global default)"
                )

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
            user.messages_since_last_insight += 1
            user.last_message_timestamp = datetime.utcnow()
            user.updated_at = datetime.utcnow()
            self.commit()
            logger.debug(
                f"Updated activity for user {user_id}: total_messages={user.total_messages}"
            )
        return user

    def reset_insight_counter(self, user_id: int) -> Optional[User]:
        """
        Reset the messages_since_last_insight counter.

        Args:
            user_id: Telegram user ID

        Returns:
            Updated User instance or None if not found
        """
        user = self.get_user(user_id)
        if user:
            user.messages_since_last_insight = 0
            self.commit()
            logger.debug(f"Reset insight counter for user {user_id}")
        return user

    def update_insight_frequency(self, user_id: int, frequency: int) -> Optional[User]:
        """
        Update the insight generation frequency for a user (custom override).

        Args:
            user_id: Telegram user ID
            frequency: New frequency value

        Returns:
            Updated User instance or None if not found
        """
        user = self.get_user(user_id)
        if user:
            user.insight_generation_frequency = frequency
            self.commit()
            logger.debug(f"Updated insight frequency for user {user_id} to {frequency} (custom)")
        return user

    def reset_insight_frequency(self, user_id: int) -> Optional[User]:
        """
        Reset insight generation frequency to global default (NULL in DB).

        Args:
            user_id: Telegram user ID

        Returns:
            Updated User instance or None if not found
        """
        user = self.get_user(user_id)
        if user:
            user.insight_generation_frequency = None
            self.commit()
            logger.debug(f"Reset insight frequency for user {user_id} to global default")
        return user

    def get_effective_frequency(self, user_id: int, default_frequency: int) -> int:
        """
        Get effective insight generation frequency for a user.
        Returns user's custom value if set, otherwise the global default.

        Args:
            user_id: Telegram user ID
            default_frequency: Global default from config

        Returns:
            Effective frequency value
        """
        user = self.get_user(user_id)
        if user and user.insight_generation_frequency is not None:
            return user.insight_generation_frequency
        return default_frequency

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

    def should_generate_insights(self, user_id: int, default_frequency: int = 10) -> bool:
        """
        Check if insights should be generated for user.

        Uses user's custom frequency if set, otherwise the global default.

        Args:
            user_id: Telegram user ID
            default_frequency: Global default frequency from config

        Returns:
            True if insights should be generated, False otherwise
        """
        user = self.get_user(user_id)
        if not user:
            return False
        frequency = user.insight_generation_frequency if user.insight_generation_frequency is not None else default_frequency
        return user.messages_since_last_insight >= frequency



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

    def get_messages_in_range(
        self,
        user_id: int,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
    ) -> List[Conversation]:
        """
        Get messages within a time range.

        Args:
            user_id: Telegram user ID
            start_time: Start timestamp (optional)
            end_time: End timestamp (optional)

        Returns:
            List of Conversation instances
        """
        query = self.session.query(Conversation).filter(
            Conversation.user_id == user_id
        )

        if start_time:
            query = query.filter(Conversation.timestamp >= start_time)
        if end_time:
            query = query.filter(Conversation.timestamp <= end_time)

        return query.order_by(Conversation.timestamp).all()

    def get_conversation_history(
        self, user_id: int, limit: int = 10
    ) -> List[Dict[str, Any]]:
        """
        Get formatted conversation history for a user.

        Args:
            user_id: Telegram user ID
            limit: Maximum number of messages

        Returns:
            List of dictionaries with 'role' and 'content' keys
        """
        messages = self.get_recent_messages(user_id, limit)
        # Reverse to get chronological order
        messages.reverse()
        return [
            {"role": msg.message_role, "content": msg.message_content}
            for msg in messages
        ]

    def delete_old_messages(
        self, user_id: int, keep_recent: int = 100
    ) -> int:
        """
        Delete old messages, keeping only the most recent ones.

        Args:
            user_id: Telegram user ID
            keep_recent: Number of recent messages to keep

        Returns:
            Number of messages deleted
        """
        # Get IDs of messages to keep
        keep_ids = (
            self.session.query(Conversation.id)
            .filter(Conversation.user_id == user_id)
            .order_by(desc(Conversation.timestamp))
            .limit(keep_recent)
            .subquery()
        )

        # Delete messages not in keep list
        deleted = (
            self.session.query(Conversation)
            .filter(
                and_(
                    Conversation.user_id == user_id,
                    Conversation.id.notin_(keep_ids),
                )
            )
            .delete(synchronize_session=False)
        )

        self.commit()
        logger.info(f"Deleted {deleted} old messages for user {user_id}")
        return deleted

    def get_total_messages_count(self, user_id: int) -> int:
        """
        Get total number of messages for a user.

        Args:
            user_id: Telegram user ID

        Returns:
            Total message count
        """
        return (
            self.session.query(func.count(Conversation.id))
            .filter(Conversation.user_id == user_id)
            .scalar()
        )


class InsightRepository(BaseRepository):
    """
    Repository for Insight model operations.
    """

    def create_insight(
        self,
        user_id: int,
        category: str,
        insight_key: str,
        insight_value: str,
        confidence_score: float = 0.0,
        evidence_messages: Optional[List[Any]] = None,
    ) -> Insight:
        """
        Create a new insight.

        Args:
            user_id: Telegram user ID
            category: Insight category
            insight_key: Unique key for the insight
            insight_value: Insight content/description
            confidence_score: Confidence score (0.0 to 1.0)
            evidence_messages: List of supporting message IDs or excerpts

        Returns:
            Created Insight instance

        Raises:
            IntegrityError: If active insight with same key exists for user
        """
        insight = Insight(
            user_id=user_id,
            category=category,
            insight_key=insight_key,
            insight_value=insight_value,
            confidence_score=confidence_score,
            evidence_messages=evidence_messages or [],
        )
        self.session.add(insight)
        try:
            self.commit()
            logger.info(
                f"Created insight for user {user_id}: {category}/{insight_key}"
            )
            return insight
        except IntegrityError:
            self.rollback()
            logger.error(
                f"Active insight with key '{insight_key}' already exists for user {user_id}"
            )
            raise

    def get_insight(self, insight_id: int) -> Optional[Insight]:
        """
        Get insight by ID.

        Args:
            insight_id: Insight ID

        Returns:
            Insight instance or None if not found
        """
        return self.session.query(Insight).filter(Insight.id == insight_id).first()

    def get_user_insights(
        self, user_id: int, active_only: bool = True
    ) -> List[Insight]:
        """
        Get all insights for a user.

        Args:
            user_id: Telegram user ID
            active_only: If True, return only active insights

        Returns:
            List of Insight instances
        """
        query = self.session.query(Insight).filter(Insight.user_id == user_id)

        if active_only:
            query = query.filter(Insight.is_active == True)

        return query.order_by(desc(Insight.last_updated)).all()

    def get_insights_by_category(
        self, user_id: int, category: str, active_only: bool = True
    ) -> List[Insight]:
        """
        Get insights for a user by category.

        Args:
            user_id: Telegram user ID
            category: Insight category
            active_only: If True, return only active insights

        Returns:
            List of Insight instances
        """
        query = self.session.query(Insight).filter(
            and_(Insight.user_id == user_id, Insight.category == category)
        )

        if active_only:
            query = query.filter(Insight.is_active == True)

        return query.order_by(desc(Insight.confidence_score)).all()

    def get_insight_by_key(
        self, user_id: int, insight_key: str, active_only: bool = True
    ) -> Optional[Insight]:
        """
        Get insight by key for a user.

        Args:
            user_id: Telegram user ID
            insight_key: Insight key
            active_only: If True, return only active insight

        Returns:
            Insight instance or None if not found
        """
        query = self.session.query(Insight).filter(
            and_(Insight.user_id == user_id, Insight.insight_key == insight_key)
        )

        if active_only:
            query = query.filter(Insight.is_active == True)

        return query.first()

    def update_insight(
        self,
        insight_id: int,
        insight_value: Optional[str] = None,
        confidence_score: Optional[float] = None,
        evidence_messages: Optional[List[Any]] = None,
    ) -> Optional[Insight]:
        """
        Update an existing insight.

        Args:
            insight_id: Insight ID
            insight_value: New insight value (optional)
            confidence_score: New confidence score (optional)
            evidence_messages: New evidence messages (optional)

        Returns:
            Updated Insight instance or None if not found
        """
        insight = self.get_insight(insight_id)
        if insight:
            if insight_value is not None:
                insight.insight_value = insight_value
            if confidence_score is not None:
                insight.confidence_score = confidence_score
            if evidence_messages is not None:
                insight.evidence_messages = evidence_messages

            insight.last_updated = datetime.utcnow()
            insight.version += 1
            self.commit()
            logger.info(f"Updated insight {insight_id}, version {insight.version}")
        return insight

    def deprecate_insight(self, insight_id: int) -> Optional[Insight]:
        """
        Mark an insight as inactive (deprecated).

        Args:
            insight_id: Insight ID

        Returns:
            Updated Insight instance or None if not found
        """
        insight = self.get_insight(insight_id)
        if insight:
            insight.is_active = False
            insight.last_updated = datetime.utcnow()
            self.commit()
            logger.info(f"Deprecated insight {insight_id}")
        return insight

    def get_high_confidence_insights(
        self, user_id: int, min_confidence: float = 0.7
    ) -> List[Insight]:
        """
        Get high-confidence active insights for a user.

        Args:
            user_id: Telegram user ID
            min_confidence: Minimum confidence score threshold

        Returns:
            List of high-confidence Insight instances
        """
        return (
            self.session.query(Insight)
            .filter(
                and_(
                    Insight.user_id == user_id,
                    Insight.is_active == True,
                    Insight.confidence_score >= min_confidence,
                )
            )
            .order_by(desc(Insight.confidence_score))
            .all()
        )

    def get_insights_summary(self, user_id: int) -> Dict[str, int]:
        """
        Get summary statistics of insights for a user.

        Args:
            user_id: Telegram user ID

        Returns:
            Dictionary with insight counts by category
        """
        results = (
            self.session.query(Insight.category, func.count(Insight.id))
            .filter(and_(Insight.user_id == user_id, Insight.is_active == True))
            .group_by(Insight.category)
            .all()
        )

        return {category: count for category, count in results}


class InsightGenerationLogRepository(BaseRepository):
    """
    Repository for InsightGenerationLog model operations.
    """

    def create_log(
        self,
        user_id: int,
        messages_analyzed: int = 0,
        insights_created: int = 0,
        insights_updated: int = 0,
        insights_deprecated: int = 0,
        processing_time_seconds: float = 0.0,
        tokens_used: int = 0,
    ) -> InsightGenerationLog:
        """
        Create a new insight generation log entry.

        Args:
            user_id: Telegram user ID
            messages_analyzed: Number of messages analyzed
            insights_created: Number of insights created
            insights_updated: Number of insights updated
            insights_deprecated: Number of insights deprecated
            processing_time_seconds: Processing time in seconds
            tokens_used: Number of API tokens used

        Returns:
            Created InsightGenerationLog instance
        """
        log = InsightGenerationLog(
            user_id=user_id,
            messages_analyzed=messages_analyzed,
            insights_created=insights_created,
            insights_updated=insights_updated,
            insights_deprecated=insights_deprecated,
            processing_time_seconds=processing_time_seconds,
            tokens_used=tokens_used,
        )
        self.session.add(log)
        self.commit()
        logger.info(
            f"Created insight generation log for user {user_id}: "
            f"created={insights_created}, updated={insights_updated}, "
            f"deprecated={insights_deprecated}"
        )
        return log

    def get_recent_logs(
        self, user_id: int, limit: int = 10
    ) -> List[InsightGenerationLog]:
        """
        Get recent insight generation logs for a user.

        Args:
            user_id: Telegram user ID
            limit: Maximum number of logs to retrieve

        Returns:
            List of InsightGenerationLog instances
        """
        return (
            self.session.query(InsightGenerationLog)
            .filter(InsightGenerationLog.user_id == user_id)
            .order_by(desc(InsightGenerationLog.generation_timestamp))
            .limit(limit)
            .all()
        )

    def get_logs_in_range(
        self,
        user_id: int,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
    ) -> List[InsightGenerationLog]:
        """
        Get insight generation logs within a time range.

        Args:
            user_id: Telegram user ID
            start_time: Start timestamp (optional)
            end_time: End timestamp (optional)

        Returns:
            List of InsightGenerationLog instances
        """
        query = self.session.query(InsightGenerationLog).filter(
            InsightGenerationLog.user_id == user_id
        )

        if start_time:
            query = query.filter(
                InsightGenerationLog.generation_timestamp >= start_time
            )
        if end_time:
            query = query.filter(
                InsightGenerationLog.generation_timestamp <= end_time
            )

        return query.order_by(InsightGenerationLog.generation_timestamp).all()

    def get_total_statistics(self, user_id: int) -> Dict[str, Any]:
        """
        Get aggregate statistics for a user's insight generation.

        Args:
            user_id: Telegram user ID

        Returns:
            Dictionary with aggregate statistics
        """
        result = (
            self.session.query(
                func.count(InsightGenerationLog.id).label("total_runs"),
                func.sum(InsightGenerationLog.messages_analyzed).label(
                    "total_messages"
                ),
                func.sum(InsightGenerationLog.insights_created).label(
                    "total_created"
                ),
                func.sum(InsightGenerationLog.insights_updated).label(
                    "total_updated"
                ),
                func.sum(InsightGenerationLog.insights_deprecated).label(
                    "total_deprecated"
                ),
                func.sum(InsightGenerationLog.processing_time_seconds).label(
                    "total_processing_time"
                ),
                func.sum(InsightGenerationLog.tokens_used).label("total_tokens"),
                func.avg(InsightGenerationLog.processing_time_seconds).label(
                    "avg_processing_time"
                ),
            )
            .filter(InsightGenerationLog.user_id == user_id)
            .first()
        )

        return {
            "total_runs": result.total_runs or 0,
            "total_messages_analyzed": result.total_messages or 0,
            "total_insights_created": result.total_created or 0,
            "total_insights_updated": result.total_updated or 0,
            "total_insights_deprecated": result.total_deprecated or 0,
            "total_processing_time": result.total_processing_time or 0.0,
            "total_tokens_used": result.total_tokens or 0,
            "avg_processing_time": float(result.avg_processing_time or 0.0),
        }

    def get_last_generation_time(self, user_id: int) -> Optional[datetime]:
        """
        Get the timestamp of the last insight generation for a user.

        Args:
            user_id: Telegram user ID

        Returns:
            Datetime of last generation or None if no logs exist
        """
        result = (
            self.session.query(
                func.max(InsightGenerationLog.generation_timestamp)
            )
            .filter(InsightGenerationLog.user_id == user_id)
            .scalar()
        )
        return result
