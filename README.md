# Marta AI Bot

Персональный AI-ассистент в Telegram с многослойной памятью, сменными персонами, календарём, заметками и Mini App.

## Стек

- **Python** + **pydantic-ai** — AI-агент с 20+ инструментами
- **OpenRouter** — LLM-провайдер (модель настраивается)
- **PostgreSQL** — база данных (asyncpg)
- **python-telegram-bot** — Telegram Bot API
- **Flask** — админка + API для Mini App
- **Vanilla JS** + **Tailwind CSS** — фронтенд Mini App
- **Docker** + **Railway** — деплой

## Запуск

```bash
uv venv .venv && source .venv/bin/activate
uv pip install -r requirements.txt
cp .env.example .env  # заполнить токены
python -m src.main
```

## Лицензия

MIT
