# Design Doc: Memory Architecture (4-Layer Cognitive Model)

> **Status**: Draft
> **Date**: 2026-03-01
> **Related spec**: [docs/memory-architecture.md](memory-architecture.md)

---

## 1. Problem Statement

The bot currently has two memory layers: raw message history (Working Memory, ~100 messages window) and user facts (Semantic Memory). This creates several problems:

**Context loss on window eviction.** When the history window fills up, old messages are silently dropped. The agent loses awareness of topics discussed days or weeks ago — there is no summary of "what we've been talking about."

**Token waste from tool calls.** Every tool call (web search, weather, YouTube transcript) stores both the ToolCallPart and ToolReturnPart in the message history. A single `youtube_transcript` call can consume thousands of tokens that are irrelevant a few messages later. This wastes ~50% of the context window on stale tool data.

**No temporal context.** The bot has no concept of "last month the user was upset about X" or "two weeks ago they were excited about Y." Semantic Memory stores timeless facts but loses the *when* and the emotional/situational context.

**No automatic fact extraction.** Facts are only saved when the agent explicitly calls `remember_fact`. Many important insights from conversation are lost because the agent doesn't proactively memorize them during natural conversation flow.

If we do nothing, the bot remains a stateless assistant with a short memory window — it cannot build a genuine long-term relationship with the user.

---

## 2. Current Architecture Analysis

### Relevant Flow (as-is)

```
User message
    │
    ▼
AgentService.process_message()
    ├── history_manager.get_message_history(user_id) ──► load from DB/cache
    ├── agent.run(prompt, message_history=history)
    │       ├── @agent.instructions → build_system_prompt(user, memory_text)
    │       │                              └── injects <memory> section with Semantic facts
    │       └── tool calls (ToolCallPart + ToolReturnPart stored in messages)
    ├── history_manager.save_message_history(user_id, result.all_messages())
    │       └── windowing: trim to last HISTORY_MAX_MESSAGES
    └── conversation_repo.add_message() ──► backup to conversations table (clean text only)
```

### Key Files Involved

| File | Role | Relevance |
|------|------|-----------|
| `src/services/session_manager.py` | Message history management (cache + DB) | Tool cleaning, reflection trigger point |
| `src/services/agent_service.py` | Main orchestrator, `_generate_summary()` | Reflection service, existing summary pattern |
| `src/ai/prompts.py` | System prompt builder | Inject narrative + episodes into prompt |
| `src/ai/agent.py` | Agent factory, `@agent.instructions` | Wire new memory into dynamic instructions |
| `src/database/models.py` | ORM models | New tables: UserNarrative, UserEpisode |
| `src/database/repository.py` | Repository layer | New repos + migration SQL |
| `src/utils/config.py` | Config dataclass | New env vars for reflection/consolidation |
| `src/main.py` | DI wiring, startup | Wire new services and repos |
| `src/services/trigger_scheduler.py` | Background scheduler pattern | Consolidation scheduler follows same pattern |

### Relevant Code Patterns

**Summary generation pattern** — already exists in `agent_service.py:226-259`:

```python
# From src/services/agent_service.py:226-259
async def _generate_summary(self, user_id: int) -> Optional[str]:
    messages = self.conversation_repo.get_recent_messages(user_id, limit=SUMMARY_MESSAGES_LIMIT)
    # ... builds conversation text from clean user/assistant messages ...
    summary_agent = Agent(
        summary_model,
        model_settings={"temperature": 0.3, "extra_body": {"reasoning": {"enabled": False}}},
    )
    result = await summary_agent.run(prompt)
    return result.output
```

**System prompt injection** — `build_system_prompt()` in `prompts.py:130-173`:

```python
# From src/ai/prompts.py:162-167
if memory_text:
    parts.append(
        f"<memory>\n{memory_text}\n"
        "Use these facts naturally to personalize your response.\n</memory>"
    )
```

**Background loop pattern** — `TriggerScheduler._run_loop()` in `trigger_scheduler.py:65-75`:

```python
# From src/services/trigger_scheduler.py:65-75
async def _run_loop(self) -> None:
    while self._running:
        try:
            await self._check_and_fire()
        except Exception as e:
            logger.error(f"Scheduler loop error: {e}", exc_info=True)
        await asyncio.sleep(self.config.trigger_scheduler_interval_seconds)
```

**Message history windowing** — `HistoryManager.save_message_history()` in `session_manager.py:102-122`:

```python
# From src/services/session_manager.py:109-113
if len(messages) > max_messages:
    ideal_start = len(messages) - max_messages
    start = self._find_valid_start(messages, ideal_start)
    messages = messages[start:]
```

**Message structure** (from pydantic-ai source):
- `ModelRequest.parts`: `[UserPromptPart | ToolReturnPart | RetryPromptPart | SystemPromptPart]`
- `ModelResponse.parts`: `[TextPart | ToolCallPart | ThinkingPart | ...]`
- Tool pairs: `ModelResponse(ToolCallPart)` → `ModelRequest(ToolReturnPart)` — matched by `tool_call_id`

---

## 3. Proposed Solution

### Approach

Implement a 4-layer cognitive memory system with two background processes (Reflection and Consolidation), plus tool-part cleaning for Working Memory optimization.

**Layer 1 — Working Memory** (existing, enhanced): Clean ToolCallPart/ToolReturnPart pairs from old messages, keeping only TextParts from agent responses. This preserves conversational context while eliminating token-heavy tool data.

**Layer 2 — Narrative Memory** (new): A rolling summary of the conversation, regenerated every N messages. Injected into the system prompt so the agent retains awareness of discussion themes even after messages are evicted from Working Memory.

**Layer 3 — Episodic Memory** (new): Time-stamped records of significant events and moments from the user's life, extracted during Reflection. Provides temporal context ("last month you were excited about...").

**Layer 4 — Semantic Memory** (existing): Timeless facts. Enhanced by Consolidation — old episodes are distilled into facts automatically.

**Reflection** runs inline after every Nth message (piggybacks on `process_message`). **Consolidation** runs as a periodic background task.

### Concept Diagram

```
User Message
    │
    ▼
AgentService.process_message()
    │
    ├── agent.run(prompt, message_history)
    │       │
    │       └── @agent.instructions builds system prompt:
    │               <persona>
    │               <security>
    │               <instructions>
    │               <user_context>
    │               <narrative>  ◄── NEW: Narrative Memory
    │               <episodes>   ◄── NEW: Recent Episodic Memory
    │               <memory>         (existing Semantic Memory)
    │
    ├── save_message_history()
    │       └── _clean_tool_parts()  ◄── NEW: strip tool data from old messages
    │
    └── _maybe_run_reflection()  ◄── NEW: every N messages
            │
            ├── Generate Narrative  ──► user_narrative table (overwrite)
            └── Extract Episodes    ──► user_episodes table (append)

                        ┌─────────────────────────────────┐
                        │  Consolidation (background task) │
                        │  Runs every M days               │
                        │                                  │
                        │  old episodes ──► new facts      │
                        │  (>90 days)       (semantic)     │
                        │                                  │
                        │  Delete processed old episodes   │
                        └─────────────────────────────────┘
```

### Alternatives Considered

| Approach | Pros | Cons | Verdict |
|----------|------|------|---------|
| **Inline reflection + background consolidation** | Minimal latency for narrative updates; consolidation doesn't block user; single LLM call for narrative+episodes | Reflection adds ~2-3s after every Nth message | **Selected** — best balance of freshness and cost |
| **Fully background (both reflection + consolidation)** | Zero latency impact on user messages | Narrative could be stale for N messages; needs separate scheduler; more complex timing logic | Rejected — staleness defeats the purpose |
| **Agent-driven (tools for all memory types)** | Agent decides when to reflect; no background processes | Agent would need to call tools proactively every N messages; unreliable; burns main model tokens instead of cheap model | Rejected — unpredictable, expensive |

### Key Design Decisions

- **Reflection uses `conversations` table, not `agent_message_history`**: The conversations table has clean user/assistant text without tool call noise — perfect for summarization. Already used by `_generate_summary()`.
- **Reflection is inline (not background)**: Runs as a fire-and-forget `asyncio.create_task` after every Nth `process_message` call. This ensures narrative is fresh when the user next messages.
- **Consolidation reuses TriggerScheduler pattern**: Same `asyncio` background loop, separate DB session to avoid race conditions.
- **Tool cleaning threshold**: Clean tool parts from messages older than the most recent 20 messages. Recent tool context might still be relevant (e.g., "the weather you just showed me").
- **Episodes limit in prompt**: Inject only the most recent 20 episodes into the system prompt to control token usage. Older episodes remain in DB for consolidation.

---

## 4. Implementation Plan

### Step 1: Add DB models for Narrative and Episodic Memory

**File(s)**: `src/database/models.py` (MODIFY)

```python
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
```

`message_count_at_update` in `UserNarrative` tracks how many messages the user had when the narrative was last generated — this is how we know when to trigger the next reflection.

### Step 2: Add migrations

**File(s)**: `src/database/repository.py` (MODIFY) — add to `DatabaseManager.run_migrations()`

```python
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
```

### Step 3: Add repositories

**File(s)**: `src/database/repository.py` (MODIFY)

```python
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

    def add_episodes(self, user_id: int, episodes: list[dict]) -> int:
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

    def get_recent_episodes(self, user_id: int, limit: int = 20) -> list[UserEpisode]:
        """Get most recent episodes for prompt injection."""
        return (
            self.session.query(UserEpisode)
            .filter_by(user_id=user_id)
            .order_by(UserEpisode.event_date.desc())
            .limit(limit)
            .all()
        )[::-1]  # Reverse to chronological order

    def get_old_episodes(self, user_id: int, older_than: datetime) -> list[UserEpisode]:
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

    def delete_episodes(self, episode_ids: list[int]) -> int:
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
```

### Step 4: Add configuration variables

**File(s)**: `src/utils/config.py` (MODIFY)

Add to `Config` dataclass after existing memory settings:

```python
# Memory: Reflection settings (Narrative + Episodic memory generation)
memory_reflection_interval_messages: int = 80
memory_reflection_max_conversation_messages: int = 100
memory_episodic_max_in_prompt: int = 20

# Memory: Consolidation settings (Episodic → Semantic)
memory_consolidation_enabled: bool = True
memory_consolidation_interval_hours: int = 24  # Check frequency
memory_consolidation_episode_age_days: int = 90  # Episodes older than this get consolidated
```

Add to `Config.from_env()`:

```python
memory_reflection_interval_messages=int(os.getenv("MEMORY_REFLECTION_INTERVAL_MESSAGES", "80")),
memory_reflection_max_conversation_messages=int(os.getenv("MEMORY_REFLECTION_MAX_CONVERSATION_MESSAGES", "100")),
memory_episodic_max_in_prompt=int(os.getenv("MEMORY_EPISODIC_MAX_IN_PROMPT", "20")),
memory_consolidation_enabled=os.getenv("MEMORY_CONSOLIDATION_ENABLED", "true").lower() in ("true", "1", "yes"),
memory_consolidation_interval_hours=int(os.getenv("MEMORY_CONSOLIDATION_INTERVAL_HOURS", "24")),
memory_consolidation_episode_age_days=int(os.getenv("MEMORY_CONSOLIDATION_EPISODE_AGE_DAYS", "90")),
```

Add to `Config.validate()`:

```python
if self.memory_reflection_max_conversation_messages < self.memory_reflection_interval_messages:
    raise ValueError(
        "MEMORY_REFLECTION_MAX_CONVERSATION_MESSAGES must be >= MEMORY_REFLECTION_INTERVAL_MESSAGES "
        f"(got {self.memory_reflection_max_conversation_messages} < {self.memory_reflection_interval_messages})"
    )
```

### Step 5: Implement tool part cleaning in HistoryManager

**File(s)**: `src/services/session_manager.py` (MODIFY)

Add a static method to strip tool-related parts from old messages while preserving text:

```python
from pydantic_ai.messages import (
    ModelMessage, ModelMessagesTypeAdapter,
    ModelRequest, ModelResponse, UserPromptPart,
    ToolReturnPart, RetryPromptPart,
)
from pydantic_ai.messages import ToolCallPart, TextPart

# Number of recent messages to keep tool data in (the rest get cleaned)
TOOL_CLEAN_KEEP_RECENT = 20

@staticmethod
def _clean_tool_parts(messages: list[ModelMessage]) -> list[ModelMessage]:
    """Remove ToolCallPart/ToolReturnPart from old messages to save tokens.

    Keeps tool parts in the most recent TOOL_CLEAN_KEEP_RECENT messages.
    For older messages:
    - ModelResponse: remove ToolCallPart, keep TextPart/ThinkingPart
    - ModelRequest: remove ToolReturnPart/RetryPromptPart, keep UserPromptPart
    Drops messages that become empty after cleaning.
    """
    if len(messages) <= TOOL_CLEAN_KEEP_RECENT:
        return messages

    boundary = len(messages) - TOOL_CLEAN_KEEP_RECENT
    cleaned = []

    for i, msg in enumerate(messages):
        if i >= boundary:
            # Recent messages — keep as-is
            cleaned.append(msg)
            continue

        if isinstance(msg, ModelResponse):
            text_parts = [p for p in msg.parts if isinstance(p, TextPart) and p.content.strip()]
            if text_parts:
                # Create a new ModelResponse with only text parts
                cleaned_msg = ModelResponse(
                    parts=text_parts,
                    usage=msg.usage,
                    model_name=msg.model_name,
                    timestamp=msg.timestamp,
                )
                cleaned.append(cleaned_msg)
            # If no text parts remain, drop the message entirely

        elif isinstance(msg, ModelRequest):
            kept_parts = [
                p for p in msg.parts
                if isinstance(p, UserPromptPart)
            ]
            if kept_parts:
                cleaned_msg = ModelRequest(parts=kept_parts, instructions=msg.instructions)
                cleaned.append(cleaned_msg)
            # If no user prompt parts remain (pure tool return), drop it

        else:
            cleaned.append(msg)

    return cleaned
```

Call it in `save_message_history()` before windowing:

```python
def save_message_history(self, user_id: int, messages: list[ModelMessage]) -> None:
    # Clean tool parts from old messages first
    messages = self._clean_tool_parts(messages)

    # Then apply windowing
    max_messages = self.config.history_max_messages
    if len(messages) > max_messages:
        # ... existing windowing logic ...
```

### Step 6: Implement ReflectionService

**File(s)**: `src/services/reflection_service.py` (NEW)

This service generates Narrative Memory and extracts Episodic Memory from recent conversation.

```python
"""Reflection service — generates Narrative and Episodic memory from conversation."""

import json
from datetime import datetime
from typing import Optional

from pydantic_ai import Agent

from ..database.repository import (
    ConversationRepository, NarrativeRepository, EpisodeRepository,
    UserRepository,
)
from ..utils.config import Config
from ..utils.logger import get_logger

logger = get_logger(__name__)

REFLECTION_PROMPT = """\
You are analyzing a conversation between a user and an AI assistant.
Your task is to extract two things:

1. **Narrative**: A concise summary (3-5 sentences) of the current conversation context.
   Focus on: main topics discussed, the user's current mood/situation, ongoing threads,
   and any decisions or plans being made. Write in the same language as the conversation.

2. **Episodes**: Significant events, moments, or facts from the user's life mentioned
   in the conversation. Each episode should be a brief statement tied to a date.
   Only extract genuinely significant moments — not trivial exchanges.
   Write in the same language as the conversation.

Respond ONLY with valid JSON (no markdown fences) in this format:
{
  "narrative": "The conversation summary text...",
  "episodes": [
    {"date": "YYYY-MM-DD", "content": "Brief description of the significant event or moment"},
    ...
  ]
}

If there are no significant episodes to extract, return an empty episodes array.
Do not invent or fabricate events — only extract what is explicitly stated or clearly implied.

Conversation:
"""


class ReflectionService:
    """Generates Narrative Memory and extracts Episodic Memory via LLM reflection."""

    def __init__(
        self,
        config: Config,
        conversation_repo: ConversationRepository,
        narrative_repo: NarrativeRepository,
        episode_repo: EpisodeRepository,
        user_repo: UserRepository,
    ):
        self.config = config
        self.conversation_repo = conversation_repo
        self.narrative_repo = narrative_repo
        self.episode_repo = episode_repo
        self.user_repo = user_repo

    def _resolve_model(self) -> str:
        model = self.config.openrouter_summary_model or self.config.openrouter_model
        return f"openrouter:{model}"

    def should_reflect(self, user_id: int) -> bool:
        """Check if reflection is needed for this user based on message count."""
        user = self.user_repo.get_user(user_id)
        if not user:
            return False
        current_count = user.total_messages
        last_count = self.narrative_repo.get_message_count_at_update(user_id)
        return (current_count - last_count) >= self.config.memory_reflection_interval_messages

    async def run_reflection(self, user_id: int) -> bool:
        """Run reflection for a user. Returns True if successful."""
        user = self.user_repo.get_user(user_id)
        if not user:
            return False

        messages = self.conversation_repo.get_recent_messages(
            user_id, limit=self.config.memory_reflection_max_conversation_messages,
        )
        if not messages:
            return False

        # Build conversation text (messages come in desc order, reverse to chronological)
        conv_lines = []
        for msg in reversed(messages):
            role = "User" if msg.message_role == "user" else "Assistant"
            # Truncate very long messages
            content = msg.message_content[:800]
            conv_lines.append(f"{role}: {content}")
        conversation_text = "\n".join(conv_lines)

        prompt = f"{REFLECTION_PROMPT}{conversation_text}"

        try:
            model = self._resolve_model()
            reflection_agent = Agent(
                model,
                model_settings={
                    "temperature": 0.3,
                    "extra_body": {"reasoning": {"enabled": False}},
                },
            )
            result = await reflection_agent.run(prompt)
            raw = result.output.strip()

            # Parse JSON (strip markdown fences if model adds them)
            if raw.startswith("```"):
                raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
            data = json.loads(raw)

            # Save narrative
            narrative_text = data.get("narrative", "")
            if narrative_text:
                self.narrative_repo.save_narrative(
                    user_id, narrative_text, user.total_messages,
                )
                logger.info(
                    f"Reflection: saved narrative for user {user_id} "
                    f"({len(narrative_text)} chars, at msg #{user.total_messages})"
                )

            # Save episodes
            episodes_raw = data.get("episodes", [])
            if episodes_raw:
                episodes = []
                for ep in episodes_raw:
                    try:
                        event_date = datetime.strptime(ep["date"], "%Y-%m-%d")
                        episodes.append({
                            "event_date": event_date,
                            "content": ep["content"].strip(),
                        })
                    except (KeyError, ValueError) as e:
                        logger.warning(f"Skipping malformed episode: {ep} ({e})")
                if episodes:
                    count = self.episode_repo.add_episodes(user_id, episodes)
                    logger.info(f"Reflection: added {count} episodes for user {user_id}")

            return True

        except json.JSONDecodeError as e:
            logger.error(f"Reflection JSON parse failed for user {user_id}: {e}")
            # Still update the message count to avoid re-triggering on bad data
            self.narrative_repo.save_narrative(
                user_id,
                self.narrative_repo.get_narrative_text(user_id) or "",
                user.total_messages,
            )
            return False
        except Exception as e:
            logger.error(f"Reflection failed for user {user_id}: {e}", exc_info=True)
            return False
```

### Step 7: Inject Narrative + Episodic into system prompt

**File(s)**: `src/ai/prompts.py` (MODIFY) — update `build_system_prompt()` signature and body

```python
def build_system_prompt(
    user, memory_text: str, extra_context: str = None,
    persona_name: str = "marta",
    narrative_text: str = None,
    episodes: list = None,
) -> str:
    # ... existing code through user_context ...

    # 4. Narrative Memory
    if narrative_text:
        parts.append(
            f"<narrative>\n"
            f"Summary of your recent conversation with this user:\n"
            f"{narrative_text}\n"
            f"Use this context naturally — don't reference it explicitly.\n"
            f"</narrative>"
        )

    # 5. Episodic Memory
    if episodes:
        episode_lines = []
        for ep in episodes:
            date_str = ep.event_date.strftime("%d %b %Y") if hasattr(ep, 'event_date') else str(ep.get('date', ''))
            content = ep.content if hasattr(ep, 'content') else ep.get('content', '')
            episode_lines.append(f"- {date_str}: {content}")
        parts.append(
            f"<episodes>\n"
            f"Significant moments from this user's life (recent history):\n"
            + "\n".join(episode_lines) + "\n"
            f"Refer to these naturally when relevant — show that you remember.\n"
            f"</episodes>"
        )

    # 6. Semantic Memory (existing, unchanged)
    if memory_text:
        parts.append(
            f"<memory>\n{memory_text}\n"
            "Use these facts naturally to personalize your response.\n</memory>"
        )

    # 7. Extra context (existing, unchanged)
    if extra_context:
        parts.append(f"<extra_context>\n{extra_context}\n</extra_context>")

    return "\n\n".join(parts)
```

**File(s)**: `src/ai/agent.py` (MODIFY) — update `build_instructions` to fetch narrative + episodes

```python
@agent.instructions
def build_instructions(ctx: RunContext[BotDeps]) -> str:
    deps = ctx.deps
    deps.user_repo.session.expire_all()
    user = deps.user_repo.get_user(deps.user_id)
    persona_name = user.persona if user and user.persona else "marta"
    memory_text = deps.memory_repo.get_memory_text(deps.user_id)

    # Fetch Narrative Memory
    narrative_text = None
    if hasattr(deps, 'narrative_repo') and deps.narrative_repo:
        narrative_text = deps.narrative_repo.get_narrative_text(deps.user_id)

    # Fetch Episodic Memory (recent episodes)
    episodes = None
    if hasattr(deps, 'episode_repo') and deps.episode_repo:
        episodes = deps.episode_repo.get_recent_episodes(
            deps.user_id, limit=deps.config.memory_episodic_max_in_prompt,
        )

    prompt = build_system_prompt(
        user=user,
        memory_text=memory_text,
        persona_name=persona_name,
        narrative_text=narrative_text,
        episodes=episodes if episodes else None,
    )
    logger.trace("System prompt for user %s (persona=%s):\n%s",
                  deps.user_id, persona_name, prompt)
    return prompt
```

**File(s)**: `src/ai/deps.py` (MODIFY) — add new repos to BotDeps

```python
@dataclass
class BotDeps:
    # ... existing fields ...

    # New memory repos
    narrative_repo: Any = None
    episode_repo: Any = None
```

### Step 8: Trigger reflection from AgentService

**File(s)**: `src/services/agent_service.py` (MODIFY)

Add reflection triggering after message processing:

```python
class AgentService:
    def __init__(self, ...):
        # ... existing ...
        self._reflection_service = None  # Set from main.py

    async def process_message(self, ...):
        # ... existing processing code ...

        # After saving history and conversation, check if reflection is due
        if self._reflection_service and self._reflection_service.should_reflect(user_id):
            asyncio.create_task(self._run_reflection_safe(user_id))

        return { ... }

    async def _run_reflection_safe(self, user_id: int) -> None:
        """Run reflection as background task, catching all errors."""
        try:
            await self._reflection_service.run_reflection(user_id)
        except Exception as e:
            logger.error(f"Background reflection failed for user {user_id}: {e}", exc_info=True)
```

### Step 9: Implement ConsolidationService

**File(s)**: `src/services/consolidation_service.py` (NEW)

```python
"""Consolidation service — converts old Episodic Memory into Semantic Memory facts."""

import asyncio
import json
from datetime import datetime, timedelta
from typing import Optional

from pydantic_ai import Agent

from ..database.repository import (
    EpisodeRepository, UserMemoryRepository, UserRepository,
)
from ..utils.config import Config
from ..utils.logger import get_logger

logger = get_logger(__name__)

CONSOLIDATION_PROMPT = """\
You are analyzing a list of episodic memories (time-stamped events from a user's life).
Your task: extract any enduring facts or patterns that should be remembered permanently.

Rules:
- Only extract facts that are STILL likely to be true (enduring preferences, traits, relationships)
- Do NOT extract temporary states (was tired, was happy one day)
- Do NOT duplicate facts already in the existing memory
- Write each fact as a single "- " prefixed line
- Write in the same language as the episodes
- If no new enduring facts can be extracted, return an empty JSON array

Existing memory (do not duplicate these):
{existing_memory}

Episodes to analyze:
{episodes}

Respond ONLY with valid JSON (no markdown fences):
["- fact one", "- fact two", ...]
"""


class ConsolidationService:
    """Background service that consolidates old episodes into semantic facts."""

    def __init__(
        self,
        config: Config,
        episode_repo: EpisodeRepository,
        memory_repo: UserMemoryRepository,
        user_repo: UserRepository,
    ):
        self.config = config
        self.episode_repo = episode_repo
        self.memory_repo = memory_repo
        self.user_repo = user_repo
        self._task: Optional[asyncio.Task] = None
        self._running = False

    async def start(self) -> None:
        if not self.config.memory_consolidation_enabled:
            logger.info("ConsolidationService disabled")
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop())
        logger.info(
            "ConsolidationService started (interval=%dh, age_threshold=%dd)",
            self.config.memory_consolidation_interval_hours,
            self.config.memory_consolidation_episode_age_days,
        )

    async def stop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("ConsolidationService stopped")

    async def _run_loop(self) -> None:
        # Initial delay — don't consolidate immediately on startup
        await asyncio.sleep(60)
        while self._running:
            try:
                await self._consolidate_all_users()
            except Exception as e:
                logger.error(f"Consolidation loop error: {e}", exc_info=True)
            await asyncio.sleep(self.config.memory_consolidation_interval_hours * 3600)

    async def _consolidate_all_users(self) -> None:
        """Run consolidation for all users with old episodes."""
        users = self.user_repo.get_all_users(status_filter="approved")
        cutoff = datetime.utcnow() - timedelta(days=self.config.memory_consolidation_episode_age_days)

        for user in users:
            old_episodes = self.episode_repo.get_old_episodes(user.user_id, older_than=cutoff)
            if not old_episodes:
                continue
            try:
                await self._consolidate_user(user.user_id, old_episodes)
            except Exception as e:
                logger.error(
                    f"Consolidation failed for user {user.user_id}: {e}",
                    exc_info=True,
                )

    async def _consolidate_user(self, user_id: int, old_episodes: list) -> None:
        """Consolidate old episodes for one user."""
        existing_memory = self.memory_repo.get_memory_text(user_id)

        episodes_text = "\n".join(
            f"- {ep.event_date.strftime('%Y-%m-%d')}: {ep.content}"
            for ep in old_episodes
        )

        prompt = CONSOLIDATION_PROMPT.format(
            existing_memory=existing_memory or "(empty)",
            episodes=episodes_text,
        )

        try:
            model = self.config.openrouter_summary_model or self.config.openrouter_model
            consolidation_agent = Agent(
                f"openrouter:{model}",
                model_settings={
                    "temperature": 0.2,
                    "extra_body": {"reasoning": {"enabled": False}},
                },
            )
            result = await consolidation_agent.run(prompt)
            raw = result.output.strip()

            if raw.startswith("```"):
                raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
            new_facts = json.loads(raw)

            # Append new facts to semantic memory
            if new_facts:
                for fact in new_facts:
                    fact_text = fact.lstrip("- ").strip()
                    if fact_text:
                        self.memory_repo.append_to_memory(user_id, fact_text)
                logger.info(
                    f"Consolidation: added {len(new_facts)} facts for user {user_id} "
                    f"from {len(old_episodes)} episodes"
                )

            # Delete processed episodes
            episode_ids = [ep.id for ep in old_episodes]
            deleted = self.episode_repo.delete_episodes(episode_ids)
            logger.info(f"Consolidation: deleted {deleted} old episodes for user {user_id}")

        except json.JSONDecodeError as e:
            logger.error(f"Consolidation JSON parse failed for user {user_id}: {e}")
            # Still delete old episodes to avoid infinite retries
            episode_ids = [ep.id for ep in old_episodes]
            self.episode_repo.delete_episodes(episode_ids)
        except Exception as e:
            logger.error(f"Consolidation LLM failed for user {user_id}: {e}", exc_info=True)
```

### Step 10: Wire everything in main.py

**File(s)**: `src/main.py` (MODIFY)

Add imports and wiring in `TelegramAIBot.initialize()`:

```python
from .database.repository import NarrativeRepository, EpisodeRepository
from .services.reflection_service import ReflectionService

# In initialize(), after existing repo initialization:
narrative_repository = NarrativeRepository(self.session)
episode_repository = EpisodeRepository(self.session)

# Build reflection service
reflection_service = ReflectionService(
    config=self.config,
    conversation_repo=conversation_repository,
    narrative_repo=narrative_repository,
    episode_repo=episode_repository,
    user_repo=user_repository,
)
agent_service._reflection_service = reflection_service

# Wire narrative/episode repos into agent_service deps builder
agent_service._narrative_repo = narrative_repository
agent_service._episode_repo = episode_repository

# Create scheduler-session repos for consolidation
scheduler_narrative_repo = NarrativeRepository(self._scheduler_session)
scheduler_episode_repo = EpisodeRepository(self._scheduler_session)
```

Update `_build_deps` in `agent_service.py` to include new repos:

```python
def _build_deps(self, ...):
    return BotDeps(
        # ... existing fields ...
        narrative_repo=getattr(self, '_narrative_repo', None),
        episode_repo=getattr(self, '_episode_repo', None),
    )
```

Start consolidation in `TelegramAIBot.start()`:

```python
# After trigger scheduler start:
from .services.consolidation_service import ConsolidationService
self._consolidation_service = ConsolidationService(
    config=self.config,
    episode_repo=scheduler_episode_repo,
    memory_repo=scheduler_memory_repo,
    user_repo=scheduler_user_repo,
)
await self._consolidation_service.start()
```

Stop in `TelegramAIBot.shutdown()`:

```python
if hasattr(self, '_consolidation_service'):
    await self._consolidation_service.stop()
```

### Step 11: Update trigger_scheduler for narrative/episodes

**File(s)**: `src/services/trigger_scheduler.py` (MODIFY)

The trigger scheduler builds its own `build_system_prompt()` call. Update `_fire_agent_process` to include narrative + episodes:

```python
# In _fire_agent_process, after fetching memory_text:
narrative_text = self.narrative_repo.get_narrative_text(trigger.user_id) if hasattr(self, 'narrative_repo') else None
episodes = self.episode_repo.get_recent_episodes(trigger.user_id, limit=self.config.memory_episodic_max_in_prompt) if hasattr(self, 'episode_repo') else None

system_prompt = build_system_prompt(
    user, memory_text,
    extra_context=trigger_context,
    persona_name=persona_name,
    narrative_text=narrative_text,
    episodes=episodes if episodes else None,
)
```

The TriggerScheduler constructor needs the new repos — add `narrative_repo` and `episode_repo` parameters.

---

## 5. File Change Summary

| File | Change | Description |
|------|--------|-------------|
| `src/database/models.py` | **MODIFY** | Add `UserNarrative` and `UserEpisode` models |
| `src/database/repository.py` | **MODIFY** | Add `NarrativeRepository`, `EpisodeRepository`, migration SQL |
| `src/utils/config.py` | **MODIFY** | Add reflection/consolidation config vars |
| `src/ai/deps.py` | **MODIFY** | Add `narrative_repo`, `episode_repo` to BotDeps |
| `src/ai/prompts.py` | **MODIFY** | Add narrative/episodes params to `build_system_prompt()` |
| `src/ai/agent.py` | **MODIFY** | Fetch narrative/episodes in `build_instructions()` |
| `src/services/session_manager.py` | **MODIFY** | Add `_clean_tool_parts()`, call in `save_message_history()` |
| `src/services/agent_service.py` | **MODIFY** | Add reflection trigger after `process_message()` |
| `src/services/reflection_service.py` | **NEW** | Reflection: generates narrative + extracts episodes |
| `src/services/consolidation_service.py` | **NEW** | Consolidation: old episodes → semantic facts |
| `src/main.py` | **MODIFY** | Wire new repos, services, consolidation scheduler |
| `src/services/trigger_scheduler.py` | **MODIFY** | Pass narrative/episodes to system prompt |
| `.env.example` | **MODIFY** | Add new env vars |
| `docs/config.md` | **MODIFY** | Document new config vars |
| `docs/mcp-tools.md` | No change | No new tools added |

---

## 6. Configuration Changes

| Variable | Default | Description |
|----------|---------|-------------|
| `MEMORY_REFLECTION_INTERVAL_MESSAGES` | `80` | Run reflection every N user messages |
| `MEMORY_REFLECTION_MAX_CONVERSATION_MESSAGES` | `100` | How many conversation messages to feed into reflection prompt (must be >= interval) |
| `MEMORY_EPISODIC_MAX_IN_PROMPT` | `20` | Max episodes injected into system prompt |
| `MEMORY_CONSOLIDATION_ENABLED` | `true` | Enable/disable consolidation background task |
| `MEMORY_CONSOLIDATION_INTERVAL_HOURS` | `24` | How often to check for episodes to consolidate |
| `MEMORY_CONSOLIDATION_EPISODE_AGE_DAYS` | `90` | Episodes older than this are consolidated |

---

## 7. Edge Cases and Race Conditions

1. **Concurrent reflection + message processing**: Reflection runs as `asyncio.create_task` — it uses the `conversations` table (append-only) and writes to separate tables (`user_narrative`, `user_episodes`). No conflict with the main agent which reads/writes `agent_message_history`. Both use the same DB session from `main.py`, but SQLAlchemy with `autoflush=False` and sequential commits within each repo is safe for SQLite in a single-process asyncio app.

2. **Reflection JSON parse failure**: If the LLM returns malformed JSON, we still update `message_count_at_update` to avoid infinite retry loops. The narrative text is preserved as-is.

3. **Consolidation deleting episodes while prompt reads them**: Consolidation runs on its own DB session (like trigger_scheduler). Episode reads for prompt injection happen on the main session. Since SQLite serializes writes, the worst case is a brief inconsistency — an episode appears in the prompt but gets deleted by consolidation a moment later. This is harmless.

4. **Tool cleaning breaks message continuity**: The `_clean_tool_parts` method may drop entire ModelRequest/ModelResponse messages if they contained only tool parts. This could leave orphaned messages. The existing `_find_valid_start` logic handles this during windowing, ensuring history always starts at a valid `UserPromptPart` boundary.

5. **Memory limit overflow from consolidation**: Consolidation appends facts via `append_to_memory`. If the user is already at the 200-fact limit, new facts would exceed it. Mitigation: consolidation should check `count_memory_facts` before appending and skip if at limit, logging a warning.

6. **Empty conversation history**: If a user has zero messages in the conversations table (e.g., after /reset), reflection correctly returns `False` from `should_reflect()` (no messages to analyze) and the narrative remains unchanged.

---

## 8. Testing Plan

### Unit Tests
- [ ] `_clean_tool_parts()` with mixed messages: verify tool parts removed, text preserved
- [ ] `_clean_tool_parts()` with messages under threshold: no changes
- [ ] `_clean_tool_parts()` with tool-only messages: messages dropped entirely
- [ ] `NarrativeRepository.save_narrative()` and `get_narrative_text()` roundtrip
- [ ] `EpisodeRepository.add_episodes()` + `get_recent_episodes()` ordering
- [ ] `EpisodeRepository.get_old_episodes()` date filtering
- [ ] `EpisodeRepository.delete_episodes()` correctness
- [ ] `ReflectionService.should_reflect()` — returns True after N messages
- [ ] `build_system_prompt()` with narrative and episodes — verify sections present

### Integration Tests
- [ ] End-to-end reflection: send 20+ messages → verify narrative generated + episodes extracted
- [ ] End-to-end consolidation: create old episodes → run consolidation → verify facts added + episodes deleted
- [ ] Tool cleaning + windowing interaction: large history with tool calls → verify clean output

### Manual Testing
- [ ] Send 20+ messages to bot → check logs for "Reflection: saved narrative" message
- [ ] Verify narrative appears in system prompt (enable TRACE logging)
- [ ] Verify episodes appear in system prompt after extraction
- [ ] /reset → verify narrative is NOT cleared (it persists separately)
- [ ] Check token usage before/after tool cleaning (compare response times)

---

## 9. Risks and Mitigations

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| Reflection LLM returns bad JSON | Medium | Low | Parse error handling + message_count update to prevent loops |
| Reflection adds latency to every Nth message | Low | Medium | Fire-and-forget `asyncio.create_task` — no blocking |
| Consolidation extracts wrong facts | Low | Medium | Conservative prompt ("only enduring facts"); user can still use `/memory` to review |
| Token increase from narrative+episodes in prompt | Medium | Low | Narrative is ~100 tokens; 20 episodes ~300 tokens; total ~400 tokens — acceptable |
| SQLite write contention under heavy load | Low | Low | Single-user bot; consolidation uses separate session; no concurrent writes expected |
| Summary model unavailable | Low | Medium | Fallback to main model (existing pattern in `_resolve_summary_model`) |

---

## 10. Backward Compatibility

**Fully backward-compatible.** All changes are additive:

- New tables (`user_narrative`, `user_episodes`) are created via `CREATE TABLE IF NOT EXISTS` — no impact on existing data
- `build_system_prompt()` new parameters default to `None` — existing callers unchanged
- `BotDeps` new fields default to `None` — existing deps construction unchanged
- `_clean_tool_parts()` is applied on save — existing history is cleaned on next save, no migration needed
- All new config vars have sensible defaults — no `.env` changes required
- No existing API contracts change
- `/reset` continues to clear agent history; narrative and episodes persist (by design — they are independent memory layers)

---

## 11. Future Enhancements (Out of Scope)

- **Narrative-aware `/reset`**: Option to clear narrative + episodes on reset (currently they persist)
- **Episode categories**: Add a `category` column to episodes (emotions, interests, events, relationships) for richer querying
- **Reflection quality metrics**: Track how useful extracted episodes are (e.g., how often the agent references them)
- **Adaptive reflection interval**: Increase/decrease reflection frequency based on conversation intensity
- **Cross-user consolidation**: Identify common patterns across users (requires privacy consideration)
- **Episode deduplication**: Detect and merge duplicate episodes from overlapping reflection windows
- **User-visible memory commands**: `/narrative` to show current narrative, `/episodes` to show recent episodes
- **Memory usage dashboard**: Admin panel showing token savings from tool cleaning, episode counts, etc.
