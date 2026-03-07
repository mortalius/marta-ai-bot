"""
Async database repository layer for the Telegram AI Bot (PostgreSQL).

All repository classes use session-per-operation pattern: each method creates
its own async session via the session_factory. No shared session state.

Uses SQLAlchemy 2.0 style: select() + session.execute() instead of session.query().
"""

import json
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select, update, delete, desc, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
)

from .models import (
    Base,
    User,
    Conversation,
    UserMemory,
    Event,
    ScheduledTrigger,
    UserNote,
    AgentMessageHistory,
    UserNarrative,
    UserEpisode,
)
from ..utils.logger import get_logger

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Retry decorator for transient DB errors
# ---------------------------------------------------------------------------
try:
    from asyncpg.exceptions import (
        TooManyConnectionsError,
        DeadlockDetectedError,
    )

    _transient_errors = (TooManyConnectionsError, DeadlockDetectedError)
except ImportError:
    # Fallback if asyncpg not installed yet
    _transient_errors = ()

db_retry = retry(
    retry=retry_if_exception_type(_transient_errors),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.5, min=0.5, max=5),
)


# ---------------------------------------------------------------------------
# DatabaseManager
# ---------------------------------------------------------------------------
class DatabaseManager:
    """Holds references to the async engine and session factory."""

    def __init__(
        self,
        engine: AsyncEngine,
        session_factory: async_sessionmaker[AsyncSession],
    ):
        self.engine = engine
        self.session_factory = session_factory
        logger.info("DatabaseManager initialized (async)")

    async def create_tables(self):
        """Create all database tables (use only for dev/testing)."""
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        logger.info("Database tables created successfully")


# ---------------------------------------------------------------------------
# UserRepository
# ---------------------------------------------------------------------------
class UserRepository:
    """Repository for User model operations."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    @db_retry
    async def get_user(self, user_id: int) -> Optional[User]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(User).where(User.user_id == user_id)
            )
            return result.scalar_one_or_none()

    async def create_user(
        self,
        user_id: int,
        username: Optional[str] = None,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
    ) -> User:
        async with self._session_factory() as session:
            user = User(
                user_id=user_id,
                username=username,
                first_name=first_name,
                last_name=last_name,
            )
            session.add(user)
            try:
                await session.commit()
                logger.info("Created user: %s (username: %s)", user_id, username)
                return user
            except IntegrityError:
                await session.rollback()
                logger.error("User %s already exists", user_id)
                raise

    @db_retry
    async def get_or_create_user(
        self,
        user_id: int,
        username: Optional[str] = None,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
    ) -> User:
        user = await self.get_user(user_id)
        if not user:
            user = await self.create_user(user_id, username, first_name, last_name)
        else:
            changed = False
            if username and user.username != username:
                changed = True
            if first_name and user.first_name != first_name:
                changed = True
            if last_name and user.last_name != last_name:
                changed = True
            if changed:
                async with self._session_factory() as session:
                    await session.execute(
                        update(User)
                        .where(User.user_id == user_id)
                        .values(
                            username=username or user.username,
                            first_name=first_name or user.first_name,
                            last_name=last_name or user.last_name,
                        )
                    )
                    await session.commit()
                # Re-fetch to return updated object
                user = await self.get_user(user_id)
        return user

    async def update_user_activity(self, user_id: int) -> None:
        """Atomic increment of total_messages and update last_message_timestamp."""
        async with self._session_factory() as session:
            await session.execute(
                update(User)
                .where(User.user_id == user_id)
                .values(
                    total_messages=User.total_messages + 1,
                    last_message_timestamp=func.now(),
                )
            )
            await session.commit()
            logger.debug("Updated activity for user %s", user_id)

    @db_retry
    async def is_user_allowed(self, user_id: int) -> bool:
        user = await self.get_user(user_id)
        if not user:
            return False
        if user.is_blocked:
            return False
        return user.is_approved

    async def approve_user(self, user_id: int) -> Optional[User]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(User).where(User.user_id == user_id)
            )
            user = result.scalar_one_or_none()
            if user:
                user.is_approved = True
                await session.commit()
                logger.info("Approved user %s", user_id)
            return user

    async def block_user(self, user_id: int) -> Optional[User]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(User).where(User.user_id == user_id)
            )
            user = result.scalar_one_or_none()
            if user:
                user.is_blocked = True
                await session.commit()
                logger.info("Blocked user %s", user_id)
            return user

    async def unblock_user(self, user_id: int) -> Optional[User]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(User).where(User.user_id == user_id)
            )
            user = result.scalar_one_or_none()
            if user:
                user.is_blocked = False
                await session.commit()
                logger.info("Unblocked user %s", user_id)
            return user

    async def get_all_users(
        self, status_filter: Optional[str] = None
    ) -> list[User]:
        async with self._session_factory() as session:
            stmt = select(User)

            if status_filter == "approved":
                stmt = stmt.where(
                    User.is_approved == True, User.is_blocked == False
                )
            elif status_filter == "pending":
                stmt = stmt.where(
                    User.is_approved == False, User.is_blocked == False
                )
            elif status_filter == "blocked":
                stmt = stmt.where(User.is_blocked == True)

            stmt = stmt.order_by(desc(User.last_message_timestamp))
            result = await session.execute(stmt)
            return list(result.scalars().all())

    async def update_persona(
        self, user_id: int, persona_name: str
    ) -> Optional[str]:
        """Update user's active persona. Returns old persona name or None."""
        user = await self.get_user(user_id)
        if not user:
            return None
        old = user.persona
        async with self._session_factory() as session:
            await session.execute(
                update(User)
                .where(User.user_id == user_id)
                .values(persona=persona_name)
            )
            await session.commit()
        logger.info("User %s persona changed: %s -> %s", user_id, old, persona_name)
        return old

    async def update_timezone(self, user_id: int, timezone: str) -> None:
        """Update user's timezone setting."""
        async with self._session_factory() as session:
            await session.execute(
                update(User)
                .where(User.user_id == user_id)
                .values(timezone=timezone)
            )
            await session.commit()
        logger.info("User %s timezone set to %s", user_id, timezone)

    async def delete_user(self, user_id: int) -> bool:
        async with self._session_factory() as session:
            result = await session.execute(
                select(User).where(User.user_id == user_id)
            )
            user = result.scalar_one_or_none()
            if not user:
                return False
            await session.delete(user)
            await session.commit()
            logger.info("Deleted user %s and all related data", user_id)
            return True


# ---------------------------------------------------------------------------
# ConversationRepository
# ---------------------------------------------------------------------------
class ConversationRepository:
    """Repository for Conversation model operations."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def add_message(
        self,
        user_id: int,
        message_role: str,
        message_content: str,
    ) -> Conversation:
        async with self._session_factory() as session:
            conversation = Conversation(
                user_id=user_id,
                message_role=message_role,
                message_content=message_content,
            )
            session.add(conversation)
            await session.commit()
            logger.debug(
                "Added %s message for user %s", message_role, user_id
            )
            return conversation

    async def get_recent_messages(
        self, user_id: int, limit: int = 10
    ) -> list[Conversation]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(Conversation)
                .where(Conversation.user_id == user_id)
                .order_by(desc(Conversation.timestamp))
                .limit(limit)
            )
            return list(result.scalars().all())

    async def delete_user_conversations(self, user_id: int) -> int:
        async with self._session_factory() as session:
            result = await session.execute(
                delete(Conversation).where(Conversation.user_id == user_id)
            )
            await session.commit()
            count = result.rowcount
            logger.info("Deleted %s conversations for user %s", count, user_id)
            return count

    async def delete_messages_before(
        self, user_id: int, before_timestamp: datetime
    ) -> int:
        """Delete conversations older than cutoff. Used by Reflection cleanup."""
        async with self._session_factory() as session:
            result = await session.execute(
                delete(Conversation).where(
                    Conversation.user_id == user_id,
                    Conversation.timestamp < before_timestamp,
                )
            )
            await session.commit()
            return result.rowcount


# ---------------------------------------------------------------------------
# UserMemoryRepository
# ---------------------------------------------------------------------------
class UserMemoryRepository:
    """CRUD for user_memory."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def get_memory_text(self, user_id: int) -> str:
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserMemory).where(UserMemory.user_id == user_id)
            )
            memory = result.scalar_one_or_none()
            return memory.memory_text if memory else ""

    async def set_memory_text(self, user_id: int, text: str) -> None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserMemory).where(UserMemory.user_id == user_id)
            )
            memory = result.scalar_one_or_none()
            if memory:
                memory.memory_text = text
            else:
                memory = UserMemory(user_id=user_id, memory_text=text)
                session.add(memory)
            await session.commit()

    async def count_memory_facts(self, user_id: int) -> int:
        text = await self.get_memory_text(user_id)
        if not text:
            return 0
        return len([line for line in text.split("\n") if line.strip()])

    async def append_to_memory(self, user_id: int, fact: str) -> str:
        """Append a fact to memory. Returns updated text."""
        current = await self.get_memory_text(user_id)
        if current:
            updated = f"{current}\n- {fact}"
        else:
            updated = f"- {fact}"
        await self.set_memory_text(user_id, updated)
        return updated


# ---------------------------------------------------------------------------
# TriggerRepository
# ---------------------------------------------------------------------------
class TriggerRepository:
    """Repository for ScheduledTrigger operations."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def create_trigger(
        self,
        user_id: int,
        name: str,
        action_type: str,
        action_payload: str,
        next_fire_at: datetime,
        cron_expression: Optional[str] = None,
        max_fires: Optional[int] = None,
    ) -> ScheduledTrigger:
        async with self._session_factory() as session:
            trigger = ScheduledTrigger(
                user_id=user_id,
                name=name,
                action_type=action_type,
                action_payload=action_payload,
                next_fire_at=next_fire_at,
                cron_expression=cron_expression,
                is_active=True,
                max_fires=max_fires if cron_expression else 1,
            )
            session.add(trigger)
            await session.commit()
            logger.info(
                "DB trigger created: id=%s user=%s name=%r type=%s",
                trigger.id,
                user_id,
                name,
                action_type,
            )
            return trigger

    @db_retry
    async def get_due_triggers(
        self, now_utc: datetime
    ) -> list[ScheduledTrigger]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(ScheduledTrigger)
                .where(
                    ScheduledTrigger.is_active == True,
                    ScheduledTrigger.next_fire_at <= now_utc,
                    ScheduledTrigger.fire_status == "pending",
                )
                .order_by(ScheduledTrigger.next_fire_at)
            )
            return list(result.scalars().all())

    async def set_fire_status(self, trigger_id: int, status: str) -> None:
        """Set fire_status to 'pending', 'firing', or 'done'."""
        async with self._session_factory() as session:
            await session.execute(
                update(ScheduledTrigger)
                .where(ScheduledTrigger.id == trigger_id)
                .values(fire_status=status)
            )
            await session.commit()

    async def set_fire_attempt_at(
        self, trigger_id: int, attempt_at: datetime
    ) -> None:
        """Record fire attempt timestamp for idempotency tracking."""
        async with self._session_factory() as session:
            await session.execute(
                update(ScheduledTrigger)
                .where(ScheduledTrigger.id == trigger_id)
                .values(last_fire_attempt_at=attempt_at)
            )
            await session.commit()

    async def get_user_triggers(
        self, user_id: int, active_only: bool = True
    ) -> list[ScheduledTrigger]:
        async with self._session_factory() as session:
            stmt = select(ScheduledTrigger).where(
                ScheduledTrigger.user_id == user_id
            )
            if active_only:
                stmt = stmt.where(ScheduledTrigger.is_active == True)
            stmt = stmt.order_by(ScheduledTrigger.next_fire_at)
            result = await session.execute(stmt)
            return list(result.scalars().all())

    async def cancel_trigger(self, trigger_id: int, user_id: int) -> bool:
        async with self._session_factory() as session:
            result = await session.execute(
                select(ScheduledTrigger).where(
                    ScheduledTrigger.id == trigger_id,
                    ScheduledTrigger.user_id == user_id,
                    ScheduledTrigger.is_active == True,
                )
            )
            trigger = result.scalar_one_or_none()
            if not trigger:
                logger.debug(
                    "Cancel trigger: id=%s user=%s -- not found or already inactive",
                    trigger_id,
                    user_id,
                )
                return False
            trigger.is_active = False
            await session.commit()
            logger.info(
                "Trigger cancelled: id=%s user=%s name=%r",
                trigger_id,
                user_id,
                trigger.name,
            )
            return True

    async def mark_fired(
        self,
        trigger_id: int,
        next_fire_at: Optional[datetime] = None,
        error: Optional[str] = None,
    ) -> None:
        """Mark a trigger as fired. Handles rescheduling and deactivation."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(ScheduledTrigger).where(ScheduledTrigger.id == trigger_id)
            )
            trigger = result.scalar_one_or_none()
            if not trigger:
                return

            trigger.fire_count += 1
            trigger.last_fired_at = datetime.now(timezone.utc)
            trigger.last_error = error
            trigger.fire_status = "done"

            if error:
                logger.debug(
                    "Trigger #%s fired with error: %s (count=%s)",
                    trigger.id,
                    error,
                    trigger.fire_count,
                )

            if trigger.max_fires and trigger.fire_count >= trigger.max_fires:
                trigger.is_active = False
                logger.info(
                    "Trigger #%s deactivated: reached max_fires=%s",
                    trigger.id,
                    trigger.max_fires,
                )
            elif next_fire_at:
                trigger.next_fire_at = next_fire_at
                trigger.fire_status = "pending"
                if error:
                    logger.info(
                        "Trigger #%s rescheduled despite error: next_fire=%s (count=%s)",
                        trigger.id,
                        next_fire_at,
                        trigger.fire_count,
                    )
                else:
                    logger.info(
                        "Trigger #%s rescheduled: next_fire=%s (count=%s)",
                        trigger.id,
                        next_fire_at,
                        trigger.fire_count,
                    )
            else:
                trigger.is_active = False
                if error:
                    logger.info(
                        "Trigger #%s deactivated after error (count=%s)",
                        trigger.id,
                        trigger.fire_count,
                    )
                else:
                    logger.info(
                        "Trigger #%s deactivated: one-shot completed (count=%s)",
                        trigger.id,
                        trigger.fire_count,
                    )

            await session.commit()

    async def recover_stale_firing(self) -> int:
        """On startup, find triggers stuck in 'firing' status (crash recovery)."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(ScheduledTrigger).where(
                    ScheduledTrigger.fire_status == "firing",
                    ScheduledTrigger.is_active == True,
                )
            )
            stale = list(result.scalars().all())
            for trigger in stale:
                logger.warning(
                    "Trigger #%s '%s' stuck in 'firing' (crash recovery), resetting to 'pending'",
                    trigger.id,
                    trigger.name,
                )
                trigger.fire_status = "pending"
            if stale:
                await session.commit()
            return len(stale)

    async def cleanup_inactive_triggers(self, days: int = 30) -> int:
        """Remove inactive triggers older than `days`."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        async with self._session_factory() as session:
            result = await session.execute(
                delete(ScheduledTrigger).where(
                    ScheduledTrigger.is_active == False,
                    ScheduledTrigger.updated_at < cutoff,
                )
            )
            await session.commit()
            return result.rowcount

    async def update_trigger_event(
        self, trigger_id: int, user_id: int, event_id: int
    ) -> bool:
        """Link a trigger to an event."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(ScheduledTrigger).where(
                    ScheduledTrigger.id == trigger_id,
                    ScheduledTrigger.user_id == user_id,
                )
            )
            trigger = result.scalar_one_or_none()
            if not trigger:
                return False
            trigger.event_id = event_id
            await session.commit()
            return True


# ---------------------------------------------------------------------------
# EventRepository
# ---------------------------------------------------------------------------
class EventRepository:
    """Repository for Event operations."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def create_event(
        self,
        user_id: int,
        title: str,
        start_at: datetime,
        end_at: Optional[datetime] = None,
        all_day: bool = False,
        location: Optional[str] = None,
        description: str = "",
    ) -> Event:
        async with self._session_factory() as session:
            event = Event(
                user_id=user_id,
                title=title,
                start_at=start_at,
                end_at=end_at,
                all_day=all_day,
                location=location,
                description=description,
            )
            session.add(event)
            await session.commit()
            await session.refresh(event)
            logger.info(
                "DB event created: id=%s user=%s title=%r",
                event.id,
                user_id,
                title,
            )
            return event

    async def get_user_events(
        self,
        user_id: int,
        from_date: Optional[datetime] = None,
        to_date: Optional[datetime] = None,
    ) -> list[Event]:
        """Get user events in a date range, ordered by start_at."""
        async with self._session_factory() as session:
            stmt = select(Event).where(Event.user_id == user_id)
            if from_date:
                stmt = stmt.where(Event.start_at >= from_date)
            if to_date:
                stmt = stmt.where(Event.start_at < to_date)
            stmt = stmt.order_by(Event.start_at)
            result = await session.execute(stmt)
            return list(result.scalars().all())

    async def get_event(self, event_id: int, user_id: int) -> Optional[Event]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(Event).where(
                    Event.id == event_id,
                    Event.user_id == user_id,
                )
            )
            return result.scalar_one_or_none()

    async def update_event(
        self, event_id: int, user_id: int, **kwargs
    ) -> Optional[Event]:
        """Partial update — only provided kwargs are applied."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(Event).where(
                    Event.id == event_id,
                    Event.user_id == user_id,
                )
            )
            event = result.scalar_one_or_none()
            if not event:
                return None
            for key, value in kwargs.items():
                if hasattr(event, key):
                    setattr(event, key, value)
            await session.commit()
            await session.refresh(event)
            return event

    async def delete_event(self, event_id: int, user_id: int) -> bool:
        """Delete event. Linked reminders get event_id=NULL (ON DELETE SET NULL)."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(Event).where(
                    Event.id == event_id,
                    Event.user_id == user_id,
                )
            )
            event = result.scalar_one_or_none()
            if not event:
                return False
            await session.delete(event)
            await session.commit()
            logger.info("DB event deleted: id=%s user=%s", event_id, user_id)
            return True

    async def cleanup_old_events(self, days: int = 90) -> int:
        """Remove events older than `days` (based on start_at)."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        async with self._session_factory() as session:
            result = await session.execute(
                delete(Event).where(Event.start_at < cutoff)
            )
            await session.commit()
            return result.rowcount

    async def count_user_events(self, user_id: int) -> int:
        async with self._session_factory() as session:
            result = await session.execute(
                select(func.count())
                .select_from(Event)
                .where(Event.user_id == user_id)
            )
            return result.scalar() or 0


# ---------------------------------------------------------------------------
# NoteRepository
# ---------------------------------------------------------------------------
class NoteRepository:
    """Repository for UserNote operations."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def upsert_note(
        self, user_id: int, title: str, content: str,
        labels: list[str] | None = None,
    ) -> UserNote:
        """Create or update a note. If labels is None, keep existing labels on update."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserNote).where(
                    UserNote.user_id == user_id, UserNote.title == title
                )
            )
            note = result.scalar_one_or_none()
            if note:
                note.content = content
                if labels is not None:
                    note.labels = labels
                # updated_at handled by PG trigger
            else:
                note = UserNote(
                    user_id=user_id, title=title, content=content,
                    labels=labels or [],
                )
                session.add(note)
            await session.commit()
            return note

    async def get_user_notes(self, user_id: int) -> list[UserNote]:
        """Get all notes for a user, ordered by updated_at desc."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserNote)
                .where(UserNote.user_id == user_id)
                .order_by(UserNote.updated_at.desc())
            )
            return list(result.scalars().all())

    async def get_note_by_title(
        self, user_id: int, title: str
    ) -> Optional[UserNote]:
        """Get a specific note by title.

        With CITEXT, the equality comparison is already case-insensitive.
        Falls back to case-insensitive substring match if exact match fails.
        """
        async with self._session_factory() as session:
            # Exact match (CITEXT makes this case-insensitive)
            result = await session.execute(
                select(UserNote).where(
                    UserNote.user_id == user_id, UserNote.title == title
                )
            )
            note = result.scalar_one_or_none()
            if note:
                return note

            # Substring fallback
            result = await session.execute(
                select(UserNote).where(
                    UserNote.user_id == user_id,
                    func.lower(UserNote.title).contains(title.lower()),
                )
            )
            return result.scalar_one_or_none()

    async def get_note_by_id(
        self, note_id: int, user_id: int
    ) -> Optional[UserNote]:
        """Get note by ID (scoped to user)."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserNote).where(
                    UserNote.id == note_id, UserNote.user_id == user_id
                )
            )
            return result.scalar_one_or_none()

    async def update_note_by_id(
        self, note_id: int, user_id: int,
        title: str | None = None, content: str | None = None,
        labels: list[str] | None = None,
    ) -> UserNote | None:
        """Update note fields by ID. Only non-None fields are changed."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserNote).where(
                    UserNote.id == note_id, UserNote.user_id == user_id
                )
            )
            note = result.scalar_one_or_none()
            if not note:
                return None
            if title is not None:
                note.title = title
            if content is not None:
                note.content = content
            if labels is not None:
                note.labels = labels
            await session.commit()
            return note

    async def delete_note(self, note_id: int, user_id: int) -> bool:
        """Delete a note by ID. Returns True if deleted."""
        async with self._session_factory() as session:
            result = await session.execute(
                delete(UserNote).where(
                    UserNote.id == note_id, UserNote.user_id == user_id
                )
            )
            await session.commit()
            return result.rowcount > 0

    async def count_user_notes(self, user_id: int) -> int:
        async with self._session_factory() as session:
            result = await session.execute(
                select(func.count()).select_from(UserNote).where(
                    UserNote.user_id == user_id
                )
            )
            return result.scalar_one()

    async def get_user_labels(self, user_id: int) -> list[str]:
        """Get all unique labels used by this user across all notes."""
        notes = await self.get_user_notes(user_id)
        labels = set()
        for n in notes:
            for label in (n.labels or []):
                labels.add(label)
        return sorted(labels)

    async def add_note_label(
        self, note_id: int, user_id: int, label: str
    ) -> UserNote | None:
        """Add a single label to a note. Returns None if note not found."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserNote).where(
                    UserNote.id == note_id, UserNote.user_id == user_id
                )
            )
            note = result.scalar_one_or_none()
            if not note:
                return None
            current = list(note.labels or [])
            if label not in current:
                current.append(label)
                note.labels = current
                await session.commit()
            return note

    async def remove_note_label(
        self, note_id: int, user_id: int, label: str
    ) -> UserNote | None:
        """Remove a single label from a note. Returns None if note not found."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserNote).where(
                    UserNote.id == note_id, UserNote.user_id == user_id
                )
            )
            note = result.scalar_one_or_none()
            if not note:
                return None
            current = list(note.labels or [])
            if label in current:
                current.remove(label)
                note.labels = current
                await session.commit()
            return note


# ---------------------------------------------------------------------------
# MessageHistoryRepository
# ---------------------------------------------------------------------------
class MessageHistoryRepository:
    """Repository for AgentMessageHistory -- stores pydantic-ai message history per user."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def get_history_json(self, user_id: int) -> str:
        """Get serialized message history JSON string.

        JSONB is returned as a Python object by asyncpg; we serialize back
        to string for compatibility with HistoryManager.
        """
        async with self._session_factory() as session:
            result = await session.execute(
                select(AgentMessageHistory).where(
                    AgentMessageHistory.user_id == user_id
                )
            )
            row = result.scalar_one_or_none()
            if not row:
                return "[]"
            # JSONB comes back as Python object, convert to string
            if isinstance(row.messages_json, str):
                return row.messages_json
            return json.dumps(row.messages_json, ensure_ascii=False)

    async def save_history_json(self, user_id: int, json_str: str) -> None:
        """Save serialized message history JSON string.

        Accepts a JSON string; converts to Python object for JSONB storage.
        """
        # Parse to Python object for JSONB column
        data = json.loads(json_str) if isinstance(json_str, str) else json_str

        async with self._session_factory() as session:
            result = await session.execute(
                select(AgentMessageHistory).where(
                    AgentMessageHistory.user_id == user_id
                )
            )
            row = result.scalar_one_or_none()
            if row:
                row.messages_json = data
                # updated_at handled by PG trigger
            else:
                row = AgentMessageHistory(
                    user_id=user_id, messages_json=data
                )
                session.add(row)
            await session.commit()

    async def clear_history(self, user_id: int) -> None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(AgentMessageHistory).where(
                    AgentMessageHistory.user_id == user_id
                )
            )
            row = result.scalar_one_or_none()
            if row:
                row.messages_json = []
                # updated_at handled by PG trigger
                await session.commit()


# ---------------------------------------------------------------------------
# NarrativeRepository
# ---------------------------------------------------------------------------
class NarrativeRepository:
    """Repository for UserNarrative -- rolling conversation summary."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def get_narrative(self, user_id: int) -> Optional[UserNarrative]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserNarrative).where(
                    UserNarrative.user_id == user_id
                )
            )
            return result.scalar_one_or_none()

    async def get_narrative_text(self, user_id: int) -> str:
        row = await self.get_narrative(user_id)
        return row.narrative_text if row else ""

    async def get_message_count_at_update(self, user_id: int) -> int:
        row = await self.get_narrative(user_id)
        return row.message_count_at_update if row else 0

    async def save_narrative(
        self, user_id: int, text: str, message_count: int
    ) -> None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserNarrative).where(
                    UserNarrative.user_id == user_id
                )
            )
            row = result.scalar_one_or_none()
            if row:
                row.narrative_text = text
                row.message_count_at_update = message_count
                # updated_at handled by PG trigger
            else:
                row = UserNarrative(
                    user_id=user_id,
                    narrative_text=text,
                    message_count_at_update=message_count,
                )
                session.add(row)
            await session.commit()


# ---------------------------------------------------------------------------
# EpisodeRepository
# ---------------------------------------------------------------------------
class EpisodeRepository:
    """Repository for UserEpisode -- time-stamped episodic memory."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]):
        self._session_factory = session_factory

    async def add_episodes(self, user_id: int, episodes: list) -> int:
        """Add multiple episodes. Each dict: {event_date: datetime, content: str}.
        Returns count of episodes added."""
        if not episodes:
            return 0
        async with self._session_factory() as session:
            for ep in episodes:
                row = UserEpisode(
                    user_id=user_id,
                    event_date=ep["event_date"],
                    content=ep["content"],
                )
                session.add(row)
            await session.commit()
        return len(episodes)

    async def get_recent_episodes(
        self, user_id: int, limit: int = 20
    ) -> list[UserEpisode]:
        """Get most recent episodes for prompt injection (chronological order)."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserEpisode)
                .where(UserEpisode.user_id == user_id)
                .order_by(UserEpisode.event_date.desc())
                .limit(limit)
            )
            episodes = list(result.scalars().all())
        return episodes[::-1]  # Reverse to chronological order

    async def get_old_episodes(
        self, user_id: int, older_than: datetime
    ) -> list[UserEpisode]:
        """Get episodes older than a date (for consolidation)."""
        async with self._session_factory() as session:
            result = await session.execute(
                select(UserEpisode)
                .where(
                    UserEpisode.user_id == user_id,
                    UserEpisode.event_date < older_than,
                )
                .order_by(UserEpisode.event_date)
            )
            return list(result.scalars().all())

    async def delete_episodes(self, episode_ids: list) -> int:
        """Delete episodes by ID (after consolidation)."""
        if not episode_ids:
            return 0
        async with self._session_factory() as session:
            result = await session.execute(
                delete(UserEpisode).where(UserEpisode.id.in_(episode_ids))
            )
            await session.commit()
            return result.rowcount

    async def count_user_episodes(self, user_id: int) -> int:
        async with self._session_factory() as session:
            result = await session.execute(
                select(func.count()).select_from(UserEpisode).where(
                    UserEpisode.user_id == user_id
                )
            )
            return result.scalar_one()
