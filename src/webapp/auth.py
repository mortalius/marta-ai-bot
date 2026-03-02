"""Telegram WebApp initData HMAC validation."""

import hashlib
import hmac
import json
import time
from urllib.parse import parse_qs


def validate_init_data(
    init_data_raw: str, bot_token: str, max_age_seconds: int = 86400
) -> dict | None:
    """Validate Telegram WebApp initData string.

    Follows the official Telegram verification algorithm:
    https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app

    Args:
        init_data_raw: Raw initData query string from Telegram.WebApp.initData.
        bot_token: Bot token for HMAC verification.
        max_age_seconds: Maximum allowed age of auth_date (default 24h).

    Returns:
        Parsed data dict if valid, None if invalid.
    """
    if not init_data_raw or not bot_token:
        return None

    parsed = parse_qs(init_data_raw, keep_blank_values=True)
    # Flatten single-value lists
    data = {k: v[0] for k, v in parsed.items()}

    received_hash = data.pop("hash", None)
    if not received_hash:
        return None

    # Build data-check-string: sorted key=value pairs joined by \n
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))

    # secret_key = HMAC-SHA256("WebAppData", bot_token)
    secret_key = hmac.new(
        b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256
    ).digest()

    # computed_hash = HMAC-SHA256(secret_key, data_check_string)
    computed_hash = hmac.new(
        secret_key, check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(computed_hash, received_hash):
        return None

    # Check freshness
    auth_date = data.get("auth_date")
    if auth_date and max_age_seconds > 0:
        try:
            if time.time() - int(auth_date) > max_age_seconds:
                return None
        except (ValueError, TypeError):
            return None

    # Parse user JSON
    user_str = data.get("user")
    if user_str:
        try:
            data["user"] = json.loads(user_str)
        except (json.JSONDecodeError, TypeError):
            pass

    return data
