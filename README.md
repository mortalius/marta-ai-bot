<div align="center">

<img src="src/ai/personas/marta_512.png" width="128" height="128" style="border-radius: 50%;" alt="Marta">

# Marta AI

**Персональный AI-ассистент в Telegram**

Многослойная память · Сменные персоны · Календарь · Заметки · Mini App

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-3776AB?logo=python&logoColor=white)](https://python.org)
[![pydantic-ai](https://img.shields.io/badge/pydantic--ai-agent-E92063?logo=pydantic&logoColor=white)](https://ai.pydantic.dev)
[![Telegram Bot](https://img.shields.io/badge/Telegram-Bot-26A5E4?logo=telegram&logoColor=white)](https://core.telegram.org/bots)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

</div>

---

## Возможности

| | |
|---|---|
| **AI-агент** | 20+ инструментов — веб-поиск, погода, YouTube, память, календарь, заметки |
| **Память** | 4 слоя: рабочая → нарративная → эпизодическая → семантическая. Фоновая рефлексия и консолидация |
| **Персоны** | 6 переключаемых характеров с уникальным стилем общения |
| **Календарь** | События, напоминания, автозадачи с cron-расписанием |
| **Заметки** | Текстовое хранилище с лейблами — доступно и боту, и пользователю |
| **Голос и фото** | Транскрипция голосовых + анализ изображений через мультимодальную модель |
| **Mini App** | Полноценный веб-интерфейс внутри Telegram |

## Персоны

<div align="center">

| <img src="src/ai/personas/marta_512.png" width="64"><br>🌸 **Марта** | <img src="src/ai/personas/marti_512.png" width="64"><br>🎩 **Марти** | <img src="src/ai/personas/rebel_512.png" width="64"><br>🔥 **Бунтарка** | <img src="src/ai/personas/philosopher_512.png" width="64"><br>🦉 **Философ** | <img src="src/ai/personas/professional_512.png" width="64"><br>💼 **Профессионал** | <img src="src/ai/personas/chaos_512.png" width="64"><br>⚡ **Хаос** |
|:---:|:---:|:---:|:---:|:---:|:---:|
| Тёплая, дружелюбная | Уверенный, спокойный | Дерзкая, ироничная | Глубокая, рефлексивная | Точная, эффективная | Гиперактивная, creative |

</div>

## Стек

**Backend:** Python · pydantic-ai · python-telegram-bot · Flask · SQLAlchemy 2.0 · PostgreSQL (asyncpg)
<br>**Frontend:** Vanilla JS (ES modules) · Tailwind CSS · Telegram WebApp SDK
<br>**LLM:** OpenRouter (модель настраивается через env)

## Быстрый старт

```bash
cp .env.example .env  # заполнить токены
docker compose up -d
```

> Подробности по переменным окружения — в [`.env.example`](.env.example)
