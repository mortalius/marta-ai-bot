# Lessons Learned

Краткие заметки о допущенных ошибках и правильных подходах. Цель — не повторять одни и те же промахи.

**Формат записи:**

```
### <Краткое описание>
- **Ошибка:** что было сделано неправильно
- **Правильный подход:** как нужно было сделать
- **Контекст:** в каком файле / системе это произошло (опционально)
```

---

<!-- Добавляй новые записи ниже этой линии, самые свежие — сверху -->

### OpenRouter audio input: base64 only, no URL support
- **Ошибка:** Можно предположить, что аудио передаётся по URL (как изображения). На самом деле OpenRouter Audio docs: "Audio files must be base64-encoded - direct URLs are not supported for audio content."
- **Правильный подход:** Всегда base64-encode аудио-файлы для `input_audio` content part. Формат: `{"type": "input_audio", "input_audio": {"data": "<b64>", "format": "ogg"}}`. Поддерживаемые форматы: wav, mp3, ogg, flac, aac, m4a и др.
- **Контекст:** `src/bot/handlers.py` (`_transcribe_audio`)

### Telegram user_id не вмещается в INTEGER (int32)
- **Ошибка:** `user_id` был `INTEGER` (max 2,147,483,647). Реальные Telegram user ID (e.g. 5257291845) превышают int32 range → `asyncpg.exceptions.DataError: value out of int32 range`.
- **Правильный подход:** Использовать `BIGINT` / `BigInteger` для всех `user_id` колонок (PK + FK). Telegram не гарантирует что user ID поместится в int32.
- **Контекст:** `src/database/models.py`, `src/database/schema.sql`

### Cron-выражения для триггеров — в LOCAL timezone, fire_at_iso не нужен для recurring
- **Ошибка:** Docstring говорил крон в UTC, `_compute_next_fire` интерпретировал в local. Агент путался, первый запуск шёл по `fire_at_iso` (UTC), все последующие — из крона (local). Получался сдвиг на UTC offset при первом запуске.
- **Правильный подход:** Для recurring триггеров `fire_at_iso` не нужен — `next_fire_at` всегда вычисляется из крона через croniter с user_tz. `fire_at_iso` только для one-shot. Общая функция `_compute_next_fire_from_cron()` используется и при создании, и в scheduler'е.
- **Контекст:** `src/tools/mcp_tools.py` (`_validate_and_create_trigger`, `_compute_next_fire_from_cron`), `src/services/trigger_scheduler.py` (`_compute_next_fire`), `src/ai/prompts.py`

### Webapp persona switch: нужен тот же флоу что в чате
- **Ошибка:** Webapp `POST /api/personas` обновлял только `user.persona` в БД. Хотя `build_instructions` читает новую персону из БД, старая history (полная ответов предыдущей персоны) сильно влияет на модель — она продолжает в старом стиле. В чате `set_persona` tool дополнительно вызывает `mark_context_init` → `initialize_session_with_context` (summary → clear history → init новой персоной → сообщение пользователю).
- **Правильный подход:** Любой путь смены персоны (чат, webapp, будущие) должен вызывать context preservation. Передать `agent_service` в Flask и вызывать тот же `initialize_session_with_context` через `run_coroutine_threadsafe`.
- **Контекст:** `src/webapp/routes.py`, `src/tools/mcp_tools.py` (set_persona), `src/services/agent_service.py`

### CDN-скрипты не работают в Telegram WebView — бандли локально
- **Ошибка:** Подключал `marked.js` через CDN (`cdn.jsdelivr.net`). В обычном браузере работает, но в Telegram Mini App (WebView) скрипт молча не загружался — `window.marked` оставался `undefined`. Пробовал ESM import (статический и динамический) — тоже блокируется.
- **Правильный подход:** Для JS-библиотек в Telegram Mini App — скачивать UMD-бандл и класть в `static/js/` как локальный файл. Telegram WebView может блокировать или не загружать CDN-скрипты без видимых ошибок. Tailwind CDN работает (видимо, в whitelist), но другие CDN — не гарантировано.
- **Контекст:** `src/webapp/templates/webapp.html`, `src/webapp/static/js/marked.umd.js`

### Dataclass field ordering: defaults must come after non-defaults
- **Ошибка:** При добавлении `event_repo: Any = None` в середину `BotDeps` dataclass, оно попало перед полем `config: Config` (без default). Python dataclass выбросил `TypeError: non-default argument 'config' follows default argument`.
- **Правильный подход:** Всегда добавлять optional fields (с default=None) **после** всех required fields в dataclass. Группировать optional поля вместе.
- **Контекст:** `src/ai/deps.py` — `BotDeps` dataclass

### YAML list items с двоеточиями парсятся как dict
- **Ошибка:** Строка `- Структурированная подача: списки, пункты, выводы` в YAML list превращается в `{"Структурированная подача": "списки, пункты, выводы"}` вместо строки. Pydantic выбрасывает `string_type` validation error.
- **Правильный подход:** Всегда оборачивать в кавычки YAML list items, содержащие двоеточие: `- "Структурированная подача: списки, пункты, выводы"`.
- **Контекст:** `src/ai/personas/*.yaml` — style bullets

### WebAppInfo deep links: start_param не работает
- **Ошибка:** `WebAppInfo(url="...?startapp=note_42")` — ожидали что `tg.initDataUnsafe.start_param` будет заполнен. На деле `start_param` заполняется **только** при открытии через `t.me/bot?startapp=xxx`, а `WebAppInfo` открывает URL напрямую — параметр игнорируется.
- **Правильный подход:** Для deep link через `WebAppInfo` использовать URL hash (`#note_42`) и читать `window.location.hash` в JS. Проверять оба варианта: hash (для кнопок) и `start_param` (для t.me ссылок).
- **Контекст:** `src/tools/mcp_tools.py` (`generate_note_link`), `src/webapp/templates/webapp.html` (`init()`)

### При переименовании tool — обновить progress_tracker.py
- **Ошибка:** Переименовали `save_note` → `add_note` в `mcp_tools.py`, но забыли обновить ключ в `TOOL_EMOJI_MAP` в `progress_tracker.py`. Новый тул показывал дефолтный emoji 🔧 вместо 📝.
- **Правильный подход:** При переименовании или добавлении новых tools — всегда проверять `progress_tracker.py` и `docs/progress-tracking.md`.
- **Контекст:** `src/services/progress_tracker.py`, `src/tools/mcp_tools.py`

### toggleProfilePersona: двойной вызов toggle для ре-рендера

- **Ошибка:** В `handlePersonaTap()` для ре-рендера списка персон использовался хак: `toggleProfilePersona()` вызывался дважды с промежуточным сбросом флага. Первый вызов переключал `profilePersonaExpanded` в `false`, попадая в ветку `else`, которая сбрасывала `expandedPersonaKey = null` — выбранная персона терялась.
- **Правильный подход:** Вынести логику рендеринга в отдельную функцию (`renderPersonaList()`) и вызывать её напрямую, не трогая toggle-флаг.
- **Контекст:** `src/webapp/templates/webapp.html` — Profile screen, persona selection

### sendMessageDraft требует forum topic mode
- **Ошибка:** Предположить, что `sendMessageDraft` работает для всех ботов. На самом деле Telegram Bot API docs говорят: "supported only for bots with forum topic mode enabled".
- **Правильный подход:** Всегда иметь fallback на `editMessageText` при реализации стриминга через `sendMessageDraft`. Класс `StreamingResponder` автоматически переключается на edit-based подход при первом же сбое draft-API.
- **Контекст:** `src/services/streaming_responder.py`

### pydantic-ai run_stream_events() — типы событий
- **Ошибка:** Предполагать имена типов событий без проверки. В pydantic-ai 1.60.0 события стриминга — это `PartDeltaEvent` (с `delta: TextPartDelta`) и `FunctionToolCallEvent` (с `part: ToolCallPart`), а финальный результат — `AgentRunResultEvent` (с `result: AgentRunResult`). Все из `pydantic_ai.messages`, кроме `AgentRunResultEvent` из `pydantic_ai`.
- **Правильный подход:** Проверить типы через `dataclasses.fields()` и `inspect.signature()` перед написанием кода.
- **Контекст:** `src/services/agent_service.py` — `_process_streaming()`

### Flask Blueprint: одна DB-сессия на request через `g` + `teardown_request`
- **Ошибка:** Каждый endpoint создавал свою DB-сессию через `_get_db_session()` и закрывал в `try/finally`. При наличии `before_request` hook, который тоже открывал сессию для проверки пользователя, получалось 2+ сессии на один HTTP-запрос и дублирование User-запроса.
- **Правильный подход:** Lazy-создавать сессию в `g.db` через `_get_db()`, переиспользовать во всех endpoints, закрывать в `teardown_request`. Объект User из `before_request` сохранять в `g.db_user` чтобы endpoints не делали повторный запрос.
- **Контекст:** `src/webapp/routes.py` — Flask Blueprint для Mini App

### CSP и inline scripts/styles в single-file HTML
- **Ошибка:** Может показаться, что `'unsafe-inline'` в CSP можно убрать, т.к. `<style>` и `<script>` теги не являются inline-атрибутами. Но `onclick="..."` handlers в динамически генерируемом HTML — это inline scripts, они требуют `'unsafe-inline'`.
- **Правильный подход:** Для single-file SPA с динамическим HTML через `innerHTML` и `onclick` — `'unsafe-inline'` в `script-src` необходим. Убрать можно только при переходе на `addEventListener` + nonce-based CSP.
- **Контекст:** `src/webapp/routes.py`, `src/webapp/templates/webapp.html`

### API field names: backend vs frontend mismatch
- **Ошибка:** Backend API (`/webapp/api/me`) возвращает `total_messages`, а фронтенд обращался к `currentUser.message_count`. Поле молча возвращало 0, баг незаметен визуально.
- **Правильный подход:** При добавлении нового UI, который читает API-данные — сначала проверить точные имена полей в `routes.py`, не полагаться на догадки. Использовать fallback: `currentUser.total_messages || currentUser.message_count`.
- **Контекст:** `src/webapp/routes.py` (api_me), `src/webapp/templates/webapp.html` (Profile screen)

### ES Module split: Flask Blueprint static files need auth bypass
- **Ошибка:** При добавлении `static_folder` к Flask Blueprint, `before_request` хук пытается валидировать `X-Init-Data` для запросов к `/static/*` (CSS/JS файлы). Браузер не отправляет кастомные заголовки для `<script src>` и `<link href>` — запросы фейлятся с 401.
- **Правильный подход:** Добавить `"webapp.static"` в список пропускаемых endpoints в `before_request`. Это стандартное имя endpoint для Blueprint static: `{blueprint_name}.static`.
- **Контекст:** `src/webapp/routes.py` (authenticate_and_check_approval)

### WebApp blueprint в admin app не получает все config-ключи
- **Ошибка:** Когда `WEBAPP_PORT` не задан, webapp blueprint встраивается в admin Flask app. Но `admin/app.py:create_app()` не передавал `AGENT_SERVICE` в config. Результат: `_trigger_context_preservation` всегда получал `None` и молча пропускал context preservation при смене персоны из WebApp.
- **Правильный подход:** При добавлении нового config-ключа в webapp routes, проверить ОБА пути создания Flask app: standalone (`webapp/__init__.py`) и embedded в admin (`admin/app.py`). Оба должны получать одинаковые ключи.
- **Контекст:** `src/admin/app.py`, `src/webapp/routes.py` (_trigger_context_preservation)

### Дублирование промптов при смене персоны
- **Ошибка:** `set_persona` tool возвращал полный промпт трансформации как tool result (агент отвечал пользователю), а затем `initialize_session_with_context` отправлял второе сообщение с почти идентичным промптом. Пользователь получал два сообщения о трансформации.
- **Правильный подход:** Единый промпт трансформации (`build_context_init_prompt`) только в `initialize_session_with_context`. Tool return — краткий факт переключения. Не дублировать логику отправки сообщений пользователю.
- **Контекст:** `src/tools/mcp_tools.py` (set_persona), `src/services/agent_service.py` (build_context_init_prompt)
