"""Logging utilities for the Telegram AI Bot."""

import logging
import sys
from typing import Optional
from pathlib import Path

# Register custom TRACE level (below DEBUG)
TRACE = 5
logging.addLevelName(TRACE, "TRACE")


def _trace(self, message, *args, **kwargs):
    if self.isEnabledFor(TRACE):
        self._log(TRACE, message, args, **kwargs)


logging.Logger.trace = _trace


class ColoredFormatter(logging.Formatter):
    """Custom formatter with color support for console output."""

    # ANSI color codes
    COLORS = {
        'TRACE': '\033[90m',      # Dark gray
        'DEBUG': '\033[36m',      # Cyan
        'INFO': '\033[32m',       # Green
        'WARNING': '\033[33m',    # Yellow
        'ERROR': '\033[31m',      # Red
        'CRITICAL': '\033[35m',   # Magenta
        'RESET': '\033[0m'        # Reset
    }

    def format(self, record: logging.LogRecord) -> str:
        """Format log record with colors.

        Args:
            record: Log record to format.

        Returns:
            Formatted log string with color codes.
        """
        # Add color to level name
        levelname = record.levelname
        if levelname in self.COLORS:
            record.levelname = (
                f"{self.COLORS[levelname]}{levelname}{self.COLORS['RESET']}"
            )

        # Format the message
        result = super().format(record)

        # Reset levelname for subsequent formatters
        record.levelname = levelname

        return result


class TelegramLogFilter(logging.Filter):
    """Cleans up noisy Telegram library log messages.

    - Transient network errors (disconnect, timeout): ERROR → concise WARNING
    - Shutdown noise (CancelledError): suppressed entirely
    """

    TRANSIENT_MARKERS = [
        "Server disconnected",
        "RemoteProtocolError",
        "ConnectTimeout",
        "ReadTimeout",
        "ConnectError",
        "NetworkError",
        "ConnectionResetError",
        "TimeoutError",
    ]

    SUPPRESS_MARKERS = [
        "CancelledError",
    ]

    def filter(self, record: logging.LogRecord) -> bool:
        msg = str(record.getMessage())

        # Suppress shutdown noise entirely
        for marker in self.SUPPRESS_MARKERS:
            if marker in msg:
                return False

        # Downgrade transient network errors to concise WARNING
        if record.levelno >= logging.ERROR:
            for marker in self.TRANSIENT_MARKERS:
                if marker in msg:
                    record.levelno = logging.WARNING
                    record.levelname = "WARNING"
                    record.msg = f"Telegram polling: transient network error ({marker}), retrying..."
                    record.args = None
                    record.exc_info = None
                    record.exc_text = None
                    return True

        return True


def setup_logger(
    name: str = "telegram_bot",
    level: str = "INFO",
    log_file: Optional[str] = None,
    enable_colors: bool = True
) -> logging.Logger:
    """Set up and configure logging for the entire application.

    Configures the root logger so all module loggers (src.bot.*, src.ai.*, etc.)
    inherit console and file handlers.

    Args:
        name: Logger name (unused, kept for compatibility).
        level: Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL).
        log_file: Optional path to log file. If provided, logs will be written to file.
        enable_colors: Whether to enable colored output for console logs.

    Returns:
        Configured root logger instance.
    """
    root_logger = logging.getLogger()

    # Prevent duplicate handlers
    if root_logger.handlers:
        return root_logger

    level_upper = level.upper()
    log_level = TRACE if level_upper == "TRACE" else getattr(logging, level_upper)
    root_logger.setLevel(log_level)

    # Format string
    format_string = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    date_format = "%Y-%m-%d %H:%M:%S"

    # Console handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(log_level)

    if enable_colors and sys.stdout.isatty():
        console_formatter = ColoredFormatter(format_string, datefmt=date_format)
    else:
        console_formatter = logging.Formatter(format_string, datefmt=date_format)

    console_handler.setFormatter(console_formatter)
    root_logger.addHandler(console_handler)

    # File handler (if log file is specified)
    if log_file:
        log_path = Path(log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)

        file_handler = logging.FileHandler(log_file, encoding='utf-8')
        file_handler.setLevel(log_level)

        file_formatter = logging.Formatter(format_string, datefmt=date_format)
        file_handler.setFormatter(file_formatter)
        root_logger.addHandler(file_handler)

    # Quiet noisy third-party loggers
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("telegram").setLevel(logging.WARNING)
    logging.getLogger("anthropic").setLevel(logging.WARNING)

    # Filter noisy Telegram library messages (transient errors + shutdown noise)
    logging.getLogger("telegram").addFilter(TelegramLogFilter())

    return root_logger


def get_logger(name: str = "telegram_bot") -> logging.Logger:
    """Get a logger instance.

    Args:
        name: Logger name. Defaults to "telegram_bot".

    Returns:
        Logger instance.
    """
    return logging.getLogger(name)


