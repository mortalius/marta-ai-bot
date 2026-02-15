# Внешние интеграции (календарь, email, задачи, CRM)
> Status: open

## Описание

Добавить интеграции с внешними сервисами — ключевое отличие продуктов, за которые пользователи реально платят. Clawdbot и Lindy.ai уже имеют такие интеграции. Это основа для B2B монетизации.

## Приоритезированный список интеграций

### Tier 1 — Высокий impact, относительно просто

**Google Calendar**
- Просмотр событий на сегодня/неделю
- Создание событий через чат ("Поставь встречу завтра в 15:00")
- Напоминания о предстоящих событиях (через triggers)
- API: Google Calendar API, OAuth2
- MCP tools: `get_calendar_events`, `create_calendar_event`

**Google Tasks / Todoist**
- Создание задач через чат
- Просмотр списка задач
- Отметка выполнения
- API: Google Tasks API или Todoist REST API
- MCP tools: `create_task`, `list_tasks`, `complete_task`

**Заметки (Notion / Obsidian)**
- Создание заметок через чат
- Поиск по заметкам
- Добавление в существующие страницы
- API: Notion API
- MCP tools: `create_note`, `search_notes`, `append_to_note`

### Tier 2 — Средний impact, сложнее

**Email (Gmail / IMAP)**
- Чтение непрочитанных писем ("Что мне пришло?")
- Краткое содержание писем
- Отправка простых ответов
- API: Gmail API, OAuth2
- Риск: безопасность, доступ к чужой почте

**Telegram-каналы / чаты**
- Мониторинг упоминаний в чатах
- Саммари непрочитанных сообщений в группах
- Пересылка важного
- API: Telegram Bot API (ограничения для ботов в группах)

### Tier 3 — Для B2B

**CRM (Bitrix24 / amoCRM / HubSpot)**
- Поиск контактов
- Создание сделок
- Обновление статусов
- Самый ценный для B2B white-label

**Jira / Linear**
- Создание тикетов
- Статус задач
- Комментирование

## Техническая реализация

### Подход: MCP Tools per integration

Каждая интеграция = набор MCP tools внутри `create_bot_mcp_server()`:
```
calendar_get_events, calendar_create_event
tasks_create, tasks_list, tasks_complete
notes_create, notes_search
email_inbox, email_send
```

### OAuth2 flow

Для Google/Notion/CRM нужен OAuth2:
1. Пользователь вызывает `/connect google`
2. Бот отправляет ссылку для авторизации
3. Callback сохраняет токены в БД (новая таблица `user_integrations`)
4. Refresh token для автоматического обновления

### Хранение credentials

- Новая таблица `user_integrations`:
  ```
  id, user_id, provider (google/notion/todoist),
  access_token, refresh_token, expires_at, scopes, is_active
  ```
- Токены шифровать (Fernet или аналог)

### Конфигурация

Новые env vars:
```
GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REDIRECT_URI
NOTION_CLIENT_ID, NOTION_CLIENT_SECRET
TODOIST_CLIENT_ID, TODOIST_CLIENT_SECRET
```

## Зависимости

- Миграция на PostgreSQL (для надёжного хранения OAuth токенов)
- Веб-сервер для OAuth callbacks (Flask admin dashboard уже есть — можно расширить)
- Шифрование токенов

## Конкурентный контекст

- **Clawdbot**: Google Calendar, Gmail, Slack, Discord интеграции из коробки
- **Lindy.ai**: 100+ интеграций через no-code коннекторы
- **n8n**: можно использовать как middleware для интеграций (уже в стеке проекта)

## MVP-подход

Начать с **Google Calendar** — самый понятный use case, хороший API, высокий perceived value. "Marta, что у меня сегодня?" — killer feature для персонального ассистента.
