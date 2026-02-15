# Logging

**File:** `src/utils/logger.py`

## Overview

Centralized logging with colored console output and optional file logging. Configures the root logger so all module loggers (`src.bot.*`, `src.ai.*`, etc.) inherit handlers.

## Setup

```python
setup_logger(name="telegram_bot", level="INFO", log_file=None, enable_colors=True)
```

Called once in `main.py` → `TelegramAIBot.initialize()` after config is loaded.

## Handlers

### Console Handler
- Output: `sys.stdout`
- Colored output when `enable_colors=True` and `sys.stdout.isatty()`
- Falls back to plain formatter in non-TTY environments (e.g., Docker, pipes)

### File Handler (optional)
- Enabled when `log_file` is set (default: `logs/telegram_bot.log`)
- Creates parent directories automatically (`Path.mkdir(parents=True)`)
- UTF-8 encoding
- No rotation (basic `FileHandler`)

## Format

```
2025-01-15 12:30:45 - src.bot.handlers - INFO - Received message from user 123
```

Pattern: `%(asctime)s - %(name)s - %(levelname)s - %(message)s`

## Colors (console only)

| Level | Color |
|---|---|
| DEBUG | Cyan |
| INFO | Green |
| WARNING | Yellow |
| ERROR | Red |
| CRITICAL | Magenta |

## Suppressed Loggers

Third-party loggers set to WARNING to reduce noise:
- `httpx`
- `httpcore`
- `telegram` (python-telegram-bot)

## Usage in Modules

```python
from ..utils.logger import get_logger
logger = get_logger(__name__)

logger.info("Message")
logger.error("Error", exc_info=True)
```

## Configuration

| Env Var | Default | Notes |
|---|---|---|
| `LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `LOG_FILE` | `logs/telegram_bot.log` | Set to empty to disable file logging |

## Gotchas

- **Duplicate handler prevention**: `setup_logger()` checks `root_logger.handlers` — won't add handlers if already configured
- **No log rotation**: File grows indefinitely — add external rotation (logrotate) in production
- **`name` parameter unused**: Kept for compatibility but configures root logger regardless
