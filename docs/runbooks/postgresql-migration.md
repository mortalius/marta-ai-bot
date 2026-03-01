# PostgreSQL Migration — Manual Steps Runbook

> Ручные шаги для завершения миграции с SQLite на PostgreSQL.
> Код уже готов, нужно настроить инфраструктуру.

---

## 1. Обновить `.env` / `.env.prod`

Удалить старое:
```diff
- DATABASE_PATH=./data/bot_database.db
```

Добавить новое:
```env
# PostgreSQL
POSTGRES_PASSWORD=<сгенерировать надёжный пароль>
DATABASE_URL=postgresql+asyncpg://marta:${POSTGRES_PASSWORD}@postgres:5432/marta
ADMIN_DATABASE_URL=postgresql+psycopg2://marta:${POSTGRES_PASSWORD}@postgres:5432/marta
```

> **Внимание:** внутри Docker хост БД — `postgres` (имя сервиса), не `localhost`.
> Для локальной разработки без Docker — `localhost`.

Обновить `.env.example` по аналогии.

---

## 2. Запуск PostgreSQL

### Локально (docker-compose уже настроен):
```bash
docker compose up -d postgres
# Подождать healthcheck
docker compose ps   # postgres должен быть healthy
```

### Инициализация схемы:
```bash
# Применить DDL (таблицы, индексы, триггеры, расширение citext)
docker compose exec -T postgres psql -U marta -d marta < scripts/schema.sql
```

Или если psql установлен локально:
```bash
psql postgresql://marta:<password>@localhost:5432/marta -f scripts/schema.sql
```

### Проверка:
```bash
docker compose exec postgres psql -U marta -d marta -c "\dt"
# Должно показать 8 таблиц: users, conversations, user_memory, scheduled_triggers,
# user_notes, agent_message_history, user_narrative, user_episodes
```

---

## 3. Обновить `.env.example`

```diff
- # Database Configuration
- DATABASE_PATH=./data/bot_database.db

+ # PostgreSQL
+ POSTGRES_PASSWORD=your_secure_password
+ DATABASE_URL=postgresql+asyncpg://marta:${POSTGRES_PASSWORD}@postgres:5432/marta
+ ADMIN_DATABASE_URL=postgresql+psycopg2://marta:${POSTGRES_PASSWORD}@postgres:5432/marta
```

---

## 4. Обновить `justfile`

Заменить SQLite-команды на PostgreSQL:

```just
# --- Database ---

# Backup PostgreSQL database
db-backup:
    #!/usr/bin/env bash
    ts=$(date +%Y%m%d_%H%M%S)
    docker compose exec postgres pg_dump -U marta marta > "data/backup_${ts}.sql"
    echo "Backup: data/backup_${ts}.sql"

# Open PostgreSQL shell
db-shell:
    docker compose exec postgres psql -U marta -d marta

# Initialize schema (first time only)
db-init:
    docker compose exec -T postgres psql -U marta -d marta < scripts/schema.sql
    @echo "Schema initialized"
```

---

## 5. Обновить `Dockerfile`

Добавить копирование `scripts/` (нужен `schema.sql` внутри контейнера для init):

```diff
  # Copy application code
  COPY src/ src/
+ COPY scripts/ scripts/
```

---

## 6. Деплой на сервер

### Порядок:

```bash
# 1. Остановить бота
just remote-restart   # или ssh + systemctl stop

# 2. Обновить .env.prod на сервере
just deploy-env-prod

# 3. Собрать и запушить новый образ
just push

# 4. На сервере: запустить PostgreSQL + инициализировать схему
ssh server "cd /opt/mortaibot && docker compose up -d postgres"
ssh server "cd /opt/mortaibot && docker compose exec -T postgres psql -U marta -d marta < scripts/schema.sql"

# 5. Перезапустить бота
just remote-restart

# 6. Проверить логи
just remote-logs
```

### Systemd unit — убедиться что используется `docker compose up`:
Если systemd unit запускает только bot container — обновить на `docker compose up -d`.

---

## 7. Чеклист перед запуском

- [ ] `.env` содержит `POSTGRES_PASSWORD`, `DATABASE_URL`, `ADMIN_DATABASE_URL`
- [ ] Убран `DATABASE_PATH` из `.env`
- [ ] `docker compose up -d postgres` — контейнер healthy
- [ ] `scripts/schema.sql` применён (8 таблиц + расширение citext)
- [ ] `Dockerfile` копирует `scripts/`
- [ ] `justfile` обновлён (pg_dump вместо sqlite3)
- [ ] `.env.example` обновлён
- [ ] Тестовый запуск: `just run-dev` или `docker compose up bot`
- [ ] Отправить тестовое сообщение боту
- [ ] Проверить admin dashboard
