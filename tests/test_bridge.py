import asyncio
from types import SimpleNamespace as NS

import pytest

from facetime.bridge import is_bridge, wait_for_bridge

pytestmark = pytest.mark.asyncio


class FakeRoom:
    def __init__(self, *identities):
        self.remote_participants = {i: NS(identity=i) for i in identities}
        self.handlers = {}

    def on(self, event, fn):
        self.handlers.setdefault(event, []).append(fn)

    def off(self, event, fn):
        self.handlers[event].remove(fn)

    def join(self, identity):
        p = NS(identity=identity)
        self.remote_participants[identity] = p
        for fn in list(self.handlers.get("participant_connected", [])):
            fn(p)


@pytest.mark.filterwarnings("ignore")
def test_is_bridge():
    assert is_bridge("chert-bridge-abc123")
    assert not is_bridge("tester0")
    assert not is_bridge("my-chert-bridge-x")


async def test_returns_bridge_already_present_ignoring_earlier_peers():
    room = FakeRoom("observer", "chert-bridge-1")
    assert (await wait_for_bridge(room)).identity == "chert-bridge-1"


async def test_waits_past_non_bridge_joins_and_unsubscribes():
    room = FakeRoom()
    task = asyncio.create_task(wait_for_bridge(room))
    await asyncio.sleep(0)
    room.join("tester0")
    await asyncio.sleep(0)
    assert not task.done()
    room.join("chert-bridge-9")
    assert (await task).identity == "chert-bridge-9"
    assert room.handlers["participant_connected"] == []


async def test_cancel_unsubscribes():
    room = FakeRoom()
    task = asyncio.create_task(wait_for_bridge(room))
    await asyncio.sleep(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert room.handlers["participant_connected"] == []


async def test_custom_prefix():
    room = FakeRoom("tester2")
    assert (await wait_for_bridge(room, prefix="tester")).identity == "tester2"
