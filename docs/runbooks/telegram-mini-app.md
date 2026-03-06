# Telegram Mini App (WebApp)

> Runbook по настройке, запуску и отладке Mini App.

## Что это

Telegram Mini App — встроенный WebView внутри Telegram, открывается через Menu Button «Настройки» рядом с полем ввода. Позволяет управлять ботом через визуальный интерфейс без текстовых команд и без расхода LLM-токенов.

**Функции (5 табов):**
- **Персоны** — переключение без LLM-вызова (прямое обновление в БД)
- **Триггеры** — просмотр активных, отмена
- **Заметки** — просмотр, редактирование, удаление
- **Память** — просмотр фактов, точечное удаление, полная очистка
- **Настройки** — установка таймзоны

## Архитектура

```
Telegram клиент
  → Menu Button «Настройки»
    → открывает WebView с WEBAPP_URL
      → GET /webapp/ → SPA (webapp.html)
        → JS: Telegram.WebApp.initData (HMAC-подписанные данные)
          → fetch('/webapp/api/...', headers: {'X-Init-Data': initData})
            → Flask before_request: HMAC-верификация подписи
              → SQLAlchemy запрос к PostgreSQL → JSON ответ
```

**Ключевые компоненты:**

| Компонент | Файл | Роль |
|-----------|------|------|
| HMAC-валидация | `src/webapp/auth.py` | Проверка подписи Telegram `initData` |
| API-роуты (13 endpoints) | `src/webapp/routes.py` | Flask Blueprint под `/webapp/` |
| SPA-фронтенд | `src/webapp/templates/webapp.html` | Single-file HTML + CSS + JS |
| Blueprint registration | `src/admin/app.py` | Подключение webapp_bp к Flask app |
| Menu Button | `src/main.py` | Регистрация через `set_chat_menu_button` |
| Config | `src/utils/config.py` | Поле `webapp_url` |

## База данных

Та же PostgreSQL, что и у бота. Sync-сессия (psycopg2) через `DB_SESSION_FACTORY` — shared session factory с admin dashboard.

**Одна сессия на HTTP-запрос** (lazy через `g.db`, закрывается в `teardown_request`).

Используемые таблицы (без изменений схемы):

| Таблица | Операции |
|---------|----------|
| `users` | read (профиль), update (persona, timezone) |
| `scheduled_triggers` | read (список активных), update (is_active → false) |
| `user_notes` | read, update (title/content), delete |
| `user_memory` | read (memory_text), update (удаление строк), clear |

## Аутентификация

Без логинов/паролей/токенов. Telegram подписывает `initData` (user_id, username, auth_date) HMAC-SHA256 ключом бота.

Каждый API-запрос передаёт `initData` в заголовке `X-Init-Data`. Flask `before_request` hook:
1. Парсит query string из header
2. Проверяет HMAC: `secret = HMAC("WebAppData", bot_token)`, `hash = HMAC(secret, sorted data)`
3. Проверяет `auth_date` (макс. 24 часа)
4. Извлекает `user_id` → `g.webapp_user_id`
5. Проверяет `is_approved` и `not is_blocked` в БД → `g.db_user`

Неодобренные пользователи видят экран «Доступ закрыт» (403).

## Настройка и запуск

### 1. Задать WEBAPP_URL

```bash
# .env
WEBAPP_URL=https://your-domain.com/webapp/
```

URL должен быть **HTTPS** — Telegram Mini Apps не работают по HTTP.

### 2. HTTPS — варианты

**Dev (ngrok):**
```bash
ngrok http 8080
# → Forwarding: https://xxxx.ngrok-free.app → http://localhost:8080
# Используй https://xxxx.ngrok-free.app/webapp/ как WEBAPP_URL
```

**Production (nginx + Let's Encrypt):**
```nginx
server {
    listen 443 ssl;
    server_name bot.example.com;

    ssl_certificate /etc/letsencrypt/live/bot.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/bot.example.com/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

### 3. Порт

Mini App и admin dashboard делят один порт — `ADMIN_PORT` (по умолчанию 8080):
- `/` — admin dashboard
- `/webapp/` — Mini App SPA
- `/webapp/api/...` — Mini App API

### 4. Запуск

При старте бота (`python -m src.main`), если `WEBAPP_URL` задан:
- Flask app регистрирует webapp blueprint
- Бот вызывает `set_chat_menu_button` → у всех пользователей появляется кнопка «Настройки»

Если `WEBAPP_URL` не задан — Menu Button не регистрируется, blueprint всё равно доступен по URL, но не discoverable.

## API-эндпоинты

Все API-роуты требуют `X-Init-Data` header.

| Метод | Путь | Описание |
|-------|------|----------|
| GET | `/webapp/` | SPA HTML |
| GET | `/webapp/api/me` | Профиль пользователя |
| GET | `/webapp/api/personas` | Список персон + текущая |
| POST | `/webapp/api/personas` | Смена персоны `{persona: "key"}` |
| GET | `/webapp/api/triggers` | Активные триггеры |
| DELETE | `/webapp/api/triggers/<id>` | Отмена триггера |
| GET | `/webapp/api/notes` | Список заметок |
| GET | `/webapp/api/notes/<id>` | Полный контент заметки |
| PUT | `/webapp/api/notes/<id>` | Обновление `{title, content}` |
| DELETE | `/webapp/api/notes/<id>` | Удаление заметки |
| GET | `/webapp/api/memory` | Факты памяти |
| DELETE | `/webapp/api/memory/<index>` | Удаление факта по индексу |
| DELETE | `/webapp/api/memory` | Очистка всей памяти |
| POST | `/webapp/api/settings/timezone` | Установка таймзоны `{timezone: "IANA"}` |

## Отладка

### Mini App не открывается
- Проверь, что `WEBAPP_URL` задан и бот перезапущен
- Проверь, что URL доступен по HTTPS (`curl https://your-url/webapp/`)
- Проверь логи бота на `"Menu Button set to WebApp"` или `"Failed to set Menu Button"`

### 401 «Invalid or expired initData»
- `auth_date` старше 24 часов — пользователь оставил Mini App открытым слишком долго. Нужно переоткрыть
- Bot token в `.env` не совпадает с токеном, которым подписан `initData` (например, после пересоздания бота)

### 403 «User not authorized»
- Пользователь не approved в admin dashboard
- Пользователь заблокирован (`is_blocked = true`)

### Пустые табы
- Это нормальное поведение для нового пользователя. Каждый таб показывает empty state с подсказкой

### Смена персоны не отражается в чате
- Персона обновляется в БД, затем запускается context preservation: восстанавливается история из conversation_log, агент получает промпт трансформации (`build_context_init_prompt`) и отправляет сообщение пользователю в новом стиле
- Системный промпт обновляется автоматически через `@agent.instructions` на каждом `agent.run()`
