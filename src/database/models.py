"""
Database models for the Telegram AI Bot.

This module defines SQLAlchemy models for storing conversations, insights,
insight generation logs, and user data.
"""

from datetime import datetime
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    DateTime,
    Float,
    Boolean,
    ForeignKey,
    Index,
    JSON,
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
    insight_generation_frequency = Column(Integer, nullable=True, default=None)
    messages_since_last_insight = Column(Integer, default=0, nullable=False)
    is_approved = Column(Boolean, default=False, nullable=False)
    is_blocked = Column(Boolean, default=False, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )

    # Relationships
    conversations = relationship(
        "Conversation", back_populates="user", cascade="all, delete-orphan"
    )
    insights = relationship(
        "Insight", back_populates="user", cascade="all, delete-orphan"
    )
    insight_logs = relationship(
        "InsightGenerationLog", back_populates="user", cascade="all, delete-orphan"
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


class Insight(Base):
    """
    Insight model for storing user insights and patterns.
    """

    __tablename__ = "insights"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, index=True)
    category = Column(String(100), nullable=False, index=True)
    insight_key = Column(String(255), nullable=False)
    insight_value = Column(Text, nullable=False)
    confidence_score = Column(Float, default=0.0, nullable=False)
    evidence_messages = Column(JSON, nullable=True)  # List of message IDs or excerpts
    first_observed = Column(DateTime, default=datetime.utcnow, nullable=False)
    last_updated = Column(
        DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False
    )
    version = Column(Integer, default=1, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False, index=True)

    # Relationships
    user = relationship("User", back_populates="insights")

    # Indexes
    __table_args__ = (
        Index("idx_insight_user_category", "user_id", "category"),
        Index("idx_insight_user_active", "user_id", "is_active"),
        Index("idx_insight_category_active", "category", "is_active"),
        Index("idx_insight_confidence", "confidence_score"),
        Index("idx_insight_key", "insight_key"),
        # Unique constraint for active insights with same key per user
        Index(
            "idx_unique_active_insight",
            "user_id",
            "insight_key",
            "is_active",
            unique=True,
            sqlite_where=Column("is_active") == True,
        ),
    )

    def __repr__(self):
        return f"<Insight(id={self.id}, user_id={self.user_id}, category='{self.category}', key='{self.insight_key}', active={self.is_active})>"


class InsightGenerationLog(Base):
    """
    Log model for tracking insight generation processes and performance.
    """

    __tablename__ = "insight_generation_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, index=True)
    messages_analyzed = Column(Integer, default=0, nullable=False)
    insights_created = Column(Integer, default=0, nullable=False)
    insights_updated = Column(Integer, default=0, nullable=False)
    insights_deprecated = Column(Integer, default=0, nullable=False)
    generation_timestamp = Column(
        DateTime, default=datetime.utcnow, nullable=False, index=True
    )
    processing_time_seconds = Column(Float, default=0.0, nullable=False)
    tokens_used = Column(Integer, default=0, nullable=False)

    # Relationships
    user = relationship("User", back_populates="insight_logs")

    # Indexes
    __table_args__ = (
        Index("idx_log_user_timestamp", "user_id", "generation_timestamp"),
        Index("idx_log_timestamp", "generation_timestamp"),
    )

    def __repr__(self):
        return f"<InsightGenerationLog(id={self.id}, user_id={self.user_id}, created={self.insights_created}, updated={self.insights_updated}, timestamp={self.generation_timestamp})>"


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
