# Trigger Budget Limits
> Status: open

## Description

Две env переменные парсятся в Config, но нигде не используются:

- **`TRIGGER_AGENT_MAX_BUDGET_USD`** (`trigger_agent_max_budget_usd`, default `0.10`) — максимальный бюджет на один запуск trigger-агента
- **`TRIGGER_DAILY_BUDGET_USD`** (`trigger_daily_budget_usd`, default `2.0`) — дневной лимит расходов на все триггеры

## TODO

1. В `TriggerScheduler._fire_trigger()` передавать `trigger_agent_max_budget_usd` в `UsageLimits(request_tokens_limit=...)` или аналогичный механизм pydantic-ai
2. В `TriggerScheduler._run_loop()` считать суммарные расходы за день (нужен трекинг usage) и останавливать триггеры при превышении `trigger_daily_budget_usd`
3. Для дневного бюджета потребуется хранить/аккумулировать cost per trigger run — возможно новое поле в `TriggerHistory` или отдельная таблица
