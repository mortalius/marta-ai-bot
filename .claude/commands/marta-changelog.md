Сгенерировать краткий changelog для пользователей на русском из git-истории.

## Steps

1. **Find tag range**: Run `git tag --sort=-creatordate | head -5`.
   - If 2+ tags exist: changelog = changes between the two most recent tags (`git log <prev-tag>..<latest-tag> --oneline`)
   - If 1 tag exists: changelog = changes from that tag to HEAD (`git log <tag>..HEAD --oneline`)
   - If no tags: use the last 20 commits

2. **Gather changes**: Run `git log <range> --oneline` and `git diff <range> --stat -- src/` to see which source files changed.

3. **Read modified source files** if needed to understand the scope of changes (focus on `src/` — ignore docs, configs, tests).

4. **Generate changelog** following these rules:

### Format rules

- **Language**: Russian
- **Tone**: casual, friendly, short — as if writing a Telegram channel post for users
- **Focus**: user-visible functionality changes only (new features, changed behavior, fixed bugs users would notice)
- **Ignore**: refactoring, docs updates, code style, internal improvements, dependency bumps — unless they affect user experience
- **Length**: 3-7 bullet points max. One line per item. No headers, no version numbers.
- **Style**: start each bullet with an emoji that fits the change type (✨ new, 🔧 fix, 🎨 UI, ⚡ perf, etc.)

### If no significant user-facing changes

Don't list technical details. Instead, write a single short informal line like:
- "Подкрутили гайки, устранили старые баги, добавили новые 🔧"
- "Внутренняя перестройка — снаружи всё по-прежнему, но внутри стало лучше ✨"
- or similar humorous one-liner

5. **Output** the changelog text directly — no file is created, just print to the conversation.
