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
from sqlalchemy.orm import relationship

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
