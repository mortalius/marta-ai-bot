# Design Doc: User Notes System

> **Status**: Implemented
> **Date**: 2026-02-15
> **Related spec**: `docs/backlog/ideas/user-notes-system.md`

---

## 1. Problem Statement

Сейчас у пользователей есть только один тип персональных данных — **память** (`user_memory`), которая представляет собой автоматически накапливаемые факты о пользователе. Агент сам решает, что запомнить, и хранит это в формате `- fact per line`.

Пользователи не имеют возможности сохранять собственные **заметки** — структурированные тексты с заголовками, которые они явно создают, редактируют и удаляют. Например: списки покупок, идеи для проекта, ссылки для чтения, рабочие записки.

Без этой функции пользователи вынуждены:
- Просить бота "запомни это", что смешивает пользовательские заметки с фактами о пользователе
- Хранить заметки в других приложениях, теряя контекст разговора
- Повторно описывать ранее обсуждённые вещи

Заметки отличаются от памяти: они **явно создаются пользователем** (не агентом), имеют **заголовок** и **тело**, и пользователь ожидает **точного сохранения** текста без переработки агентом.

---

## 2. Current Architecture Analysis

### Relevant Flow (as-is)

```
User message → Telegram → handler.py → agent_service.py → ClaudeSDKClient
                                                              ↓
                                                         MCP tools:
                                                         - remember_fact → memory_repo → user_memory table
                                                         - get_memory   → memory_repo → user_memory table
                                                         - replace_memory → memory_repo → user_memory table
```

Заметки будут следовать тому же паттерну, что и триггеры: новая таблица + новый репозиторий + новые MCP tools.

### Key Files Involved

| File | Role | Relevance |
|------|------|-----------|
| `src/database/models.py` | ORM-модели (4 таблицы) | Новая модель `UserNote` |
| `src/database/repository.py` | Репозитории (4 класса) | Новый `NoteRepository` |
| `src/tools/mcp_tools.py` | MCP-инструменты, closure pattern | 3 новых tool: `save_note`, `get_notes`, `delete_note` |
| `src/services/session_manager.py` | Управление сессиями, `allowed_tools` | Добавить новые tools в whitelist |
| `src/bot/commands.py` | Telegram-команды | Новая команда `/notes` |
| `src/main.py` | DI wiring, регистрация handlers | Пробросить `note_repo`, зарегистрировать `/notes` |
| `src/ai/prompts.py` | System prompt | Добавить инструкции по использованию notes tools |

### Relevant Code Patterns

Closure pattern для MCP tools (из `src/tools/mcp_tools.py:26-36`):

```python
def create_bot_mcp_server(
    user_id: int,
    memory_repo: Any,
    trigger_repo: Any = None,
    ...
):
    """Called once per user session. Tools capture user_id via closure."""
```

Паттерн репозитория (из `src/database/repository.py:412-438`):

```python
class UserMemoryRepository(BaseRepository):
    def get_memory_text(self, user_id: int) -> str:
        memory = self.session.query(UserMemory).filter_by(user_id=user_id).first()
        return memory.memory_text if memory else ""

    def set_memory_text(self, user_id: int, text: str) -> None:
        memory = self.session.query(UserMemory).filter_by(user_id=user_id).first()
        if memory:
            memory.memory_text = text
        else:
            memory = UserMemory(user_id=user_id, memory_text=text)
            self.session.add(memory)
        self.session.commit()
```

Паттерн Telegram-команды (из `src/bot/commands.py:223-252`):

```python
async def triggers_command(self, update, context):
    if not update.message or not update.effective_user:
        return
    user_id = update.effective_user.id
    if not self._is_user_authorized(user_id):
        await update.message.reply_text("Доступ закрыт.")
        return
    # ... бизнес-логика ...
```

---

## 3. Proposed Solution

### Approach

Новая таблица `user_notes` с полями `id`, `user_id`, `title`, `content`, `created_at`, `updated_at`. Каждая заметка — отдельная строка с уникальным `id` (autoincrement). В отличие от `user_memory` (один текст на пользователя), заметки — множество записей.

Три MCP-инструмента дают агенту полный контроль:
- `save_note(title, content)` — создать или обновить заметку (upsert по title)
- `get_notes(title?)` — получить все заметки или одну по title
- `delete_note(note_id)` — удалить по ID

Команда `/notes` — быстрый просмотр списка заметок через Telegram.

### Concept Diagram

```
User: "сохрани заметку Покупки: молоко, хлеб, сыр"
          ↓
  Claude Agent → save_note(title="Покупки", content="молоко, хлеб, сыр")
          ↓
  NoteRepository.upsert_note(user_id, title, content) → user_notes table
          ↓
  Response: "Заметка «Покупки» сохранена ✅"

User: /notes
          ↓
  CommandHandler.notes_command() → NoteRepository.get_user_notes(user_id)
          ↓
  Response: "Твои заметки (3):\n#1 Покупки\n#2 Идеи для проекта\n#3 Ссылки"
```

### Alternatives Considered

| Approach | Pros | Cons | Verdict |
|----------|------|------|---------|
| DB table + MCP tools | Единый бэкап, поиск по SQL, контроль лимитов, поиск по title | Миграция БД | **Selected** — консистентно с остальной архитектурой |
| Файлы на диске | Лёгкое ручное редактирование, markdown-формат | Нет бэкапа в БД, нужна отдельная ФС-логика, сложнее поиск | Rejected — противоречит подходу "всё в SQLite" |
| Расширение user_memory | Без новых таблиц | Смешение автоматической памяти с явными заметками, нет структуры | Rejected — разная семантика, разные паттерны доступа |

### Key Design Decisions

- **Upsert по title**: `save_note` обновляет заметку если `title` уже существует для данного пользователя — это интуитивно для пользователей ("обнови мой список покупок")
- **Лимит 50 заметок на пользователя**: Предотвращает злоупотребление, достаточно для персонального использования
- **Заметки НЕ инжектируются в system prompt**: В отличие от memory, заметки читаются on-demand через `get_notes`. Это экономит контекст — у пользователя может быть много длинных заметок

---

## 4. Implementation Plan

### Step 1: ORM Model — `UserNote`
**File(s)**: `src/database/models.py` (MODIFY)

Добавить модель после `UserMemory`:

```python
class UserNote(Base):
    """Per-user personal notes. Created/managed explicitly by user via agent."""
    __tablename__ = "user_notes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id"), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    content = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    user = relationship("User", backref="notes")

    __table_args__ = (
        Index("idx_note_user_title", "user_id", "title", unique=True),
    )
```

Добавить импорт `UserNote` в `repository.py`:
```python
from .models import Base, User, Conversation, UserMemory, ScheduledTrigger, UserNote
```

### Step 2: Migration SQL
**File(s)**: `src/database/repository.py` (MODIFY)

Добавить в `DatabaseManager.run_migrations()` после блока с `scheduled_triggers`:

```python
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
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_note_user_title ON user_notes(user_id, title)"
    ))
    conn.commit()
```

### Step 3: NoteRepository
**File(s)**: `src/database/repository.py` (MODIFY)

Добавить после `TriggerRepository`:

```python
class NoteRepository(BaseRepository):
    """Repository for UserNote operations."""

    def upsert_note(self, user_id: int, title: str, content: str) -> UserNote:
        """Create or update a note by title (case-insensitive match)."""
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
        """Get a specific note by title."""
        return (
            self.session.query(UserNote)
            .filter(UserNote.user_id == user_id, UserNote.title == title)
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
```

### Step 4: Config — Note Limit
**File(s)**: `src/utils/config.py` (MODIFY)

Добавить поле в `Config` dataclass (после trigger settings):

```python
# Notes settings
note_max_per_user: int = 50
```

И в `from_env()`:

```python
note_max_per_user=int(os.getenv("NOTE_MAX_PER_USER", "50")),
```

### Step 5: MCP Tools — `save_note`, `get_notes`, `delete_note`
**File(s)**: `src/tools/mcp_tools.py` (MODIFY)

Добавить `note_repo` как параметр фабрики:

```python
def create_bot_mcp_server(
    user_id: int,
    memory_repo: Any,
    trigger_repo: Any = None,
    user_repo: Any = None,
    config: Any = None,
    note_repo: Any = None,       # ← NEW
    user_timezone: Optional[str] = None,
    tavily_api_key: Optional[str] = None,
    web_fetch_max_length: int = 5000,
):
```

Добавить 3 tool-функции (после trigger tools, перед `set_timezone`):

```python
# Note tools (always available if note_repo is provided)
if note_repo is not None:
    @tool(
        "save_note",
        "Save a personal note for the user. If a note with the same title already exists, "
        "it will be updated. Use this when the user asks to save, write down, or remember "
        "a note, list, or any structured text they want to keep.",
        {"title": str, "content": str},
    )
    async def save_note(args: dict[str, Any]) -> dict[str, Any]:
        title = args.get("title", "").strip()
        content = args.get("content", "").strip()
        if not title:
            return {"content": [{"type": "text", "text": "Title is required."}], "is_error": True}
        if not content:
            return {"content": [{"type": "text", "text": "Content is required."}], "is_error": True}
        if len(title) > 200:
            return {"content": [{"type": "text", "text": "Title too long (max 200 chars)."}], "is_error": True}
        # Check limit (only for new notes)
        existing = note_repo.get_note_by_title(user_id, title)
        if not existing and note_repo.count_user_notes(user_id) >= config.note_max_per_user:
            return {"content": [{"type": "text", "text":
                f"Note limit reached ({config.note_max_per_user}). Delete some notes first."}], "is_error": True}
        note = note_repo.upsert_note(user_id, title, content)
        action = "updated" if existing else "saved"
        logger.info(f"save_note for user {user_id}: title={title!r} ({action})")
        return {"content": [{"type": "text", "text":
            f"Note #{note.id} '{title}' {action}. Total notes: {note_repo.count_user_notes(user_id)}."}]}
    tools_list.append(save_note)

    @tool(
        "get_notes",
        "Get user's personal notes. If title is provided, returns that specific note's "
        "full content. If title is empty or omitted, returns a list of all note titles "
        "with IDs. Use this when the user asks to see, read, or find their notes.",
        {"title": str},
    )
    async def get_notes(args: dict[str, Any]) -> dict[str, Any]:
        title = args.get("title", "").strip()
        if title:
            note = note_repo.get_note_by_title(user_id, title)
            if not note:
                return {"content": [{"type": "text", "text": f"Note '{title}' not found."}]}
            return {"content": [{"type": "text", "text":
                f"Note #{note.id}: {note.title}\n\n{note.content}\n\n"
                f"(updated: {note.updated_at.strftime('%Y-%m-%d %H:%M')})"}]}
        else:
            notes = note_repo.get_user_notes(user_id)
            if not notes:
                return {"content": [{"type": "text", "text": "No notes saved yet."}]}
            lines = [f"Notes ({len(notes)}):"]
            for n in notes:
                preview = n.content[:80].replace("\n", " ")
                if len(n.content) > 80:
                    preview += "..."
                lines.append(f"#{n.id} {n.title} — {preview}")
            return {"content": [{"type": "text", "text": "\n".join(lines)}]}
    tools_list.append(get_notes)

    @tool(
        "delete_note",
        "Delete a user's personal note by its ID. Use when the user asks to remove or "
        "delete a specific note. Call get_notes first to find the note ID.",
        {"note_id": int},
    )
    async def delete_note(args: dict[str, Any]) -> dict[str, Any]:
        note_id = args.get("note_id")
        if not note_id:
            return {"content": [{"type": "text", "text": "note_id is required."}], "is_error": True}
        if note_repo.delete_note(note_id, user_id):
            logger.info(f"delete_note for user {user_id}: id={note_id}")
            return {"content": [{"type": "text", "text": f"Note #{note_id} deleted."}]}
        return {"content": [{"type": "text", "text": f"Note #{note_id} not found."}], "is_error": True}
    tools_list.append(delete_note)
```

Обновить `MCP_TOOL_NAMES`:

```python
MCP_TOOL_NAMES = [
    ...existing...
    "mcp__telegram-bot-tools__save_note",
    "mcp__telegram-bot-tools__get_notes",
    "mcp__telegram-bot-tools__delete_note",
]
```

### Step 6: Session Manager — whitelist new tools
**File(s)**: `src/services/session_manager.py` (MODIFY)

В `get_or_create_client()` добавить `note_repo` в вызов `create_bot_mcp_server`:

```python
mcp_server = create_bot_mcp_server(
    user_id=user_id,
    memory_repo=self.memory_repo,
    trigger_repo=self.trigger_repo,
    user_repo=self.user_repo,
    config=self.config,
    note_repo=self.note_repo,      # ← NEW
    user_timezone=user.timezone if user else None,
    tavily_api_key=self.config.tavily_api_key,
    web_fetch_max_length=self.config.web_fetch_max_length,
)
```

Добавить в `allowed_tools`:

```python
"mcp__telegram-bot-tools__save_note",
"mcp__telegram-bot-tools__get_notes",
"mcp__telegram-bot-tools__delete_note",
```

Добавить `note_repo` в `__init__`:

```python
def __init__(self, config, user_repo, memory_repo, trigger_repo=None, note_repo=None):
    ...
    self.note_repo = note_repo
```

### Step 7: Bot Command — `/notes`
**File(s)**: `src/bot/commands.py` (MODIFY)

Добавить `note_repo` в `CommandHandler.__init__`:

```python
def __init__(self, user_repository, memory_repo, conversation_repo, config,
             session_manager=None, trigger_repo=None, note_repo=None):
    ...
    self.note_repo = note_repo
```

Добавить метод `notes_command` после `triggers_command`:

```python
async def notes_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /notes command — list user's notes."""
    if not update.message or not update.effective_user:
        return
    user_id = update.effective_user.id
    if not self._is_user_authorized(user_id):
        await update.message.reply_text("Доступ закрыт.")
        return
    if not self.note_repo:
        await update.message.reply_text("Заметки не настроены.")
        return
    notes = self.note_repo.get_user_notes(user_id)
    if not notes:
        await update.message.reply_text(
            "Нет сохранённых заметок.\n\n"
            "Попроси меня сохранить заметку — например:\n"
            "«Сохрани заметку Покупки: молоко, хлеб, сыр»"
        )
        return
    lines = [f"<b>Твои заметки ({len(notes)}):</b>\n"]
    for n in notes:
        preview = n.content[:60].replace("\n", " ")
        if len(n.content) > 60:
            preview += "..."
        lines.append(f"#{n.id} <b>{n.title}</b> — {preview}")
    await update.message.reply_text("\n".join(lines), parse_mode="HTML")
```

Обновить `create_command_handler`:

```python
def create_command_handler(
    user_repository, memory_repo, conversation_repo, config,
    session_manager=None, trigger_repo=None, note_repo=None,
) -> CommandHandler:
    return CommandHandler(user_repository, memory_repo, conversation_repo,
                          config, session_manager, trigger_repo, note_repo)
```

### Step 8: System Prompt — добавить Notes instructions
**File(s)**: `src/ai/prompts.py` (MODIFY)

Добавить в секцию `Tool Usage:` в `CONVERSATION_SYSTEM_PROMPT`:

```
Notes:
- save_note — save a personal note with title and content (lists, ideas, links, etc.)
- get_notes — list all notes or read a specific one by title
- delete_note — delete a note by its ID (call get_notes first to find the ID)
- Notes are different from memory: notes are explicitly created by the user, memory is facts you observe
- Preserve the user's text exactly — do not rephrase or summarize the note content
```

### Step 9: DI Wiring — main.py
**File(s)**: `src/main.py` (MODIFY)

Добавить импорт:
```python
from .database.repository import (
    DatabaseManager, UserRepository, ConversationRepository,
    UserMemoryRepository, TriggerRepository, NoteRepository,
)
```

Создать репозиторий (после `trigger_repository`):
```python
note_repository = NoteRepository(self.session)
```

Пробросить в `SessionManager`:
```python
session_manager = SessionManager(
    config=self.config,
    user_repo=user_repository,
    memory_repo=memory_repository,
    trigger_repo=trigger_repository,
    note_repo=note_repository,
)
```

Пробросить в `create_command_handler`:
```python
command_handler = create_command_handler(
    ...existing params...,
    note_repo=note_repository,
)
```

Зарегистрировать команду:
```python
self.application.add_handler(
    CommandHandler("notes", command_handler.notes_command)
)
```

Добавить в bot commands menu:
```python
BotCommand("notes", "Мои заметки"),
```

### Step 10: Update /help text
**File(s)**: `src/bot/commands.py` (MODIFY)

В `help_command`, добавить в список умений:
```
"• Хранить персональные заметки (списки, идеи, ссылки)\n"
```

И в список команд:
```
"/notes — мои заметки\n"
```

---

## 5. File Change Summary

| File | Change | Description |
|------|--------|-------------|
| `src/database/models.py` | **MODIFY** | Добавить модель `UserNote` |
| `src/database/repository.py` | **MODIFY** | Добавить migration SQL + `NoteRepository` (6 методов) |
| `src/utils/config.py` | **MODIFY** | Добавить `note_max_per_user` |
| `src/tools/mcp_tools.py` | **MODIFY** | Добавить `note_repo` param, 3 tool-функции, обновить `MCP_TOOL_NAMES` |
| `src/services/session_manager.py` | **MODIFY** | Добавить `note_repo` в init и `allowed_tools` |
| `src/bot/commands.py` | **MODIFY** | Добавить `note_repo` param, `notes_command`, обновить `/help` |
| `src/main.py` | **MODIFY** | DI wiring: `NoteRepository`, пробросить в SessionManager + CommandHandler, зарегистрировать `/notes` |
| `src/ai/prompts.py` | **MODIFY** | Добавить Notes секцию в system prompt |

---

## 6. Configuration Changes

| Variable | Default | Description |
|----------|---------|-------------|
| `NOTE_MAX_PER_USER` | `50` | Максимум заметок на пользователя |

---

## 7. Edge Cases and Race Conditions

1. **Дублирование title**: Upsert по `(user_id, title)` — unique index гарантирует одну заметку с данным title на пользователя. При повторном `save_note` с тем же title — обновление, не ошибка.
2. **Длинный контент**: Тип `Text` в SQLite не имеет ограничений. Практически ограничено контекстом агента (~100K символов). Нет смысла ставить лимит на уровне DB.
3. **Concurrent access**: Та же модель, что и для `user_memory` — один DB session на поток, SQLAlchemy commit() с rollback on error. Notes не используются из scheduler, поэтому конфликта сессий нет.
4. **Удаление пользователя**: `ForeignKey("users.user_id")` + `relationship("User", backref="notes")` — при `delete_user()` заметки каскадно удалятся (нужно проверить, что User cascade настроен). Пока cascade не настроен явно, стоит добавить `cascade="all, delete-orphan"` на relationship.
5. **Title collision case sensitivity**: SQLite по умолчанию case-sensitive для `=`. Можно принять как есть (title = точное совпадение). Пользователю не нужно два разных case-варианта одного title.

---

## 8. Testing Plan

### Unit Tests
- [ ] `NoteRepository.upsert_note()` создаёт новую заметку
- [ ] `NoteRepository.upsert_note()` обновляет существующую заметку с тем же title
- [ ] `NoteRepository.get_user_notes()` возвращает заметки в порядке updated_at desc
- [ ] `NoteRepository.get_note_by_title()` возвращает None для несуществующего title
- [ ] `NoteRepository.delete_note()` возвращает True/False
- [ ] `NoteRepository.count_user_notes()` считает правильно
- [ ] `save_note` tool возвращает ошибку при превышении лимита

### Integration Tests
- [ ] Полный цикл: save → get (list) → get (by title) → delete → verify empty
- [ ] Upsert: save + save с тем же title → одна заметка, обновлённый content

### Manual Testing
- [ ] Написать боту "сохрани заметку Покупки: молоко, хлеб, сыр" → проверить ответ
- [ ] Написать "покажи мои заметки" → агент вызывает get_notes
- [ ] Написать "удали заметку Покупки" → агент вызывает get_notes + delete_note
- [ ] Команда `/notes` → показывает список
- [ ] Команда `/notes` при 0 заметок → показывает hint

---

## 9. Risks and Mitigations

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| Агент путает notes и memory | Medium | Low | Чёткое разделение в system prompt: notes = явные заметки пользователя, memory = наблюдаемые факты |
| Пользователь сохраняет очень большие заметки | Low | Low | Text-тип не имеет жёсткого лимита, но содержимое ограничено контекстом агента |
| Title collision (разный регистр) | Low | Low | Принимаем case-sensitive; при необходимости — COLLATE NOCASE в будущем |
| Migration fail на существующей БД | Low | Medium | `CREATE TABLE IF NOT EXISTS` + `CREATE UNIQUE INDEX IF NOT EXISTS` — идемпотентно |

---

## 10. Backward Compatibility

Полностью обратно совместимо:
- Новая таблица `user_notes` создаётся через `CREATE TABLE IF NOT EXISTS`
- Новые MCP tools добавляются в `tools_list` только если `note_repo is not None` (всегда True в production, но безопасно)
- `note_repo=None` — дефолт во всех `__init__`, существующий код продолжит работать
- Конфигурация: `NOTE_MAX_PER_USER` имеет default `50`, env var опционален
- Никакие существующие API, команды или поведение не меняются

---

## 11. Future Enhancements (Out of Scope)

- **Поиск по содержимому заметок**: `search_notes(query)` с SQL LIKE или FTS5
- **Теги/категории**: Колонка `tags` для группировки заметок
- **Шаринг заметок**: Передача заметки другому пользователю бота
- **Экспорт**: Выгрузка всех заметок в markdown-файл
- **Версионирование**: История изменений заметки (отдельная таблица `note_versions`)
- **Инжект в prompt**: Опционально подключать определённые заметки к контексту разговора

---

## 12. Brainstorm Insights

> Analyzed by 4-agent brainstorm team on 2026-02-15

### Critical

- **[Security]** **TOCTOU race in `save_note` limit check**: The pattern `check count → insert` is not atomic. Two concurrent requests could both pass the limit check and exceed the 50-note cap. Fix: use a DB-level constraint or `INSERT ... WHERE (SELECT COUNT(*) ...) < limit` pattern, or accept the minor overshoot since it's not a security-critical limit.
- **[Security]** **Missing cascade delete on User→Notes relationship**: Design acknowledges `cascade="all, delete-orphan"` is needed but doesn't include it in Step 1 model code. Without it, deleting a user leaves orphaned notes. Must add `cascade="all, delete-orphan"` to the relationship or handle cleanup in `delete_user()`.
- **[Architect]** **`NoteRepository.upsert_note()` title match is case-sensitive but claimed case-insensitive in docstring**: The code uses `UserNote.title == title` (case-sensitive in SQLite by default), but the docstring says "case-insensitive match". Either fix the docstring or add `func.lower()` comparison.

### Important

- **[Security]** **No content size validation**: While SQLite Text has no limit, an extremely large note content (e.g., 10MB) could cause memory issues when the agent reads it. Add a reasonable limit (e.g., 50KB) in `save_note` tool validation.
- **[Architect]** **`save_note` calls `count_user_notes()` on every save even for updates**: For upsert of existing notes, the count check is unnecessary (note already exists). The current flow: `get_note_by_title` → `count_user_notes` → `upsert_note` = 3 DB queries. Optimize: check if existing first, skip count if updating.
- **[Architect]** **Blocking synchronous DB calls in async MCP tools**: `NoteRepository` methods are synchronous (like existing memory/trigger repos), called from `async def` tools. This is consistent with the existing codebase pattern, but worth documenting as a known limitation. Consider `asyncio.to_thread()` wrapper if DB operations become slow with many notes.
- **[UX]** **`delete_note` requires ID but user thinks in titles**: Users will say "delete my Shopping note", but the tool requires `note_id`. The design expects the agent to call `get_notes` first to find the ID. Add a `delete_note_by_title(title)` option or let `delete_note` accept either ID or title to reduce round-trips.
- **[Critic]** **`get_notes` tool with optional `title` parameter is overloaded**: It serves two different purposes (list all vs. get one). Consider: is this confusing for the LLM? In practice, Claude handles optional params well, but the tool description must be very clear about the two modes.
- **[UX]** **No `edit_note` or `update_note` tool name**: While `save_note` handles upsert, users may say "edit my note" and the agent needs to know that `save_note` is the right tool. The system prompt instructions should explicitly mention this aliasing.
- **[Security]** **HTML injection in `/notes` command output**: The `notes_command` uses `parse_mode="HTML"` and inserts `n.title` directly into HTML. A title containing `<script>` or HTML tags could break formatting. Use `html.escape()` on title and preview content.

### Nice-to-have

- **[UX]** **`/notes` command could support `/notes <title>` syntax**: Like how some bots allow `/command arg`. Would let users quickly view a specific note without going through the agent.
- **[Critic]** **`NOTE_MAX_PER_USER` env var is probably YAGNI**: Default 50 is fine for everyone. Making it configurable via env var adds a knob nobody will turn. Could just be a constant in the code.
- **[Architect]** **Migration numbering**: The design doesn't mention a migration file number. Following the pattern of `migrations/006_add_triggers_and_timezone.py`, this should be `007_add_user_notes.py`.
- **[UX]** **Empty note title/content error messages are in English**: The bot speaks Russian to users. Tool error messages like "Title is required" should be translated, or the system prompt should instruct the agent to translate tool errors.
- **[Critic]** **`updated_at` auto-update via `onupdate`**: SQLAlchemy's `onupdate` works with ORM but not with raw SQL or bulk operations. Since we only use ORM here, it's fine, but the manual `note.updated_at = datetime.utcnow()` in `upsert_note` is redundant — `onupdate` handles it automatically. Pick one approach.
- **[Architect]** **Consider adding `__repr__` to `UserNote` model**: Other models may have it for debugging. Helps in logs.

### Conflicting Views

- **Title case sensitivity**: [Architect] suggests adding `COLLATE NOCASE` to the unique index for better UX (users shouldn't need exact case). [Critic] says keep it simple — case-sensitive is fine, users won't create "Покупки" and "покупки" separately. **Recommendation**: Add `COLLATE NOCASE` — it's a one-line change with zero cost and prevents user confusion.
- **Complexity level**: [Critic] argues this could be simpler (e.g., skip `NoteRepository`, use inline queries), while [Architect] values consistency with existing patterns (TriggerRepository, UserMemoryRepository). **Recommendation**: Keep the repository pattern — consistency with codebase matters more than saving 30 lines.
- **Content size limit**: [Security] recommends 50KB max. [Critic] says no limit needed for MVP since it's bounded by agent context anyway. **Recommendation**: Add a 50KB limit — it's one `if` statement and prevents a real (if unlikely) resource issue.

### Recommended Next Steps

1. **Fix cascade delete** — add `cascade="all, delete-orphan"` to the User→Notes relationship in the model
2. **Fix HTML escaping** in `/notes` command output (use `html.escape()`)
3. **Add content size validation** (50KB limit in `save_note`)
4. **Fix docstring** — remove "case-insensitive" claim or implement it
5. **Optimize save_note** — skip count query when updating existing note
6. **Consider `COLLATE NOCASE`** on the unique index for better UX
7. **Add explicit system prompt guidance** that `save_note` is also used for editing/updating notes
