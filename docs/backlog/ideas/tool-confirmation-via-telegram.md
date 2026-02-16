# Tool Confirmation via Telegram Inline Buttons
> Status: open

## Description
Некоторые MCP-тулы (удаление, перезапись памяти, смена персоны) должны требовать подтверждения от пользователя перед выполнением. Использовать `can_use_tool` callback из Agent SDK + Telegram inline-кнопки для программной гарантии — модель не участвует в решении.

## Кандидаты на подтверждение

```python
CONFIRM_REQUIRED_TOOLS = {
    "mcp__telegram-bot-tools__replace_memory",   # перезапись памяти
    "mcp__telegram-bot-tools__delete_note",       # удаление заметки
    "mcp__telegram-bot-tools__cancel_trigger",    # отмена триггера
    "mcp__telegram-bot-tools__set_persona",       # смена персоны
}
```

## Механизм

1. Claude вызывает тул → SDK перехватывает в `can_use_tool` callback
2. Callback отправляет inline-кнопки в Telegram: `[✅ Да] [❌ Нет]`
3. Пользователь жмёт кнопку → `callback_data` парсится кодом (не моделью)
4. `asyncio.Future` резолвится → SDK получает `PermissionResultAllow` или `PermissionResultDeny`
5. Модель получает результат тула или сообщение об отказе

Модель **не видит** ни кнопки, ни ответ — обойти невозможно.

## Что нужно реализовать

- `CONFIRM_REQUIRED_TOOLS` set в `session_manager.py`
- Расширить `_build_permission_callback()` — принять `bot`, `chat_id`, `pending_confirmations`
- `asyncio.Future` + таймаут (60 сек дефолт, настраиваемый)
- `CallbackQueryHandler` в `main.py` для `tool_allow:` / `tool_deny:` callback_data
- `pending_confirmations: dict[str, asyncio.Future]` — хранить в `SessionManager`
- Env var `TOOL_CONFIRM_TIMEOUT` (опционально)

## Нюансы

- **Таймаут**: если пользователь не ответит — Deny с сообщением "не ответил вовремя"
- **permission_mode**: в `bypassPermissions` callback не вызывается — конфирмация не сработает
- **Настраиваемость**: список тулов можно вынести в env var или конфиг
- **UX сообщения**: показывать human-readable описание действия, не raw tool name
