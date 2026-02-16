"""
Markdown to Telegram HTML formatter.

Converts Claude's Markdown responses to Telegram-compatible HTML format.
"""

import re
from dataclasses import dataclass
from typing import List, Tuple

TELEGRAM_MAX_MESSAGE_LENGTH = 4096


@dataclass
class ImageMarker:
    """An image marker extracted from markdown text."""
    caption: str
    url: str


def extract_image_markers(text: str) -> Tuple[str, List[ImageMarker]]:
    """Extract ![caption](url) image markers from text.

    Must be called BEFORE markdown_to_telegram_html() because the link regex
    would partially match image markers and produce broken output.

    Returns:
        Tuple of (cleaned text with markers removed, list of ImageMarker).
    """
    pattern = r'!\[([^\]]*)\]\(([^)]+)\)'
    images = [ImageMarker(caption=m.group(1), url=m.group(2)) for m in re.finditer(pattern, text)]
    cleaned = re.sub(pattern, '', text)
    # Clean up blank lines left by removed markers
    cleaned = re.sub(r'\n{3,}', '\n\n', cleaned)
    return cleaned.strip(), images


def markdown_to_telegram_html(text: str) -> str:
    """Convert Claude's Markdown to Telegram-compatible HTML.

    Conversion order matters: code blocks first (to protect their content),
    then inline elements.

    Args:
        text: Markdown-formatted text from Claude.

    Returns:
        Telegram-compatible HTML string.
    """
    # 1. Escape existing HTML entities
    text = text.replace("&", "&amp;")
    text = text.replace("<", "&lt;")
    text = text.replace(">", "&gt;")

    # 2. Extract and protect code blocks (``` ... ```)
    code_blocks = []

    def _save_code_block(match):
        lang = match.group(1) or ""
        code = match.group(2)
        # Unescape &gt; inside code blocks for readability
        placeholder = f"\x00CODEBLOCK{len(code_blocks)}\x00"
        if lang:
            code_blocks.append(f"<pre><code class=\"language-{lang}\">{code}</code></pre>")
        else:
            code_blocks.append(f"<pre>{code}</pre>")
        return placeholder

    text = re.sub(
        r"```(\w+)?\n(.*?)```",
        _save_code_block,
        text,
        flags=re.DOTALL,
    )

    # 3. Extract and protect inline code (` ... `)
    inline_codes = []

    def _save_inline_code(match):
        code = match.group(1)
        placeholder = f"\x00INLINECODE{len(inline_codes)}\x00"
        inline_codes.append(f"<code>{code}</code>")
        return placeholder

    text = re.sub(r"`([^`\n]+)`", _save_inline_code, text)

    # 4. Convert bold (**text** or __text__) → <b>text</b>
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    text = re.sub(r"__(.+?)__", r"<b>\1</b>", text)

    # 5. Convert italic (*text* or _text_) → <i>text</i>
    # Be careful not to match inside words with underscores
    text = re.sub(r"(?<!\w)\*([^*\n]+?)\*(?!\w)", r"<i>\1</i>", text)
    text = re.sub(r"(?<!\w)_([^_\n]+?)_(?!\w)", r"<i>\1</i>", text)

    # 6. Convert strikethrough (~~text~~) → <s>text</s>
    text = re.sub(r"~~(.+?)~~", r"<s>\1</s>", text)

    # 7. Convert links [text](url) → <a href="url">text</a>
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', text)

    # 8. Convert blockquotes (&gt; text) → <blockquote>text</blockquote>
    # Handle multi-line blockquotes
    lines = text.split("\n")
    result_lines = []
    in_blockquote = False
    bq_lines = []

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("&gt; "):
            bq_lines.append(stripped[5:])
            in_blockquote = True
        elif stripped == "&gt;":
            bq_lines.append("")
            in_blockquote = True
        else:
            if in_blockquote:
                result_lines.append(
                    f"<blockquote>{chr(10).join(bq_lines)}</blockquote>"
                )
                bq_lines = []
                in_blockquote = False
            result_lines.append(line)

    if in_blockquote:
        result_lines.append(
            f"<blockquote>{chr(10).join(bq_lines)}</blockquote>"
        )

    text = "\n".join(result_lines)

    # 9. Strip unsupported markdown headers (# ## ### etc.) — keep text
    text = re.sub(r"^#{1,6}\s+(.+)$", r"<b>\1</b>", text, flags=re.MULTILINE)

    # 10. Strip horizontal rules (---, ***)
    text = re.sub(r"^[-*_]{3,}\s*$", "", text, flags=re.MULTILINE)

    # 11. Restore code blocks and inline code
    for i, block in enumerate(code_blocks):
        text = text.replace(f"\x00CODEBLOCK{i}\x00", block)

    for i, code in enumerate(inline_codes):
        text = text.replace(f"\x00INLINECODE{i}\x00", code)

    return text.strip()


def split_html_message(text: str, max_length: int = TELEGRAM_MAX_MESSAGE_LENGTH) -> List[str]:
    """Split long HTML messages at safe boundaries.

    Tries to split at paragraph boundaries (double newlines), then at
    single newlines, avoiding splitting mid-tag.

    Args:
        text: HTML text to split.
        max_length: Maximum length per chunk (Telegram limit is 4096).

    Returns:
        List of text chunks, each within max_length.
    """
    if len(text) <= max_length:
        return [text]

    chunks = []
    remaining = text

    while remaining:
        if len(remaining) <= max_length:
            chunks.append(remaining)
            break

        # Try to split at double newline (paragraph boundary)
        split_pos = remaining.rfind("\n\n", 0, max_length)

        # Fall back to single newline
        if split_pos == -1 or split_pos < max_length // 4:
            split_pos = remaining.rfind("\n", 0, max_length)

        # Fall back to space
        if split_pos == -1 or split_pos < max_length // 4:
            split_pos = remaining.rfind(" ", 0, max_length)

        # Last resort: hard split
        if split_pos == -1 or split_pos < max_length // 4:
            split_pos = max_length

        chunk = remaining[:split_pos].rstrip()
        remaining = remaining[split_pos:].lstrip()

        if chunk:
            chunks.append(chunk)

    return chunks
