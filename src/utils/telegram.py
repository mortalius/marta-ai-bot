"""Shared Telegram message sending utilities."""

from telegram import Bot
from telegram.error import BadRequest, Forbidden
from ..utils.formatter import markdown_to_telegram_html, split_html_message, extract_image_markers
from ..utils.logger import get_logger

logger = get_logger(__name__)


async def send_formatted_message(bot: Bot, chat_id: int, text: str) -> bool:
    """Format markdown text and send to user via bot.send_message().
    Returns False if user has blocked the bot (Forbidden)."""
    cleaned, images = extract_image_markers(text)
    if cleaned.strip():
        formatted = markdown_to_telegram_html(cleaned)
        for chunk in split_html_message(formatted):
            try:
                await bot.send_message(chat_id=chat_id, text=chunk, parse_mode="HTML")
            except Forbidden:
                logger.warning(f"User {chat_id} blocked bot")
                return False
            except (BadRequest, Exception):
                try:
                    for plain in split_html_message(cleaned):
                        await bot.send_message(chat_id=chat_id, text=plain)
                except Forbidden:
                    return False
                break
    for img in images:
        try:
            await bot.send_photo(chat_id=chat_id, photo=img.url, caption=img.caption)
        except Exception:
            try:
                import httpx
                async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
                    resp = await client.get(img.url)
                    resp.raise_for_status()
                    await bot.send_photo(chat_id=chat_id, photo=resp.content, caption=img.caption)
            except Exception:
                await bot.send_message(chat_id=chat_id,
                    text=f'<a href="{img.url}">{img.caption or "Image"}</a>', parse_mode="HTML")
    return True
