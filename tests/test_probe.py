import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import pytest

from tools.livekit_probe import remove_probe, stop_readers, stop_worker


@pytest.mark.asyncio
async def test_readers_finish_cleanup():
    finished = asyncio.Event()

    async def reader():
        try:
            await asyncio.Future()
        finally:
            await asyncio.sleep(0)
            finished.set()

    task = asyncio.create_task(reader())
    await asyncio.sleep(0)
    await stop_readers([task])
    assert finished.is_set()


@pytest.mark.asyncio
async def test_only_delete_owned_room_after_peers_leave(monkeypatch):
    lk = NS(room=AsyncMock())
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    lk.room.list_rooms.side_effect = [
        NS(rooms=[NS(name="probe", num_participants=1)]),
        NS(rooms=[NS(name="probe", num_participants=0)]),
        NS(rooms=[NS(name="other", num_participants=0)]),
    ]
    await remove_probe(lk, "probe")
    await remove_probe(lk, "probe")
    lk.room.delete_room.assert_awaited_once()
    assert lk.room.delete_room.await_args.args[0].room == "probe"


@pytest.mark.asyncio
async def test_worker_timeout_still_drains_logs():
    proc = NS(returncode=None, wait=AsyncMock(side_effect=[TimeoutError, 0]),
              terminate=Mock(), kill=Mock())
    logs = asyncio.create_task(asyncio.sleep(60))
    await stop_worker(proc, logs)
    proc.terminate.assert_called_once()
    proc.kill.assert_called_once()
    assert logs.cancelled()
