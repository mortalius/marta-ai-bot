# PostgreSQL Migration — COMPLETED

> Миграция с SQLite на PostgreSQL завершена.
> PostgreSQL хостится на Railway (managed).
> Дата: 2026-03-02

## Текущая конфигурация

- **Хост:** `hopper.proxy.rlwy.net`
- **БД:** `railway` (дефолтное имя от Railway)
- **Юзер:** `postgres`
- **Драйверы:** `asyncpg` (бот), `psycopg2` (Flask admin)

## Что было сделано

- [x] Код переведён на PostgreSQL + async SQLAlchemy (asyncpg)
- [x] `src/database/schema.sql` — DDL с таблицами, индексами, триггерами, citext
- [x] Создана БД на Railway, применена схема (8 таблиц)
- [x] `.env.prod` обновлён с Railway URL
- [x] `.env.example` обновлён (Option A: external DB, Option B: local docker)
- [x] `docs/deployment.md` обновлён под Railway
- [x] `docker-compose.yml` — postgres сервис остаётся для локальной разработки
- [x] `justfile` — команды для PG (db-init, db-backup, db-shell)

## Полезные команды

```bash
# Подключиться к Railway PG
psql "$DATABASE_URL_WITHOUT_DRIVER_PREFIX"

# Бэкап
pg_dump "postgresql://postgres:PASSWORD@hopper.proxy.rlwy.net:PORT/railway" > backup.sql

# Применить изменения схемы
psql "postgresql://postgres:PASSWORD@hopper.proxy.rlwy.net:PORT/railway" -f src/database/schema.sql
```

> Подробнее: [docs/deployment.md](../deployment.md)
