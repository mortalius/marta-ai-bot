# Pydantic AI — Reference Guide

> Context document for migration from claude-agent-sdk. Covers framework mechanics, patterns, and gotchas.
> Based on Pydantic AI v1.x (stable until v2, April 2026+).

## Core Concepts

- **Agent** — main abstraction. Lightweight Python object (not a subprocess). Reusable across runs.
- **Run** — a single `agent.run()` call. Includes full agent loop: LLM call → tool calls → results → LLM → ... until final text response.
- **RunContext** — dependency injection container passed to tools and dynamic prompts. Generic: `RunContext[MyDeps]`.
- **Toolset** — collection of tools (native functions, MCP servers, FastMCP in-process).

## Agent Loop

State machine on `pydantic-graph`:
`UserPromptNode` → `ModelRequestNode` → `CallToolsNode` → `End`

Cycles between `ModelRequestNode` and `CallToolsNode` until LLM produces output without tool calls.

### Controls

```python
from pydantic_ai.usage import UsageLimits

result = await agent.run(
    "prompt",
    usage_limits=UsageLimits(
        request_limit=10,         # max LLM round-trips
        tool_calls_limit=20,      # max total tool executions
        input_tokens_limit=50000,
        output_tokens_limit=10000,
    ),
)
```

### Manual Iteration

Full access to every step of the loop:

```python
from pydantic_graph import End

async with agent.iter("prompt", deps=my_deps) as agent_run:
    node = agent_run.next_node
    while not isinstance(node, End):
        # inspect, inject logic, skip nodes, bail out
        node = await agent_run.next(node)
    print(agent_run.result.output)
```

## Models & Providers

### Direct providers

```python
agent = Agent("anthropic:claude-sonnet-4-20250514")  # Anthropic direct
agent = Agent("openai:gpt-4o")                        # OpenAI direct
agent = Agent("google-gla:gemini-2.0-flash")           # Google Gemini
```

### OpenRouter

```python
from pydantic_ai.models.openrouter import OpenRouterModel, OpenRouterModelSettings

model = OpenRouterModel("anthropic/claude-sonnet-4-20250514")
settings = OpenRouterModelSettings(
    openrouter_models=["anthropic/claude-sonnet-4-20250514", "openai/gpt-4o"],  # fallback chain
    openrouter_reasoning={"effort": "high"},
)
agent = Agent(model, model_settings=settings)
```

Env var: `OPENROUTER_API_KEY`.

### OpenRouter gotchas

- **Streaming + tool calls broken** ([#1472](https://github.com/pydantic/pydantic-ai/issues/1472)): `run_stream()` stops after tool call. Non-streaming `run()` works.
- **Non-standard finish_reason** ([#2844](https://github.com/pydantic/pydantic-ai/issues/2844)): validation errors with some models.
- **Structured output unsupported** for some models ([#2976](https://github.com/pydantic/pydantic-ai/issues/2976)).

**Recommendation:** Use direct Anthropic provider for production. OpenRouter for cost optimization / model switching where streaming+tools not critical.

## System Prompt

### Static

```python
agent = Agent("anthropic:claude-sonnet-4-20250514", system_prompt="You are Marta...")
```

### Dynamic (recalculated each run)

```python
@agent.instructions
def build_prompt(ctx: RunContext[MyDeps]) -> str:
    return f"Persona: {ctx.deps.persona}\nMemory: {ctx.deps.memory_text}"
```

### Per-run override

```python
result = await agent.run("Hello", instructions="Be cheerful today", message_history=prev)
```

Key behavior: `instructions` **replaces** previous instructions in history. Old ones are stripped. Ideal for persona switching.

**Limitation:** Dynamic prompts evaluated once at run start, static for the duration of that run (including all tool call cycles).

## Tools

### Native tools with dependency injection

```python
from pydantic_ai import Agent, RunContext

agent = Agent("anthropic:claude-sonnet-4-20250514", deps_type=MyDeps)

@agent.tool
async def remember_fact(ctx: RunContext[MyDeps], fact: str) -> str:
    """Save a fact to user memory."""
    ctx.deps.memory_repo.add_fact(ctx.deps.user_id, fact)
    return "Saved"

@agent.tool(retries=3)
async def web_search(ctx: RunContext[MyDeps], query: str) -> str:
    """Search the web."""
    return await ctx.deps.search_client.search(query)
```

`RunContext` provides typed access to dependencies. No closures needed — DI pattern.

### Tool error handling

```python
from pydantic_ai import ModelRetry

@agent.tool
async def my_tool(ctx: RunContext[MyDeps], query: str) -> str:
    try:
        return await do_something(query)
    except SomeError:
        raise ModelRetry("Failed, please try different approach")  # sends feedback to LLM
```

### Tool timeout

```python
@agent.tool(timeout=30)  # seconds; on timeout, retry prompt sent to model
async def slow_tool(ctx: RunContext[MyDeps]) -> str: ...
```

### Gotcha: `max_retries` with parallel tool calls

Retry counter is shared across all parallel calls in a single step ([#2311](https://github.com/pydantic/pydantic-ai/issues/2311)). 3 parallel calls each failing once = limit hit.

## MCP Integration

### In-process FastMCP (zero network overhead)

```python
from pydantic_ai import Agent
from pydantic_ai.toolsets.fastmcp import FastMCPToolset
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("my-tools")

@mcp.tool()
def get_weather(city: str) -> str:
    """Get weather for a city."""
    return fetch_weather(city)

agent = Agent("anthropic:claude-sonnet-4-20250514", toolsets=[FastMCPToolset(mcp)])
```

### Stdio (subprocess)

```python
from pydantic_ai.mcp import MCPServerStdio

server = MCPServerStdio("python", args=["mcp_server.py"], timeout=10)
agent = Agent("openai:gpt-4o", toolsets=[server])
```

### HTTP (remote)

```python
from pydantic_ai.mcp import MCPServerStreamableHTTP

server = MCPServerStreamableHTTP("http://localhost:8000/mcp")
agent = Agent("openai:gpt-4o", toolsets=[server])
```

**FastMCPToolset limitation:** Does not support elicitation or sampling (standard `MCPServer` client does).

## Conversation History

### No built-in persistence — serialize/deserialize yourself

```python
from pydantic_ai.messages import ModelMessagesTypeAdapter

# After run — serialize to JSON
json_bytes = ModelMessagesTypeAdapter.dump_json(result.all_messages())
# Store json_bytes in DB

# Before next run — deserialize
messages = ModelMessagesTypeAdapter.validate_json(json_bytes)
result = await agent.run("Continue...", message_history=messages)
```

### No built-in context compaction

Claude-agent-sdk does auto-compaction. Pydantic AI does not. Options:

- `history_processors` — manipulate message history before sending to LLM
- Implement truncation / summarization yourself
- Simple windowing: slice `message_history[-N:]`

## Multimodal

```python
from pydantic_ai import Agent, BinaryContent, ImageUrl

agent = Agent("anthropic:claude-sonnet-4-20250514")

# Image from bytes (e.g., Telegram photo download)
result = await agent.run([
    "Describe this image",
    BinaryContent(data=photo_bytes, media_type="image/jpeg"),
])

# Image from URL
result = await agent.run([
    "What do you see?",
    ImageUrl(url="https://example.com/photo.jpg"),
])
```

Also: `AudioUrl`, `VideoUrl`, `DocumentUrl` + `BinaryContent` for all.

## Streaming

```python
# Text streaming
async with agent.run_stream("Tell me a story") as result:
    async for chunk in result.stream_text():
        print(chunk, end="", flush=True)

# Event-based streaming (tool calls, reasoning steps)
async for event in agent.run_stream_events("Hello"):
    # AgentStreamEvent objects with type discrimination
    ...
```

**Gotcha:** OpenRouter streaming + tools is broken ([#1472](https://github.com/pydantic/pydantic-ai/issues/1472)). Direct Anthropic streaming works fine.

## Cost & Usage Tracking

```python
result = await agent.run("Hello")
usage = result.usage()
# RunUsage(input_tokens=56, output_tokens=7, requests=1,
#          cache_creation_input_tokens=0, cache_read_input_tokens=0,
#          tool_calls=0)
```

USD cost estimation available via `genai-prices` dependency (included).

Usage limits double as guardrails — exceed = `UsageLimitExceeded` exception.

## Error Handling & Retries

- **HTTP retries:** Built on `httpx` + `tenacity`. Auto-retry for 429, 500, etc.
- **Tool retries:** `ModelRetry` exception + `@tool(retries=N)`.
- **Tool timeout:** `@tool(timeout=seconds)`.
- **Output validation retries:** If LLM output doesn't match Pydantic `output_type`, auto-retry with validation error message.

## Dependencies

Minimal install: `pip install pydantic-ai-slim[anthropic]`

Core deps: `pydantic>=2.10`, `httpx>=0.27`, `pydantic-graph`, `opentelemetry-api`, `genai-prices`, `griffe`.

No subprocess management, no filesystem session state, no CLI dependency.

## Key Gotchas Summary

| Issue | Description |
|---|---|
| OpenRouter + streaming + tools | Broken ([#1472](https://github.com/pydantic/pydantic-ai/issues/1472)). Use non-streaming or direct providers |
| No session persistence | DIY serialize/deserialize message history |
| No context compaction | DIY via `history_processors` or manual truncation |
| Dynamic prompts static within run | Evaluated once at `run()` start, not between tool call cycles ([#839](https://github.com/pydantic/pydantic-ai/issues/839)) |
| Parallel tool retries shared counter | `max_retries` shared across parallel calls in one step ([#2311](https://github.com/pydantic/pydantic-ai/issues/2311)) |
| Incomplete tool args at max_tokens | If response truncated mid-tool-call, args parsing fails ([#3118](https://github.com/pydantic/pydantic-ai/issues/3118)) |
| FastMCPToolset vs native tools DI | FastMCP tools don't receive `RunContext`. For DI use native `@agent.tool` or hybrid approach |
