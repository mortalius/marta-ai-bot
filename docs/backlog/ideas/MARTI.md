# Hidden "Marti" Easter Egg Persona
> Status: done

## Description
Secret male persona "Марти" accessible only to specific user IDs configured via `MARTI_USER_IDS` env var. The agent keeps Marti's existence a secret but gradually "confesses" when an eligible user persistently asks about it.

## Implementation
- Persona file: `src/ai/personas/marti.md`
- Config: `MARTI_USER_IDS` env var → `config.marti_user_ids`
- Hidden persona registry: `HIDDEN_PERSONAS` dict in `src/ai/prompts.py`
- Secret instructions: `MARTI_SECRET_INSTRUCTIONS` injected into system prompt for eligible users
- `set_persona()` allows `"marti"` for eligible users; `list_personas()` does NOT show it
