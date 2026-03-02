# Telegram Mini App для управления ботом
> Status: in-progress

## Description

Добавить Telegram Mini App (WebApp) — веб-интерфейс внутри Telegram для управления ботом без текстовых команд. Открывается через Menu Button рядом с полем ввода.

## Функции

- Переключение персоны (карточки с описаниями)
- Управление триггерами (список, создание, отмена)
- Заметки (просмотр, редактирование, удаление)
- Настройки (таймзона)
- Просмотр/очистка памяти

## Реализация

- Фронтенд: lightweight SPA (React/Vue или plain HTML + Telegram WebApp JS SDK)
- Бэкенд: API эндпоинты в существующем Flask app (`src/admin/`)
- Аутентификация: валидация `initData` через HMAC (Telegram подписывает данные bot token'ом)
- Регистрация: `/setmenubutton` через BotFather
