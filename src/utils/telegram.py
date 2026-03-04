"""Shared Telegram message sending utilities."""

from typing import Optional

from telegram import Bot, MenuButtonWebApp, WebAppInfo
from telegram.error import BadRequest, Forbidden
from ..utils.formatter import markdown_to_telegram_html, split_html_message, extract_image_markers
from ..utils.logger import get_logger

logger = get_logger(__name__)


async def update_menu_button_emoji(bot: Bot, chat_id: int, persona: str, webapp_url: Optional[str]) -> None:
    """Update the Mini App menu button emoji to match the user's persona."""
    if not webapp_url:
        return
    from ..ai.prompts import PERSONAS
    emoji = PERSONAS[persona].emoji if persona in PERSONAS else "🌸"
    try:
        await bot.set_chat_menu_button(
            chat_id=chat_id,
            menu_button=MenuButtonWebApp(
                text=emoji,
                web_app=WebAppInfo(url=webapp_url),
            ),
        )
    except Exception as e:
        logger.warning(f"Failed to update menu button for chat {chat_id}: {e}")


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
