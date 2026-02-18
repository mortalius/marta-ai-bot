# Модульная система интерфейсов взаимодействия
> Status: open

## Description

Telegram бот — лишь один из возможных интерфейсов. Архитектура должна поддерживать подключение разных каналов взаимодействия с пользователем через единый абстрактный слой.

## Возможные интерфейсы

- **Telegram Bot** (текущий, базовый)
- **Web UI портал** — браузерный чат с расширенными возможностями
- **WhatsApp** (через WhatsApp Business API)
- Потенциально: Discord, Slack, REST API

## Capabilities система

Каждый интерфейс декларирует свои capabilities — что он поддерживает:

| Capability | Telegram | Web UI | WhatsApp |
|---|---|---|---|
| Текстовые сообщения | ✅ | ✅ | ✅ |
| Фото/изображения | ✅ | ✅ | ✅ |
| Голосовые сообщения | ✅ | ⚠️ | ✅ |
| Inline-кнопки | ✅ | ✅ | ❌ |
| Rich HTML/Markdown | ✅ (ограниченный) | ✅ (полный) | ❌ |
| Файлы/документы | ✅ | ✅ | ✅ |
| Стриминг ответов | ❌ | ✅ | ❌ |
| Реакции | ✅ | ✅ | ✅ |
| Scheduled triggers | ✅ | ✅ | ✅ |
| Admin dashboard | отдельный Flask | встроенный | отдельный Flask |

## Архитектурные соображения

- **Interface adapter** — абстрактный класс/протокол с методами: `send_message`, `send_image`, `get_capabilities`, `parse_incoming` и т.д.
- **Capability registry** — интерфейс декларирует что поддерживает, agent service адаптирует ответ под возможности канала (например, убирает кнопки для WhatsApp, упрощает форматирование)
- **Formatter per interface** — текущий `formatter.py` заточен под Telegram HTML; нужен formatter-per-channel
- **Session manager** — уже per-user, но нужно добавить channel awareness (один пользователь может быть в нескольких каналах)
- **Unified user identity** — связка аккаунтов из разных каналов в единый профиль

## Что потребует рефакторинга

- `bot/handlers.py`, `bot/commands.py` — вынести логику из Telegram-специфичного кода в общий слой
- `utils/formatter.py` — абстрагировать форматирование
- `utils/telegram.py` — обобщить send-утилиты
- `services/agent_service.py` — передавать capabilities при формировании ответа
- `tools/mcp_tools.py` — некоторые инструменты могут быть channel-aware
