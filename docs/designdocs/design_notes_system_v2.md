# Design Doc: Notes System v2 (Labels + Prompt Injection + Deep Links)

> **Status**: Implemented
> **Date**: 2026-03-04
> **Related spec**: [docs/backlog/ideas/notes-system.md](../backlog/ideas/notes-system.md)

---

## 1. Problem Statement

Текущая система заметок — пассивное хранилище. Бот не видит заметки в контексте разговора: чтобы узнать что в заметках, он должен вызвать `get_notes` + `get_note`. Это значит:

- **Бот не может проактивно упоминать заметки** — он не знает об их существовании, пока пользователь не попросит. Сценарий "бот-подсказчик" (видит релевантную заметку и упоминает) невозможен.
- **Нет организации** — заметки не имеют лейблов/тегов, при 20+ заметках навигация затруднена.
- **Нет создания в мини-аппе** — заметки можно создать только через бота, а редактировать/удалять можно в webapp. Несимметрично.
- **Лимиты слишком щедрые** — 50KB на заметку и 200 символов на заголовок избыточны, это не Notion.
- **Нет deep link** — бот не может дать ссылку на конкретную заметку в мини-аппе.
- **Удаление без подтверждения** — бот может удалить заметку без явного согласия пользователя (только промпт-инструкция).

Цель: превратить заметки в живую систему, где бот видит каталог заметок в промпте (заголовки + лейблы), может подтягивать нужные по контексту, давать ссылки на заметки, а удаление требует подтверждения через inline-кнопки.

---

## 2. Current Architecture Analysis

### Relevant Flow (as-is)

```
User message
  → handlers.py → agent_service.py
    → build_system_prompt(user, memory_text, narrative_text, episodes)
      → <persona> + <security> + <instructions> + <user> + <narrative> + <episodes> + <memory>
      → ❌ NO notes catalog injected
    → agent.run(message, deps=BotDeps(note_repo=...))
      → agent calls get_notes tool → gets list of titles
      → agent calls get_note/show_note → reads/shows full content
```

### Key Files Involved

| File | Role | Relevance |
|------|------|-----------|
| `src/database/models.py:267-296` | `UserNote` ORM model | Add `labels` JSONB column |
| `src/database/schema.sql:85-96` | DDL for `user_notes` | Add `labels` column, update constraints |
| `src/database/repository.py:619-716` | `NoteRepository` | Add label CRUD, update queries |
| `src/tools/mcp_tools.py:487-596` | 5 note tools | Rename, add label tools, add deep link tool |
| `src/ai/prompts.py:129-137,140-209` | System prompt builder | Add notes catalog injection |
| `src/services/agent_service.py` | Orchestrator | Fetch notes for prompt injection |
| `src/services/approval_manager.py` | Tool approval via inline buttons | Wire `delete_note` approval |
| `src/webapp/routes.py:258-338` | Webapp API | Add labels to endpoints, POST endpoint |
| `src/webapp/templates/webapp.html` | Mini App UI | Labels on cards, filter, create, deep link support |
| `src/bot/commands.py:279-308` | `/notes` command | Show labels in listing |
| `src/utils/config.py:80-81` | Config | New limit constants |

### Relevant Code Patterns

**Prompt injection** (аналог — episodes, `src/ai/prompts.py:183-196`):

```python
# From src/ai/prompts.py:183-196
if episodes:
    episode_lines = []
    for ep in episodes:
        date_str = ep.created_at.strftime("%Y-%m-%d")
        episode_lines.append(f"- {date_str}: {ep.content}")
    episodes_block = "\n".join(episode_lines)
    parts.append(
        f"<episodes>\n"
        f"Key moments and events you remember about this person:\n"
        f"{episodes_block}\n"
        f"</episodes>"
    )
```

**Tool approval pattern** (`src/tools/mcp_tools.py:77-97`, `src/tools/mcp_tools.py:638-643`):

```python
# Helper — blocks tool until user taps inline button or timeout
async def _require_approval(ctx: RunContext[BotDeps], tool_name: str, description: str) -> None:
    approval_list = ctx.deps.config.tools_require_approval
    if not approval_list or tool_name not in approval_list:
        return
    am = ctx.deps.approval_manager
    if not am or not ctx.deps.bot or not ctx.deps.chat_id:
        return
    approved = await am.request_approval(ctx.deps.bot, ctx.deps.chat_id, description)
    if not approved:
        raise UserDeniedError(description)

# Usage in set_persona:
try:
    await _require_approval(ctx, "set_persona", f"смена персоны на «{display}»")
except UserDeniedError:
    return f"User denied persona change to '{display}'. Persona was not changed."
```

**Текущая модель UserNote** (`src/database/models.py:267-296`):

```python
class UserNote(Base):
    __tablename__ = "user_notes"
    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    title = Column(CITEXT, nullable=False)
    content = Column(Text, nullable=False, default="")
    created_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=func.now())
    updated_at = Column(TIMESTAMP(timezone=True), nullable=False, server_default=func.now())
```

---

## 3. Proposed Solution

### Approach

1. **Labels**: JSONB массив строк в колонке `user_notes.labels`. Валидация лимитов в application layer.
2. **Prompt injection**: Заголовки + лейблы инжектятся в `<notes-catalog>` секцию системного промпта.
3. **Tool changes**: `save_note` → `add_note` (переименование); `set_note_labels` → два гранулярных тула `add_note_label` + `delete_note_label`; новый `generate_note_link` для deep link в мини-апп.
4. **Approval**: `delete_note` интегрируется с `approval_manager` — inline-кнопки подтверждения.
5. **show_note**: Оставить — удобен для быстрого просмотра в чате.
6. **Webapp**: Создание заметок, лейблы на карточках, фильтр, deep link поддержка через `startapp`.

### Concept Diagram

```
System Prompt (build_system_prompt)
  ├── <persona>
  ├── <security>
  ├── <instructions>    ← содержит <notes> с инструкциями по тулам
  ├── <user>
  ├── <narrative>
  ├── <episodes>
  ├── <memory>
  └── <notes-catalog>   ← NEW: "#1 Покупки [дом, еда]"
                                "#2 Идеи для проекта [работа]"

Tools (8 total):
  ├── add_note(title, content, labels?)     ← renamed from save_note
  ├── get_notes()                           ← shows labels
  ├── get_note(title)                       ← unchanged
  ├── show_note(title)                      ← kept
  ├── delete_note(note_id)                  ← + approval_manager
  ├── add_note_label(note_id, label)        ← NEW granular
  ├── delete_note_label(note_id, label)     ← NEW granular
  └── generate_note_link(note_id)           ← NEW deep link

Deep link flow:
  Bot → generate_note_link(42) → inline button "Открыть заметку"
    → t.me/bot?startapp=note_42
    → webapp reads tg.initDataUnsafe.start_param
    → switchTab('notes') → openNote(42)
```

### Alternatives Considered

| Approach | Pros | Cons | Verdict |
|----------|------|------|---------|
| JSONB labels в user_notes | Простота, 1 таблица, атомарные операции | Нет FK, нет нормализации лейблов | **Selected** — при ≤50 заметок нормализация избыточна |
| Отдельные таблицы labels + note_labels | Нормализованная структура, GIN-индекс | 2 новых таблицы, JOIN-запросы, сложнее | Rejected — overengineering для масштаба |
| `set_note_labels` (atomic replace) | 1 тул, проще | Бот должен знать текущие лейблы | Rejected — `add`+`delete` удобнее для бота |
| Промпт-инструкция для delete | Нет кода | Ненадёжно — бот может проигнорировать | Rejected — approval_manager даёт гарантию |

### Key Design Decisions

- **`save_note` → `add_note`**: Яснее семантика — "добавь заметку", не "сохрани"
- **`add_note_label` + `delete_note_label` вместо `set_note_labels`**: Бот не должен знать полный список лейблов чтобы добавить один
- **`delete_note` через approval_manager**: Техническая блокировка — бот физически не может удалить без нажатия inline-кнопки
- **`generate_note_link`**: Deep link через Telegram `startapp` параметр — бот отправляет inline-кнопку, при нажатии мини-апп открывается на конкретной заметке
- **`show_note` сохранён**: Удобен для быстрого просмотра в чате без перехода в мини-апп
- **JSONB для лейблов**: Массив строк в колонке, валидация в application layer
- **Каталог в промпте = только заголовки + лейблы**: Полный текст подтягивается по запросу через тулы

---

## 4. Implementation Plan

### Step 1: Database — Add `labels` Column

**File(s)**: `src/database/models.py` (MODIFY), `src/database/schema.sql` (MODIFY), `src/database/migrations/` (NEW migration)

Добавить `labels JSONB DEFAULT '[]'` к таблице `user_notes`.

**Migration SQL** (`src/database/migrations/add_note_labels.sql`):

```sql
ALTER TABLE user_notes ADD COLUMN labels JSONB NOT NULL DEFAULT '[]';
```

**Model update** (`src/database/models.py`):

```python
class UserNote(Base):
    __tablename__ = "user_notes"
    # ... existing columns ...
    labels = Column(JSONB, nullable=False, server_default="'[]'")
```

**Schema DDL update** (`src/database/schema.sql`):

```sql
CREATE TABLE user_notes (
    id          SERIAL PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    title       CITEXT NOT NULL,
    content     TEXT NOT NULL DEFAULT '',
    labels      JSONB NOT NULL DEFAULT '[]',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

---

### Step 2: Repository — Label-Aware Methods

**File(s)**: `src/database/repository.py` (MODIFY)

Обновить `NoteRepository`:

```python
async def upsert_note(
    self, user_id: int, title: str, content: str, labels: list[str] | None = None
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
        else:
            note = UserNote(
                user_id=user_id, title=title, content=content,
                labels=labels or []
            )
            session.add(note)
        await session.commit()
        return note

async def get_user_labels(self, user_id: int) -> list[str]:
    """Get all unique labels used by this user across all notes."""
    notes = await self.get_user_notes(user_id)
    labels = set()
    for n in notes:
        for label in (n.labels or []):
            labels.add(label)
    return sorted(labels)

async def add_note_label(self, note_id: int, user_id: int, label: str) -> UserNote | None:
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

async def remove_note_label(self, note_id: int, user_id: int, label: str) -> UserNote | None:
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
```

---

### Step 3: Config — Update Limits

**File(s)**: `src/utils/config.py` (MODIFY)

```python
# Notes settings
note_max_per_user: int = 50
note_max_content_length: int = 2000      # NEW (was hardcoded 50000 in tool)
note_max_title_length: int = 100         # NEW (was hardcoded 200 in tool)
note_max_labels_per_note: int = 5        # NEW
note_max_labels_per_user: int = 20       # NEW
```

Парсинг в `Config.from_env()`:

```python
note_max_content_length=int(os.getenv("NOTE_MAX_CONTENT_LENGTH", "2000")),
note_max_title_length=int(os.getenv("NOTE_MAX_TITLE_LENGTH", "100")),
note_max_labels_per_note=int(os.getenv("NOTE_MAX_LABELS_PER_NOTE", "5")),
note_max_labels_per_user=int(os.getenv("NOTE_MAX_LABELS_PER_USER", "20")),
```

Добавить `"delete_note"` в default `TOOLS_REQUIRE_APPROVAL` если он настраивается, или задокументировать что нужно добавить в env:

```
TOOLS_REQUIRE_APPROVAL=set_persona,delete_note
```

---

### Step 4: Tools — Rename, Add Label Tools, Deep Link, Approval

**File(s)**: `src/tools/mcp_tools.py` (MODIFY)

#### Rename `save_note` → `add_note`

```python
@agent.tool
async def add_note(ctx: RunContext[BotDeps], title: str, content: str, labels: list[str] | None = None) -> str:
    """Create or update a personal note. If a note with the same title exists, it will be updated.
    Use when the user asks to save, write down, or remember a note, list, or any structured text.

    Args:
        title: Note title (max 100 chars).
        content: Note content (max 2000 chars).
        labels: Optional list of labels (max 5). Prefer reusing user's existing labels.
    """
    cfg = ctx.deps.config
    title = title.strip()
    content = content.strip()
    if not title:
        raise ModelRetry("Title is required.")
    if not content:
        raise ModelRetry("Content is required.")
    if len(title) > cfg.note_max_title_length:
        raise ModelRetry(f"Title too long (max {cfg.note_max_title_length} chars, now {len(title)}).")
    if len(content) > cfg.note_max_content_length:
        raise ModelRetry(f"Content too long (max {cfg.note_max_content_length} chars, now {len(content)}).")

    note_repo = ctx.deps.note_repo
    user_id = ctx.deps.user_id

    # Validate labels
    if labels is not None:
        labels = [l.strip().lower() for l in labels if l.strip()]
        labels = list(dict.fromkeys(labels))  # deduplicate preserving order
        if len(labels) > cfg.note_max_labels_per_note:
            raise ModelRetry(f"Too many labels (max {cfg.note_max_labels_per_note}).")
        existing_labels = await note_repo.get_user_labels(user_id)
        new_labels = [l for l in labels if l not in existing_labels]
        if len(existing_labels) + len(new_labels) > cfg.note_max_labels_per_user:
            raise ModelRetry(
                f"Label limit reached ({cfg.note_max_labels_per_user} unique labels). "
                f"Existing labels: {', '.join(existing_labels)}"
            )

    existing = await note_repo.get_note_by_title(user_id, title)
    if not existing and await note_repo.count_user_notes(user_id) >= cfg.note_max_per_user:
        raise ModelRetry(f"Note limit reached ({cfg.note_max_per_user}). Delete some notes first.")

    note = await note_repo.upsert_note(user_id, title, content, labels)
    action = "updated" if existing else "created"
    label_info = f" Labels: {', '.join(note.labels)}" if note.labels else ""
    return f"Note #{note.id} '{title}' {action}.{label_info}"
```

#### Update `get_notes` — show labels

```python
@agent.tool
async def get_notes(ctx: RunContext[BotDeps]) -> str:
    """Get the list of all user's note titles with IDs and labels.
    ALWAYS call this FIRST before get_note, show_note, delete_note, or label operations.
    """
    notes = await ctx.deps.note_repo.get_user_notes(ctx.deps.user_id)
    if not notes:
        return "No notes saved yet."
    lines = [f"Notes ({len(notes)}):"]
    for n in notes:
        label_str = f" [{', '.join(n.labels)}]" if n.labels else ""
        lines.append(f"#{n.id} {n.title}{label_str}")
    # Also list all unique labels
    all_labels = set()
    for n in notes:
        for l in (n.labels or []):
            all_labels.add(l)
    if all_labels:
        lines.append(f"\nUser's labels: {', '.join(sorted(all_labels))}")
    return "\n".join(lines)
```

#### Update `delete_note` — add approval

```python
@agent.tool
async def delete_note(ctx: RunContext[BotDeps], note_id: int) -> str:
    """Delete a user's personal note by its ID. Requires user confirmation via inline button.
    Call get_notes first to find the note ID.

    Args:
        note_id: The ID of the note to delete.
    """
    # Get note title for approval message
    note = await ctx.deps.note_repo.get_note_by_id(note_id, ctx.deps.user_id)
    if not note:
        raise ModelRetry(f"Note #{note_id} not found.")

    # Request approval via inline buttons
    try:
        await _require_approval(ctx, "delete_note", f"удалить заметку «{note.title}»")
    except UserDeniedError:
        return f"User denied deletion of note '{note.title}'. Note was not deleted."

    if await ctx.deps.note_repo.delete_note(note_id, ctx.deps.user_id):
        logger.info(f"delete_note for user {ctx.deps.user_id}: id={note_id} title={note.title!r}")
        return f"Note #{note_id} '{note.title}' deleted."
    raise ModelRetry(f"Note #{note_id} not found.")
```

#### New tool: `add_note_label`

```python
@agent.tool
async def add_note_label(ctx: RunContext[BotDeps], note_id: int, label: str) -> str:
    """Add a label to a note. Prefer reusing existing user labels for consistency.
    Call get_notes first to see note IDs and existing labels.

    Args:
        note_id: The ID of the note.
        label: Label to add (lowercase, trimmed).
    """
    cfg = ctx.deps.config
    note_repo = ctx.deps.note_repo
    user_id = ctx.deps.user_id

    label = label.strip().lower()
    if not label:
        raise ModelRetry("Label cannot be empty.")

    note = await note_repo.get_note_by_id(note_id, user_id)
    if not note:
        raise ModelRetry(f"Note #{note_id} not found.")

    current = note.labels or []
    if label in current:
        return f"Note #{note_id} already has label '{label}'."
    if len(current) >= cfg.note_max_labels_per_note:
        raise ModelRetry(f"Note already has {cfg.note_max_labels_per_note} labels (max). Remove one first.")

    # Check user-wide label limit
    all_labels = await note_repo.get_user_labels(user_id)
    if label not in all_labels and len(all_labels) >= cfg.note_max_labels_per_user:
        raise ModelRetry(
            f"Label limit reached ({cfg.note_max_labels_per_user} unique labels). "
            f"Existing: {', '.join(all_labels)}"
        )

    updated = await note_repo.add_note_label(note_id, user_id, label)
    if not updated:
        raise ModelRetry(f"Note #{note_id} not found.")
    return f"Label '{label}' added to note #{note_id} '{updated.title}'. Labels: {', '.join(updated.labels)}"
```

#### New tool: `delete_note_label`

```python
@agent.tool
async def delete_note_label(ctx: RunContext[BotDeps], note_id: int, label: str) -> str:
    """Remove a label from a note.

    Args:
        note_id: The ID of the note.
        label: Label to remove.
    """
    note_repo = ctx.deps.note_repo
    user_id = ctx.deps.user_id

    label = label.strip().lower()
    if not label:
        raise ModelRetry("Label cannot be empty.")

    note = await note_repo.get_note_by_id(note_id, user_id)
    if not note:
        raise ModelRetry(f"Note #{note_id} not found.")

    if label not in (note.labels or []):
        return f"Note #{note_id} doesn't have label '{label}'."

    updated = await note_repo.remove_note_label(note_id, user_id, label)
    if not updated:
        raise ModelRetry(f"Note #{note_id} not found.")
    remaining = ', '.join(updated.labels) if updated.labels else 'none'
    return f"Label '{label}' removed from note #{note_id}. Remaining labels: {remaining}"
```

#### New tool: `generate_note_link`

```python
@agent.tool
async def generate_note_link(ctx: RunContext[BotDeps], note_id: int) -> str:
    """Send an inline button that opens a specific note in the Mini App.
    Use when the user might want to view or edit a note in the full UI.

    Args:
        note_id: The ID of the note to link to.
    """
    note = await ctx.deps.note_repo.get_note_by_id(note_id, ctx.deps.user_id)
    if not note:
        raise ModelRetry(f"Note #{note_id} not found.")

    webapp_url = ctx.deps.config.webapp_url
    if not webapp_url or not ctx.deps.bot or not ctx.deps.chat_id:
        return f"Note #{note_id} '{note.title}' — Mini App not available."

    from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

    # Deep link: append startapp parameter
    link_url = f"{webapp_url}?startapp=note_{note_id}"
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton(
            f"📝 {note.title}",
            web_app=WebAppInfo(url=link_url),
        )
    ]])
    await ctx.deps.bot.send_message(
        chat_id=ctx.deps.chat_id,
        text=f"Заметка «{note.title}»:",
        reply_markup=keyboard,
    )
    logger.info(f"generate_note_link for user {ctx.deps.user_id}: note #{note_id}")
    return f"Link to note '{note.title}' sent to chat."
```

---

### Step 5: Prompt Injection — Notes Catalog + Enhanced Instructions

**File(s)**: `src/ai/prompts.py` (MODIFY), `src/services/agent_service.py` (MODIFY)

#### `build_system_prompt` — add `notes` parameter

```python
def build_system_prompt(user, memory_text: str, extra_context: str = None,
                        persona_name: str = "marta", narrative_text: str = None,
                        episodes: list = None, notes: list = None) -> str:
```

Новый блок после `<memory>` (около строки 207):

```python
if notes:
    note_lines = []
    for n in notes:
        label_str = f" [{', '.join(n.labels)}]" if n.labels else ""
        note_lines.append(f"- #{n.id} {n.title}{label_str}")
    notes_block = "\n".join(note_lines)
    parts.append(
        f"<notes-catalog>\n"
        f"User's saved notes (titles only — use get_note tool to read full content):\n"
        f"{notes_block}\n"
        f"</notes-catalog>"
    )
```

#### `agent_service.py` — fetch notes before prompt build

В месте, где вызывается `build_system_prompt`, добавить:

```python
notes = await deps.note_repo.get_user_notes(deps.user_id)

prompt = build_system_prompt(
    user=user,
    memory_text=memory_text,
    narrative_text=narrative_text,
    episodes=episodes,
    notes=notes,           # NEW
    # ... other params
)
```

#### Update `SHARED_INSTRUCTIONS` — enhanced notes guidance

```
<notes>
- Notes are different from memory: notes are explicitly created by the user, memory is facts you observe
- The <notes-catalog> section shows all user's note titles and labels in format: #ID Title [label1, label2] — use it to proactively reference relevant notes in conversation
- When a topic relates to a note you see in the catalog → mention it naturally ("кстати, у тебя есть заметка «Покупки»...")
- Notice inconsistencies between conversation and notes — if the user says something that contradicts a note, gently point it out
- Suggest corrections or updates to notes when you notice outdated or incorrect information
- To read full note content → get_note(exact title). To display to user → show_note(exact title)
- generate_note_link sends a clickable button that opens a specific note in Mini App
- User asks to save/write down/запиши/сохрани → add_note. Also use add_note to edit/update an existing note
- User asks to delete → get_notes → delete_note(note_id)
- Preserve the user's text exactly — do not rephrase or summarize note content when saving
- Use labels to organize notes by topics and categories. Prefer reusing existing user labels for consistency
- When creating a note, suggest appropriate labels based on the user's existing label system
- User asks to organize notes → review catalog, suggest label additions, merges, or cleanup of outdated notes
</notes>
```

---

### Step 6: Bot Command — Update `/notes` to Show Labels

**File(s)**: `src/bot/commands.py` (MODIFY)

```python
for n in notes:
    title_escaped = html_module.escape(n.title)
    preview = html_module.escape(n.content[:60].replace("\n", " "))
    if len(n.content) > 60:
        preview += "..."
    label_html = ""
    if n.labels:
        labels_escaped = [html_module.escape(l) for l in n.labels]
        label_html = " " + " ".join(f"<code>{l}</code>" for l in labels_escaped)
    lines.append(f"#{n.id} <b>{title_escaped}</b>{label_html} — {preview}")
```

---

### Step 7: Webapp API — Labels + Create Endpoint

**File(s)**: `src/webapp/routes.py` (MODIFY)

#### Update `GET /api/notes` — include labels

```python
result.append({
    "id": n.id,
    "title": n.title,
    "preview": n.content[:100],
    "labels": n.labels or [],
    "updated_at": n.updated_at.isoformat() if n.updated_at else None,
})
```

#### Update `GET /api/notes/<id>` — include labels

```python
return jsonify({
    "id": note.id,
    "title": note.title,
    "content": note.content,
    "labels": note.labels or [],
    "created_at": note.created_at.isoformat() if note.created_at else None,
    "updated_at": note.updated_at.isoformat() if note.updated_at else None,
})
```

#### Update `PUT /api/notes/<id>` — accept labels

```python
if "labels" in data:
    labels = data["labels"]
    if not isinstance(labels, list) or len(labels) > 5:
        return jsonify({"error": "Labels must be a list (max 5)"}), 400
    labels = [str(l).strip().lower() for l in labels if str(l).strip()]
    note.labels = labels
```

#### New `POST /api/notes` — create note

```python
@webapp_bp.route("/api/notes", methods=["POST"])
def api_create_note():
    """Create a new note."""
    db = _get_db()
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    content = (data.get("content") or "").strip()
    labels = data.get("labels", [])

    if not title:
        return jsonify({"error": "Title is required"}), 400
    if len(title) > 100:
        return jsonify({"error": "Title too long (max 100 chars)"}), 400
    if len(content) > 2000:
        return jsonify({"error": "Content too long (max 2000 chars)"}), 400
    if not isinstance(labels, list) or len(labels) > 5:
        return jsonify({"error": "Labels must be a list (max 5)"}), 400

    # Check note count limit
    count = db.query(func.count()).select_from(UserNote).filter(
        UserNote.user_id == g.webapp_user_id
    ).scalar()
    if count >= 50:
        return jsonify({"error": "Note limit reached (max 50)"}), 400

    # Check duplicate title
    existing = db.query(UserNote).filter(
        UserNote.user_id == g.webapp_user_id, UserNote.title == title
    ).first()
    if existing:
        return jsonify({"error": "Note with this title already exists"}), 409

    labels = [str(l).strip().lower() for l in labels if str(l).strip()]
    note = UserNote(
        user_id=g.webapp_user_id, title=title, content=content, labels=labels
    )
    db.add(note)
    db.commit()
    return jsonify({"ok": True, "id": note.id}), 201
```

#### New `GET /api/labels` — list user's labels

```python
@webapp_bp.route("/api/labels")
def api_list_labels():
    """List all unique labels used by this user."""
    db = _get_db()
    notes = db.query(UserNote).filter(UserNote.user_id == g.webapp_user_id).all()
    labels = set()
    for n in notes:
        for label in (n.labels or []):
            labels.add(label)
    return jsonify({"labels": sorted(labels)})
```

---

### Step 8: Webapp UI — Labels, Filtering, Create, Deep Link

**File(s)**: `src/webapp/templates/webapp.html` (MODIFY)

#### Deep link support — `startapp` parameter

В `init()` добавить чтение `start_param` перед `switchTab('home')`:

```javascript
async function init() {
    try {
        currentUser = await api('/api/me');
        if (!currentUser) return;
        document.getElementById('loading-screen').style.display = 'none';
        var appEl = document.getElementById('app');
        appEl.classList.remove('hidden');
        appEl.classList.add('flex');

        // Deep link support: ?startapp=note_42
        var startParam = tg.initDataUnsafe && tg.initDataUnsafe.start_param;
        if (startParam && startParam.startsWith('note_')) {
            var noteId = parseInt(startParam.replace('note_', ''), 10);
            if (noteId) {
                switchTab('notes');
                setTimeout(function() { openNote(noteId); }, 200);
                return;
            }
        }
        switchTab('home');
    } catch (e) { ... }
}
```

#### Note card — add labels (паттерн "два + счётчик")

В `loadNotes()` после строки с title добавить лейблы:

```javascript
// Labels row (show first 2, then +N)
var labelHtml = '';
if (n.labels && n.labels.length > 0) {
    var shown = n.labels.slice(0, 2);
    shown.forEach(function(l) {
        labelHtml += '<span class="text-[10px] px-1.5 py-0.5 bg-accent/10 text-accent rounded">' + escapeHtml(l) + '</span>';
    });
    if (n.labels.length > 2) {
        labelHtml += '<span class="text-[10px] px-1.5 py-0.5 bg-gray-700/50 text-gray-400 rounded">+' + (n.labels.length - 2) + '</span>';
    }
}

// In card template:
html += '<div class="bg-surface border border-border rounded-md p-3 mb-3 ...">'
    + copyButton
    + '<div class="text-sm font-medium mb-1 pr-8">' + escapeHtml(n.title) + '</div>'
    + (labelHtml ? '<div class="flex flex-wrap gap-1 mb-1.5">' + labelHtml + '</div>' : '')
    + '<div class="text-xs text-gray-400 truncate pr-8">' + escapeHtml(n.preview) + '</div>'
    + '<div class="text-[11px] text-gray-600 mt-2">' + formatDate(n.updated_at) + '</div>'
    + '</div>';
```

#### Filter bar + create button

```javascript
// Filter bar (rendered at top of notes-list)
var filterHtml = '<div class="flex items-center gap-2 mb-4">'
    + '<button onclick="showLabelFilter()" class="px-3 py-1.5 text-xs bg-surface border border-border rounded-md text-gray-400 hover:text-white hover:border-accent transition-colors duration-150">'
    + '<svg class="w-3.5 h-3.5 inline mr-1" ...></svg> Фильтр'
    + '</button>'
    + '<button onclick="openCreateNote()" class="px-3 py-1.5 text-xs bg-accent text-white rounded-md hover:bg-accent-dim transition-colors duration-150">'
    + '+ Новая'
    + '</button>'
    + '</div>';

// Active filter chips with × remove button
if (activeNoteLabels.length > 0) {
    filterHtml += '<div class="flex flex-wrap gap-1 mb-3">';
    activeNoteLabels.forEach(function(l) {
        filterHtml += '<span class="text-[10px] px-2 py-1 bg-accent/20 text-accent rounded-full flex items-center gap-1">'
            + escapeHtml(l)
            + '<button onclick="event.stopPropagation(); removeNoteFilter(\'' + escapeAttr(l) + '\')" class="hover:text-white">&times;</button>'
            + '</span>';
    });
    filterHtml += '</div>';
}
```

#### Create note form

```javascript
function openCreateNote() {
    currentNoteId = 'new';
    var listContainer = document.getElementById('notes-list');
    var detailContainer = document.getElementById('note-detail');
    listContainer.style.display = 'none';
    detailContainer.classList.remove('hidden');
    detailContainer.innerHTML =
        backButton
        + '<input id="note-edit-title" class="..." placeholder="Заголовок заметки">'
        + '<textarea id="note-edit-content" class="..." placeholder="Текст заметки..."></textarea>'
        + '<div class="flex gap-2 mt-4">'
        + '<button class="..." onclick="createNote()">Создать</button>'
        + '</div>';
}

async function createNote() {
    var title = document.getElementById('note-edit-title').value.trim();
    var content = document.getElementById('note-edit-content').value.trim();
    if (!title) { showError('Заголовок обязателен'); return; }
    if (!content) { showError('Текст обязателен'); return; }
    try {
        await api('/api/notes', {
            method: 'POST',
            body: JSON.stringify({ title: title, content: content, labels: [] }),
        });
        tg.showAlert('Заметка создана');
        closeNote();
    } catch (e) { showError(e.message); }
}
```

#### Note detail — label editing (add/remove chips)

В `openNote()` добавить секцию лейблов между title и textarea:

```javascript
// Labels editor in detail view
var labelsEditHtml = '<div class="flex flex-wrap gap-1 mb-3" id="note-labels-container">';
(note.labels || []).forEach(function(l) {
    labelsEditHtml += '<span class="text-[10px] px-2 py-1 bg-accent/20 text-accent rounded-full flex items-center gap-1">'
        + escapeHtml(l)
        + '<button onclick="removeLabelFromNote(' + note.id + ', \'' + escapeAttr(l) + '\')" class="hover:text-white">&times;</button>'
        + '</span>';
});
labelsEditHtml += '<button onclick="promptAddLabel(' + note.id + ')" '
    + 'class="text-[10px] px-2 py-1 bg-surface border border-dashed border-gray-600 text-gray-500 rounded-full hover:border-accent hover:text-accent transition-colors duration-150">'
    + '+ лейбл</button>';
labelsEditHtml += '</div>';
```

Label add/remove functions operate via `PUT /api/notes/<id>` with updated labels array.

---

## 5. File Change Summary

| File | Change | Description |
|------|--------|-------------|
| `src/database/migrations/add_note_labels.sql` | **NEW** | Migration: add `labels JSONB` column |
| `src/database/schema.sql` | **MODIFY** | Add `labels` column to `user_notes` DDL |
| `src/database/models.py` | **MODIFY** | Add `labels` Column to `UserNote` |
| `src/database/repository.py` | **MODIFY** | Update `upsert_note`, add `get_user_labels`, `add_note_label`, `remove_note_label` |
| `src/utils/config.py` | **MODIFY** | Add label limit config vars |
| `src/tools/mcp_tools.py` | **MODIFY** | Rename `save_note`→`add_note`, update `delete_note` (approval), add `add_note_label`, `delete_note_label`, `generate_note_link` |
| `src/ai/prompts.py` | **MODIFY** | Add `notes` param to `build_system_prompt`, update SHARED_INSTRUCTIONS |
| `src/services/agent_service.py` | **MODIFY** | Fetch notes for prompt injection |
| `src/bot/commands.py` | **MODIFY** | Show labels in `/notes` output |
| `src/webapp/routes.py` | **MODIFY** | Add labels to GET/PUT, add POST + GET /api/labels |
| `src/webapp/templates/webapp.html` | **MODIFY** | Labels on cards, filter, create button, label editor, deep link via startapp |

---

## 6. Configuration Changes

| Variable | Default | Description |
|----------|---------|-------------|
| `NOTE_MAX_CONTENT_LENGTH` | `2000` | Max chars per note content (was hardcoded 50000) |
| `NOTE_MAX_TITLE_LENGTH` | `100` | Max chars per note title (was hardcoded 200) |
| `NOTE_MAX_LABELS_PER_NOTE` | `5` | Max labels per single note |
| `NOTE_MAX_LABELS_PER_USER` | `30` | Max unique labels per user |
| `TOOLS_REQUIRE_APPROVAL` | — | Add `delete_note` to enable approval for note deletion |

---

## 7. Edge Cases and Race Conditions

1. **Concurrent label updates**: Per-user locks from `get_user_lock()` уже используются в memory tools. Для note tools стоит добавить аналогичную защиту, если два сообщения обрабатываются параллельно и оба модифицируют лейблы. Однако session-per-operation + JSONB replace делает гонку маловероятной — worst case = один апдейт перезаписывает другой.

2. **Label limit при add_note с новыми лейблами**: Проверяем total unique labels ДО записи. Если лимит превышен — ModelRetry с информативным сообщением.

3. **Существующие заметки > 2000 символов**: Миграция НЕ обрезает существующие заметки. Валидация нового лимита применяется только к новым/обновлённым заметкам. Существующие длинные заметки продолжают работать read-only.

4. **Пустые лейблы и дубликаты**: `labels` проходят `.strip().lower()` + дедупликацию перед сохранением.

5. **CITEXT title collision при создании в webapp**: POST endpoint проверяет дубликат title перед вставкой, возвращает 409.

6. **Prompt size**: При 50 заметках с 5 лейблами каждая, каталог ≈ 50 × 50 chars ≈ 2500 chars ≈ 800 токенов — приемлемо.

7. **Deep link к несуществующей заметке**: `openNote()` уже обрабатывает 404 от API — показывает ошибку.

8. **Approval timeout**: Если пользователь не нажимает кнопку 60 секунд — `delete_note` возвращает "User denied deletion", бот сообщает об отмене.

9. **`save_note` → `add_note` rename**: Старый tool name больше не существует. Это ок — агент пересоздаётся при каждом запуске, tool discovery происходит заново.

---

## 8. Testing Plan

### Unit Tests
- [ ] `NoteRepository.upsert_note` с labels — создание и обновление
- [ ] `NoteRepository.get_user_labels` — корректная дедупликация
- [ ] `NoteRepository.add_note_label` / `remove_note_label` — добавление/удаление
- [ ] `add_note` tool — валидация лимитов (title, content, labels per note, labels per user)
- [ ] `add_note_label` tool — label limit check, duplicate check
- [ ] `delete_note_label` tool — nonexistent label handling
- [ ] `delete_note` tool — approval flow (approved / denied / timeout)
- [ ] `generate_note_link` tool — URL construction, no webapp fallback
- [ ] `get_notes` tool — формат вывода с лейблами и списком всех лейблов

### Manual Testing
- [ ] Через бота: "Сохрани заметку Покупки с лейблами дом, еда: молоко, хлеб"
- [ ] Через бота: "Удали заметку Покупки" — проверить inline-кнопку подтверждения
- [ ] Через бота: "Дай ссылку на заметку Покупки" — проверить inline-кнопку с deep link
- [ ] Через бота: "Наведи порядок в заметках" — бот видит каталог и предлагает лейблы
- [ ] Через бота: обсудить тему, релевантную существующей заметке — бот проактивно упоминает
- [ ] Через бота: сказать что-то противоречащее заметке — бот замечает несоответствие
- [ ] Mini App: создать заметку через "+" кнопку
- [ ] Mini App: отфильтровать заметки по лейблу
- [ ] Mini App: добавить/удалить лейблы в detail view
- [ ] Mini App: проверить паттерн "два + счётчик" на карточках
- [ ] Mini App: перейти по deep link (t.me/bot?startapp=note_42) — открытие на заметке

---

## 9. Risks and Mitigations

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| Существующие заметки > 2000 chars не редактируемы | Low | Low | Не блокировать чтение; при попытке save — предупреждение |
| Prompt size при 50 заметках | Low | Med | Каталог = только заголовки + лейблы, ~800 токенов max |
| Бот слишком навязчиво упоминает заметки | Med | Low | Регулируется промптом: "mention naturally, don't force" |
| Label sprawl (20 слабо связанных лейблов) | Med | Low | Бот предлагает переиспользовать существующие лейблы |
| Deep link `?startapp` не поддерживается в WebAppInfo | Low | Med | Проверить Telegram Bot API — `WebAppInfo.url` поддерживает query params |
| Approval timeout блокирует agent loop | Low | Med | 60s timeout + fallback "denied" — не зависает бесконечно |

---

## 10. Backward Compatibility

- **DB**: `labels JSONB DEFAULT '[]'` — полностью обратно-совместимо, существующие заметки получают пустой массив
- **API**: Новое поле `labels` в ответах — additive, не ломает существующих клиентов
- **Tools**: `save_note` переименован в `add_note` — **breaking change** для промпт-инструкций, но не для пользователей (они взаимодействуют через бота, а не вызывают тулы напрямую). Агент singleton пересоздаётся при перезапуске — новое имя подхватится автоматически
- **Лимиты**: Ужесточение content 50KB→2000 и title 200→100 может сломать сохранение СУЩЕСТВУЮЩИХ длинных заметок при их редактировании. Mitigation: при чтении ограничения не проверяются, только при записи

---

## 11. Future Enhancements (Out of Scope)

- **Напоминания на заметках** — привязать trigger к заметке ("напомни про покупки завтра")
- **Поиск по заметкам** — full-text search через `tsvector` если количество заметок вырастет
- **Шаринг заметок** — не применимо в текущей single-user архитектуре
- **Вложения/файлы** — заметки = текст, файлы — другая фича
- **Markdown в заметках** — сейчас plain text, можно добавить позже
- **Bulk label operations** — "добавь лейбл 'работа' ко всем заметкам про проект" — можно добавить позже при необходимости
