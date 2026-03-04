"""Agent singleton factory for pydantic-ai."""

from pydantic_ai import Agent, RunContext

from .deps import BotDeps
from .prompts import build_system_prompt, AVAILABLE_PERSONAS, PERSONAS_DIR
from ..utils.config import Config
from ..utils.logger import get_logger

logger = get_logger(__name__)


def _log_loaded_personas() -> None:
    """Log which persona files are actually present on disk."""
    loaded = []
    missing = []
    for name, (display_name, _desc) in AVAILABLE_PERSONAS.items():
        path = PERSONAS_DIR / f"{name}.md"
        if path.exists():
            loaded.append(f"{name} ({display_name})")
        else:
            missing.append(f"{name} ({display_name})")
    logger.info("Loaded personas: %s", ", ".join(loaded))
    if missing:
        logger.warning("Missing persona files: %s", ", ".join(missing))


def create_agent(config: Config) -> Agent[BotDeps]:
    """Create the shared Agent singleton.

    Dynamic @agent.instructions reads persona + memory fresh on every run(),
    so persona/memory changes take effect immediately without session restart.
    """
    model = f"openrouter:{config.openrouter_model}"

    agent = Agent(
        model,
        deps_type=BotDeps,
        model_settings={
            "temperature": config.openrouter_temperature,
            "extra_body": {"reasoning": {"enabled": config.openrouter_reasoning}},
        },
    )

    @agent.instructions
    async def build_instructions(ctx: RunContext[BotDeps]) -> str:
        deps = ctx.deps
        user = await deps.user_repo.get_user(deps.user_id)
        persona_name = user.persona if user and user.persona else "marta"
        memory_text = await deps.memory_repo.get_memory_text(deps.user_id)

        # Fetch Narrative Memory
        narrative_text = None
        if hasattr(deps, 'narrative_repo') and deps.narrative_repo:
            narrative_text = await deps.narrative_repo.get_narrative_text(deps.user_id)

        # Fetch Episodic Memory (recent episodes)
        episodes = None
        if hasattr(deps, 'episode_repo') and deps.episode_repo:
            episodes = await deps.episode_repo.get_recent_episodes(
                deps.user_id, limit=deps.config.memory_episodic_max_in_prompt,
            )

        # Fetch Notes catalog (titles + labels for prompt injection)
        notes = None
        if hasattr(deps, 'note_repo') and deps.note_repo:
            notes = await deps.note_repo.get_user_notes(deps.user_id)

        prompt = build_system_prompt(
            user=user,
            memory_text=memory_text,
            persona_name=persona_name,
            narrative_text=narrative_text,
            episodes=episodes if episodes else None,
            notes=notes if notes else None,
        )
        logger.trace("System prompt for user %s (persona=%s):\n%s",
                      deps.user_id, persona_name, prompt)
        return prompt

    # Register all tools on the agent
    from ..tools.mcp_tools import register_tools
    register_tools(agent)

    _log_loaded_personas()
    logger.info(f"Agent created with model {model}")
    return agent
