import asyncio
import logging

import pytest

from backend.core import tasks


@pytest.mark.asyncio
async def test_spawn_keeps_reference_until_done_then_releases():
    gate = asyncio.Event()

    async def work():
        await gate.wait()
        return 42

    before = tasks.active_task_count()
    t = tasks.spawn(work(), name="unit")
    assert tasks.active_task_count() == before + 1
    gate.set()
    assert await t == 42
    await asyncio.sleep(0)  # let the done-callback run
    assert tasks.active_task_count() == before


@pytest.mark.asyncio
async def test_spawn_logs_exceptions(caplog):
    async def boom():
        raise RuntimeError("kaboom")

    with caplog.at_level(logging.ERROR, logger="agrm.tasks"):
        t = tasks.spawn(boom(), name="exploder")
        await asyncio.gather(t, return_exceptions=True)
        await asyncio.sleep(0)
    assert any("exploder" in r.getMessage() and "kaboom" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_spawn_cancelled_task_is_silent(caplog):
    async def forever():
        await asyncio.sleep(60)

    with caplog.at_level(logging.ERROR, logger="agrm.tasks"):
        t = tasks.spawn(forever(), name="sleeper")
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        await asyncio.sleep(0)
    assert not caplog.records
