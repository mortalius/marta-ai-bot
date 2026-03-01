"""Per-user asyncio locks for serializing memory-mutating tool operations.

Prevents race conditions when pydantic-ai runs concurrent tool calls
for the same user (e.g., get_memory + remember_fact in parallel).
"""

import asyncio

_user_locks: dict[int, asyncio.Lock] = {}


def get_user_lock(user_id: int) -> asyncio.Lock:
    """Get or create a per-user lock for serializing memory-mutating operations."""
    if user_id not in _user_locks:
        _user_locks[user_id] = asyncio.Lock()
    return _user_locks[user_id]
