Generate a standalone HTML preview of the Telegram Mini App for visual evaluation in a browser.

## Instructions

1. Read the current webapp template: `src/webapp/templates/webapp.html`
2. Generate a single self-contained HTML file at `scripts/webapp-preview.html` that:
   - Copies ALL styles and HTML structure from the original template exactly as-is
   - Copies the Tailwind CSS CDN script and tailwind.config from the original
   - Copies Google Fonts links (Inter, JetBrains Mono) from the original
   - Replaces `<script src="https://telegram.org/js/telegram-web-app.js">` with a mock Telegram WebApp API
   - Replaces the `api()` function with a mock that returns test data (see below)
   - Shows `#app` immediately (skip loading screen auth flow)
   - Keeps all original rendering functions and utilities unchanged
   - Adds a preview toolbar at the top with device frame toggle (Phone 390px / Full width)

3. The preview toolbar must:
   - Be fixed at top with dark background (#1a1a2e)
   - Phone frame: max-width 390px, rounded border, shadow

## Test Data Requirements

Include realistic Russian-language test data covering all tabs:

**User info (api/me)**: first_name "Дмитрий", persona "marta", timezone "Europe/Moscow", total_messages 1500.

**Personas** (5 items): Марта (current), Профессионал, Бунтарь, Философ, Хаос — each with a 1-sentence description matching the persona's style.

**Triggers** (4 items): mix of recurring and one-time, different fire counts, upcoming fire times.

**Notes** (5 items): varied topics with title, preview, and updated_at. Include note_detail with multi-line content.

**Memory** (10-12 facts): realistic personal facts.

**Settings**: timezone pre-filled with Europe/Moscow.

## Important

- The generated file must work by simply opening it in a browser (`file://` protocol)
- All interactions must work with the mock data
- Do NOT add external dependencies beyond what's in the original template
- Delete stale `scripts/webapp-preview.html` before writing the new one
