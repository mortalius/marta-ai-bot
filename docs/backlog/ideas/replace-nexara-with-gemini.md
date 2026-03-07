# Замена Nexara на Gemini для транскрипции голосовых
> Status: done

## Description

Заменить Nexara API (`api.nexara.ru/api/v1/audio/transcriptions`) на Gemini для распознавания голосовых сообщений. Использовать ту же модель Gemini, которая уже есть в проекте.

## Затронутые файлы

- `src/bot/handlers.py` — вызов API транскрипции (строки ~219-298)
- `src/utils/config.py` — `nexara_api_key` → убрать, использовать существующий Gemini ключ
- `docs/config.md` — обновить переменные окружения
- `.env.example` — убрать `NEXARA_API_KEY`

## Заметки

- Gemini поддерживает audio input напрямую (multimodal)
- Можно отправлять аудио-файл и просить транскрибировать
- Убирается зависимость от отдельного сервиса
