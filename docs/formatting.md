# Response Formatting

**Files:** `src/utils/formatter.py`, `src/utils/telegram.py`

## Overview

Converts Claude's Markdown responses to Telegram-compatible HTML. Handles image markers, message splitting, and provides a shared utility for sending formatted messages.

## Pipeline

```
Agent response (Markdown)
  → extract_image_markers()     # Pull ![caption](url) markers
  → markdown_to_telegram_html() # Convert remaining MD to HTML
  → split_html_message()        # Split if > 4096 chars
  → send via Telegram API       # HTML mode, fallback to plain text
```

**Important**: `extract_image_markers()` MUST be called BEFORE `markdown_to_telegram_html()` because the link regex would partially match image markers and produce broken output.

## Functions

### extract_image_markers(text) → (cleaned_text, List[ImageMarker])

Extracts `![caption](url)` patterns. Returns cleaned text (markers removed, blank lines collapsed) and list of `ImageMarker(caption, url)`.

### markdown_to_telegram_html(text) → str

Conversion order (matters — code blocks first to protect content):

1. **Escape HTML entities**: `&` → `&amp;`, `<` → `&lt;`, `>` → `&gt;`
2. **Code blocks**: ` ```lang\n...\n``` ` → `<pre><code class="language-lang">...</code></pre>` (protected via placeholder)
3. **Inline code**: `` `text` `` → `<code>text</code>` (protected via placeholder)
4. **Bold**: `**text**` or `__text__` → `<b>text</b>`
5. **Italic**: `*text*` or `_text_` → `<i>text</i>` (word boundary aware)
6. **Strikethrough**: `~~text~~` → `<s>text</s>`
7. **Links**: `[text](url)` → `<a href="url">text</a>`
8. **Blockquotes**: `> text` (multi-line) → `<blockquote>text</blockquote>`
9. **Headers**: `# text` → `<b>text</b>` (stripped to bold)
10. **Horizontal rules**: `---`, `***` → removed
11. **Restore** code blocks and inline code from placeholders

### split_html_message(text, max_length=4096) → List[str]

Splits long messages at safe boundaries:
1. Double newline (paragraph boundary) — preferred
2. Single newline
3. Space
4. Hard split at max_length — last resort

Minimum split position: `max_length // 4` (avoids tiny first chunks).

## Shared Utility: send_formatted_message

`src/utils/telegram.py` — standalone async function for sending formatted messages outside of handler context (e.g., from trigger scheduler):

```python
async def send_formatted_message(bot: Bot, chat_id: int, text: str) → bool
```

1. Extract image markers
2. Format text → HTML → split → send chunks
3. On `Forbidden` (user blocked bot) → return `False`
4. On `BadRequest` → fallback to plain text
5. Send images with same 3-tier fallback (URL → bytes → link)

Returns `False` if user has blocked the bot.

## ImageMarker

```python
@dataclass
class ImageMarker:
    caption: str
    url: str
```

## Menu Button Emoji Update

`src/utils/telegram.py` also contains a utility for updating the Mini App menu button emoji per-user:

```python
async def update_menu_button_emoji(bot: Bot, chat_id: int, persona: str, webapp_url: Optional[str]) → None
```

Sets the Telegram `MenuButtonWebApp` text to the persona's emoji (from `PERSONAS[persona].emoji` in `src/ai/prompts.py`). No-ops if `webapp_url` is `None`. Logs a warning on failure without raising.

## Gotchas

- **Order matters**: Image extraction must happen before HTML conversion
- **Code block protection**: Uses null-byte placeholders (`\x00CODEBLOCK0\x00`) to prevent conversion inside code
- **Inline code in one line only**: Backtick matching excludes newlines (`[^`\n]+`)
- **Italic word boundary**: `*text*` only matches at word boundaries to avoid false positives in paths/URLs
- **Telegram 4096 limit**: Messages exceeding this are split; each chunk sent as separate message
- **HTML fallback**: If Telegram rejects HTML (malformed tags), falls back to plain text
