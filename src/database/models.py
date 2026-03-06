"""
Database models for the Telegram AI Bot.

This module defines SQLAlchemy models for storing conversations, user memory,
and user data. Designed for PostgreSQL with TIMESTAMPTZ, CHECK constraints,
JSONB, and CITEXT.

Note: All `updated_at` columns rely on PostgreSQL triggers for auto-update
(no `onupdate` in Python). See the schema DDL for trigger definitions.
"""

from sqlalchemy import (
    Column,
    Integer,
    BigInteger,
    String,
    Text,
    Boolean,
    ForeignKey,
    Index,
    CheckConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP, CITEXT
from sqlalchemy.orm import DeclarativeBase, relationship, backref


class Base(DeclarativeBase):
    pass


class User(Base):
    """
    User model for tracking Telegram users and their statistics.

    Removed columns (vs SQLite version):
    - agent_session_id: dead column, never used
    - is_active: redundant with is_blocked
    """

    __tablename__ = "users"

    user_id = Column(BigInteger, primary_key=True)
    username = Column(String(32), nullable=True)  # Telegram limit is 32 chars
    first_name = Column(String(255), nullable=True)
    last_name = Column(String(255), nullable=True)
    total_messages = Column(Integer, default=0, nullable=False)
    last_message_timestamp = Column(TIMESTAMP(timezone=True), nullable=True)
    is_approved = Column(Boolean, default=False, nullable=False)
    is_blocked = Column(Boolean, default=False, nullable=False)
    timezone = Column(String(50), nullable=True)  # IANA tz, e.g. "Europe/Moscow"
    persona = Column(String(50), default="marta", nullable=False)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    # Relationships
    conversations = relationship(
        "Conversation", back_populates="user", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index(
            "idx_user_username", "username", postgresql_where=(username.isnot(None))
        ),
        Index(
            "idx_user_last_message",
            last_message_timestamp.desc().nulls_last(),
        ),
    )

    def __repr__(self):
        return f"<User(user_id={self.user_id}, username='{self.username}', total_messages={self.total_messages})>"


class Conversation(Base):
    """
    Conversation model for storing message history.

    Removed columns (vs SQLite version):
    - username: denormalized, never queried (join via user_id)
    - tokens_used: always 0, dead column

    Added columns:
    - created_at: explicit creation timestamp
    """

    __tablename__ = "conversations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    message_role = Column(String(20), nullable=False)
    message_content = Column(Text, nullable=False)
    timestamp = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    # Relationships
    user = relationship("User", back_populates="conversations")

    __table_args__ = (
        CheckConstraint(
            "message_role IN ('user', 'assistant')",
            name="ck_conversation_role",
        ),
        Index("idx_conversation_user_ts_desc", "user_id", timestamp.desc()),
    )

    def __repr__(self):
        return f"<Conversation(id={self.id}, user_id={self.user_id}, role='{self.message_role}', timestamp={self.timestamp})>"


class UserMemory(Base):
    """Stores a single text block of known facts about the user.

    The agent updates this via the 'remember_fact' tool.
    The text is injected into the system prompt on every message.
    """

    __tablename__ = "user_memory"

    user_id = Column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        primary_key=True,
    )
    memory_text = Column(Text, nullable=False, default="")
    updated_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    user = relationship("User", backref="memory")


class Event(Base):
    """Calendar event — a time block in the user's schedule.

    Events are NOT executed. They exist for reference (meetings, appointments,
    deadlines). Linked reminders are ScheduledTrigger rows with event_id set.
    """

    __tablename__ = "events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=False, server_default="")
    start_at = Column(TIMESTAMP(timezone=True), nullable=False)
    end_at = Column(TIMESTAMP(timezone=True), nullable=True)
    all_day = Column(Boolean, nullable=False, server_default="false")
    location = Column(String(500), nullable=True)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    user = relationship("User", backref="events")
    reminders = relationship("ScheduledTrigger", backref="event", lazy="selectin")

    __table_args__ = (
        Index("idx_event_user_date", "user_id", "start_at"),
    )


class ScheduledTrigger(Base):
    """Scheduled trigger for proactive bot actions.

    Added columns (vs SQLite version):
    - last_fire_attempt_at: idempotency tracking for crash recovery
    - event_id: optional FK to events (linked reminder)
    """

    __tablename__ = "scheduled_triggers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    name = Column(String(255), nullable=False)
    action_type = Column(String(50), nullable=False)
    action_payload = Column(Text, nullable=False)
    cron_expression = Column(String(255), nullable=True)  # NULL = one-shot
    next_fire_at = Column(TIMESTAMP(timezone=True), nullable=False)
    fire_status = Column(String(20), default="pending", nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    last_fired_at = Column(TIMESTAMP(timezone=True), nullable=True)
    last_fire_attempt_at = Column(TIMESTAMP(timezone=True), nullable=True)
    fire_count = Column(Integer, default=0, nullable=False)
    last_error = Column(Text, nullable=True)
    max_fires = Column(Integer, nullable=True)  # NULL = unlimited (recurring)
    event_id = Column(
        Integer,
        ForeignKey("events.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    user = relationship("User", backref="triggers")

    __table_args__ = (
        CheckConstraint(
            "action_type IN ('send_message', 'agent_process')",
            name="ck_trigger_action_type",
        ),
        CheckConstraint(
            "fire_status IN ('pending', 'firing', 'done')",
            name="ck_trigger_fire_status",
        ),
        # Partial index: only active+pending triggers matter for due-trigger scan
        Index(
            "idx_trigger_due",
            "next_fire_at",
            postgresql_where="is_active = true AND fire_status = 'pending'",
        ),
        # Partial index: user's active triggers
        Index(
            "idx_trigger_user_active",
            "user_id",
            postgresql_where="is_active = true",
        ),
    )


class UserNarrative(Base):
    """Rolling narrative summary of conversation -- Narrative Memory."""

    __tablename__ = "user_narrative"

    user_id = Column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        primary_key=True,
    )
    narrative_text = Column(Text, nullable=False, default="")
    message_count_at_update = Column(Integer, default=0, nullable=False)
    updated_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    user = relationship("User", backref="narrative")


class UserEpisode(Base):
    """Time-stamped episodic memory entries."""

    __tablename__ = "user_episodes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    event_date = Column(TIMESTAMP(timezone=True), nullable=False)
    content = Column(Text, nullable=False)
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    user = relationship(
        "User", backref=backref("episodes", cascade="all, delete-orphan")
    )

    __table_args__ = (
        Index("idx_episode_user_date", "user_id", "event_date"),
    )


class AgentMessageHistory(Base):
    """Stores serialized pydantic-ai message history per user."""

    __tablename__ = "agent_message_history"

    user_id = Column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        primary_key=True,
    )
    messages_json = Column(JSONB, nullable=False, server_default="'[]'::jsonb")
    updated_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    user = relationship("User", backref="agent_history")


class UserNote(Base):
    """Per-user personal notes. Created/managed explicitly by user via agent."""

    __tablename__ = "user_notes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(
        BigInteger,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    title = Column(CITEXT, nullable=False)
    content = Column(Text, nullable=False, default="")
    labels = Column(JSONB, nullable=False, server_default="'[]'")
    created_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at = Column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    user = relationship(
        "User", backref=backref("notes", cascade="all, delete-orphan")
    )

    __table_args__ = (
        Index("idx_note_user_title", "user_id", "title", unique=True),
    )

    def __repr__(self):
        return f"<UserNote(id={self.id}, user_id={self.user_id}, title='{self.title}')>"
