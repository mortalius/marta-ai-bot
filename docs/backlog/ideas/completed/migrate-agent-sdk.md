# Migrate from claude-agent-sdk to multi-LLM Agent SDK
> Status: done

## Problem

`claude-agent-sdk` runs Claude Code as subprocess and injects uncontrollable context into API messages (`<system-reminder>` with CLAUDE.md, git status, skills, Claude Code identity). No SDK option (`setting_sources`, `system_prompt`, `cwd`) fully prevents this. Agent also exposes dangerous built-in tools (Task→Bash bypass).

## Goal

Replace SDK layer with a framework that:
- Gives full control over system prompt (no hidden injections)
- Supports multiple LLM providers natively (Claude, OpenAI, Gemini, etc.)
- Supports MCP tools
- Supports conversation sessions (persist/resume)
- Supports streaming responses

## Candidates

1. **Pydantic AI** — native multi-LLM, MCP, type-safe tools, large community

## Context

- Full project docs in `docs/` (13 spec files), architecture in `CLAUDE.md`
- All bot logic (handlers, commands, database, prompts, admin) is SDK-independent

@../research/completed/pydantic-ai-reference.md
