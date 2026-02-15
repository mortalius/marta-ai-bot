# Personal Notes System
> Status: done

## Description
Добавить возможность хранения персональных текстовых заметок для каждого пользователя.

## Resolution
Реализовано: таблица `user_notes` в БД + 3 MCP tools (`save_note`, `get_notes`, `delete_note`) + команда `/notes`.
Дизайн-док: `docs/features/design_user_notes_system.md`

## Resolved Questions
- **Хранение**: БД (таблица `user_notes`) — консистентно с остальной архитектурой
- **Интерфейс**: MCP tools для агента + команда `/notes` для быстрого просмотра
