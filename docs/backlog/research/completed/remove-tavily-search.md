# Remove Tavily Search
> Status: done — No longer relevant. Migrated to pydantic-ai with native @agent.tool; Tavily dependency is legacy.

## Description
Оценить, нужен ли Tavily для веб-поиска, если встроенных возможностей Claude Agent SDK (web_search) достаточно. Если да — убрать зависимость и упростить конфигурацию.

## Questions
- Какие запросы сейчас идут через Tavily?
- Есть ли кейсы, где Tavily даёт лучшие результаты, чем встроенный поиск?
- Экономия на API costs при отказе от Tavily?
