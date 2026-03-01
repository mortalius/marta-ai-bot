"""
Database models for the Telegram AI Bot.

This module defines SQLAlchemy models for storing conversations, user memory,
and user data.
"""

from datetime import datetime
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    DateTime,
    Boolean,
    ForeignKey,
    Index,
)
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import relationship, backref

Base = declarative_base()


class User(Base):
    """
    User model for tracking Telegram users and their statistics.
    """

    __tablename__ = "users"

    user_id = Column(Integer, primary_key=True, index=True)
    username = Column(String(255), nullable=True, index=True)
    first_name = Column(String(255), nullable=True)
    last_name = Column(String(255), nullable=True)
    total_messages = Column(Integer, default=0, nullable=False)
    last_message_timestamp = Column(DateTime, nullable=True)
    is_approved = Column(Boolean, default=False, nullable=False)
    is_blocked = Column(Boolean, default=False, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    agent_session_id = Column(String(255), nullable=True)  # SDK session ID for resume
    timezone = Column(String(50), nullable=True)  # IANA tz, e.g. "Europe/Moscow"
    persona = Column(String(50), default="marta", nullable=False)  # Active persona name
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )

    # Relationships
    conversations = relationship(
        "Conversation", back_populates="user", cascade="all, delete-orphan"
    )

    # Indexes
    __table_args__ = (
        Index("idx_user_active", "is_active"),
        Index("idx_user_last_message", "last_message_timestamp"),
    )

    def __repr__(self):
        return f"<User(user_id={self.user_id}, username='{self.username}', total_messages={self.total_messages})>"


class Conversation(Base):
    """
    Conversation model for storing message history.
    """

    __tablename__ = "conversations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, index=True)
    username = Column(String(255), nullable=True)
    message_role = Column(String(50), nullable=False)  # 'user' or 'assistant'
    message_content = Column(Text, nullable=False)
    timestamp = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    tokens_used = Column(Integer, default=0, nullable=False)

    # Relationships
    user = relationship("User", back_populates="conversations")

    # Indexes
    __table_args__ = (
        Index("idx_conversation_user_timestamp", "user_id", "timestamp"),
        Index("idx_conversation_role", "message_role"),
        Index("idx_conversation_timestamp", "timestamp"),
    )

    def __repr__(self):
        return f"<Conversation(id={self.id}, user_id={self.user_id}, role='{self.message_role}', timestamp={self.timestamp})>"


class UserMemory(Base):
    """Stores a single text block of known facts about the user.

    The agent updates this via the 'remember_fact' tool.
    The text is injected into the system prompt on every message.
    """
    __tablename__ = "user_memory"

    user_id = Column(Integer, ForeignKey("users.user_id"), primary_key=True)
    memory_text = Column(Text, nullable=False, default="")
    updated_at = Column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False,
    )

    user = relationship("User", backref="memory")


class ScheduledTrigger(Base):
    """Scheduled trigger for proactive bot actions."""
    __tablename__ = "scheduled_triggers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    action_type = Column(String(50), nullable=False)  # "send_message" | "agent_process"
    action_payload = Column(Text, nullable=False)
    cron_expression = Column(String(255), nullable=True)  # NULL = one-shot
    next_fire_at = Column(DateTime, nullable=False, index=True)  # UTC
    fire_status = Column(String(20), default="pending", nullable=False)  # "pending" | "firing" | "done"
    is_active = Column(Boolean, default=True, nullable=False, index=True)
    last_fired_at = Column(DateTime, nullable=True)
    fire_count = Column(Integer, default=0, nullable=False)
    last_error = Column(Text, nullable=True)
    max_fires = Column(Integer, nullable=True)  # NULL = unlimited (recurring)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    user = relationship("User", backref="triggers")

    __table_args__ = (
        Index("idx_trigger_active_fire", "is_active", "next_fire_at"),
        Index("idx_trigger_user_active", "user_id", "is_active"),
    )


class UserNarrative(Base):
    """Rolling narrative summary of conversation — Narrative Memory."""
    __tablename__ = "user_narrative"

    user_id = Column(Integer, ForeignKey("users.user_id"), primary_key=True)
    narrative_text = Column(Text, nullable=False, default="")
    message_count_at_update = Column(Integer, default=0, nullable=False)
    updated_at = Column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False,
    )

    user = relationship("User", backref="narrative")


class UserEpisode(Base):
    """Time-stamped episodic memory entries."""
    __tablename__ = "user_episodes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, index=True)
    event_date = Column(DateTime, nullable=False)
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    user = relationship("User", backref=backref("episodes", cascade="all, delete-orphan"))

    __table_args__ = (
        Index("idx_episode_user_date", "user_id", "event_date"),
    )


class AgentMessageHistory(Base):
    """Stores serialized pydantic-ai message history per user."""
    __tablename__ = "agent_message_history"

    user_id = Column(Integer, ForeignKey("users.user_id"), primary_key=True)
    messages_json = Column(Text, nullable=False, default="[]")
    updated_at = Column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False,
    )

    user = relationship("User", backref="agent_history")


class UserNote(Base):
    """Per-user personal notes. Created/managed explicitly by user via agent."""
    __tablename__ = "user_notes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    content = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    user = relationship("User", backref=backref("notes", cascade="all, delete-orphan"))

    __table_args__ = (
        Index("idx_note_user_title", "user_id", "title", unique=True),
    )

    def __repr__(self):
        return f"<UserNote(id={self.id}, user_id={self.user_id}, title='{self.title}')>"


# Utility function to create all tables
def create_tables(engine):
    """
    Create all database tables.

    Args:
        engine: SQLAlchemy engine instance
    """
    Base.metadata.create_all(engine)


# Utility function to drop all tables (use with caution)
def drop_tables(engine):
    """
    Drop all database tables.

    Args:
        engine: SQLAlchemy engine instance
    """
    Base.metadata.drop_all(engine)
