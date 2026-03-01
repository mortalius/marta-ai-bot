# Async Tools Calling Synchronous DB — Event Loop Blocking
> Status: in-progress (superseded by [design_postgresql_migration.md](../../designdocs/design_postgresql_migration.md))

## Description

Many `@agent.tool` functions in `src/tools/mcp_tools.py` are declared as `async def` but call synchronous SQLAlchemy operations (via repository methods) directly. This blocks the asyncio event loop for the duration of each DB call.

In practice, SQLite queries are fast enough that this hasn't caused visible issues, but it's architecturally incorrect and could become a problem with:
- Slow queries or large datasets
- Migration to a network-based DB (PostgreSQL, MySQL)
- Multiple concurrent users hitting tools simultaneously

## Affected Tools

DB-only tools that perform synchronous repository calls inside `async def`:
- `remember_fact` — `memory_repo.add_memory()`
- `replace_memory` — `memory_repo.update_memory()`
- `create_trigger_reminder` / `create_trigger_task` — `trigger_repo.create_trigger()`
- `list_triggers` — `trigger_repo.get_active_triggers()`
- `cancel_trigger` — `trigger_repo.deactivate_trigger()`
- `set_timezone` — `user_repo.set_timezone()`
- `save_note` / `list_notes` / `delete_note` — `note_repo.*`

## Recommended Fix

Wrap synchronous DB calls in `asyncio.to_thread()` (or `loop.run_in_executor()`):

```python
@agent.tool
async def remember_fact(ctx: RunContext[BotDeps], fact: str) -> str:
    await asyncio.to_thread(ctx.deps.memory_repo.add_memory, ctx.deps.user_id, fact)
    return "Saved."
```

Alternatively, migrate to async SQLAlchemy (`AsyncSession` + `async_sessionmaker`) for a more comprehensive solution, though this requires changes across the entire repository layer.

## Scope

Low priority — current SQLite usage is fast enough. Becomes important if/when migrating to a network DB or if tool latency becomes noticeable.
