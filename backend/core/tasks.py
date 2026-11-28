"""Supervised fire-and-forget asyncio tasks.

``asyncio.create_task`` only keeps a *weak* reference to the task, so an un-referenced
background task can be garbage-collected mid-flight, and an exception inside it is only
reported (as "Task exception was never retrieved") when the task object is finalised.
``spawn`` keeps a strong reference until the task finishes and logs any failure immediately.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Coroutine, Optional

logger = logging.getLogger("agrm.tasks")

_background_tasks: set[asyncio.Task] = set()


def _on_done(task: asyncio.Task) -> None:
    _background_tasks.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("Background task %r failed: %r", task.get_name(), exc, exc_info=exc)


def spawn(coro: Coroutine[Any, Any, Any], *, name: Optional[str] = None) -> asyncio.Task:
    """Schedule ``coro`` on the running loop and keep it alive/observed until it completes."""
    task = asyncio.get_running_loop().create_task(coro, name=name)
    _background_tasks.add(task)
    task.add_done_callback(_on_done)
    return task


def active_task_count() -> int:
    return len(_background_tasks)
