Generate a standalone HTML preview of the Telegram Mini App for visual evaluation in a browser.

## Instructions

1. Read the current webapp template: `src/webapp/templates/webapp.html`
2. Generate a single self-contained HTML file at `scripts/webapp-preview.html` that:
   - Copies ALL `<style>` blocks from the original template exactly as-is (do NOT modify CSS)
   - Copies ALL HTML structure (`#app`, tab bar, tab content containers) exactly as-is
   - Replaces `<script src="https://telegram.org/js/telegram-web-app.js">` with a mock:
     ```js
     window.Telegram = {
         WebApp: {
             initData: 'mock_init_data',
             ready: function() {},
             expand: function() {},
             showAlert: function(msg) { alert(msg); },
             showConfirm: function(msg, cb) { cb(confirm(msg)); },
             themeParams: {},
         }
     };
     ```
   - Replaces the `api()` function with a mock that returns test data (see below)
   - Shows `#app` immediately (skip loading screen auth flow)
   - Keeps all original rendering functions (`loadPersonas`, `loadTriggers`, `loadNotes`, `loadMemory`, `loadSettings`) and utilities (`escapeHtml`, `escapeAttr`, `formatDate`) unchanged
   - Adds a preview toolbar at the top with theme switcher (Light / Dark / TG Dark / TG iOS) and device frame toggle (Phone 390px / Full width)

3. The preview toolbar must:
   - Be fixed at top with dark background (#1a1a2e)
   - Apply themes by setting CSS variables on a `#webapp-root` wrapper element
   - Phone frame: max-width 390px, rounded border, shadow

4. Theme definitions to include:
   - **Light**: bg #ffffff, text #000000, hint #999999, button #3390ec, secondary-bg #f0f0f0
   - **Dark**: bg #1c1c1e, text #f5f5f5, hint #8e8e93, button #64b5f6, secondary-bg #2c2c2e
   - **TG Dark**: bg #18222d, text #f5f5f5, hint #708499, button #5288c1, secondary-bg #232e3c
   - **TG iOS**: bg #ffffff, text #000000, hint #8e8e93, button #007aff, secondary-bg #efeff4

## Test Data Requirements

Include realistic Russian-language test data covering all tabs:

**Personas** (5 items): Марта (current), Профессионал, Бунтарь, Философ, Хаос — each with a 1-sentence description matching the persona's style.

**Triggers** (4 items): mix of recurring and one-time, different fire counts, upcoming fire times. Examples: утреннее приветствие, напоминание о воде, вечерний дайджест, проверка PR.

**Notes** (5 items): varied topics — project ideas, recipe, book list, server config, fitness plan. Each with title, preview (truncated), and updated_at within last 2 weeks. Include at least one note_detail with multi-line content.

**Memory** (10-12 facts): realistic personal facts — profession, tools, timezone, preferences, hobbies, pets, languages, food preferences.

**Settings**: timezone pre-filled with Europe/Moscow.

## Important

- The generated file must work by simply opening it in a browser (`file://` protocol)
- All interactions (tab switching, persona selection, trigger deletion, note open/save/delete, fact deletion) must work with the mock data
- Do NOT add any external dependencies beyond the inline code
- Delete stale `scripts/webapp-preview.html` before writing the new one to ensure fresh content
