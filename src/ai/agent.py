"""Agent singleton factory for pydantic-ai."""

from pydantic_ai import Agent, RunContext

from .deps import BotDeps
from .prompts import build_system_prompt, AVAILABLE_PERSONAS, HIDDEN_PERSONAS, PERSONAS_DIR
from ..utils.config import Config
from ..utils.logger import get_logger

logger = get_logger(__name__)


def _log_loaded_personas() -> None:
    """Log which persona files are actually present on disk."""
    all_personas = {**AVAILABLE_PERSONAS, **HIDDEN_PERSONAS}
    loaded = []
    missing = []
    for name, (display_name, _desc) in all_personas.items():
        path = PERSONAS_DIR / f"{name}.md"
        hidden_tag = " [hidden]" if name in HIDDEN_PERSONAS else ""
        if path.exists():
            loaded.append(f"{name} ({display_name}{hidden_tag})")
        else:
            missing.append(f"{name} ({display_name}{hidden_tag})")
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
    def build_instructions(ctx: RunContext[BotDeps]) -> str:
        deps = ctx.deps
        # Expire cached ORM objects to ensure fresh data
        deps.user_repo.session.expire_all()
        user = deps.user_repo.get_user(deps.user_id)
        persona_name = user.persona if user and user.persona else "marta"
        memory_text = deps.memory_repo.get_memory_text(deps.user_id)
        prompt = build_system_prompt(
            user=user,
            memory_text=memory_text,
            persona_name=persona_name,
            marti_user_ids=deps.config.marti_user_ids,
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
