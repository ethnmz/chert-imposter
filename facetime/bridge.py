"""Find the FaceTime caller in the room.

Chert's guide (`chert guide agent`, CLI 0.1.0-beta.22) says the caller joins
as one participant named `chert-bridge-<call id>`. A group call reaches the
agent the same way: one bridge carrying every person's audio, mixed. So the
host binds its voice input to that participant, not to whoever joins first
(a test client or observer could join before the bridge).
"""

import asyncio
import os
from typing import Any

# Overridable only so the isolated LiveKit probe can use synthetic peers.
BRIDGE_PREFIX = os.environ.get("CHERT_BRIDGE_PREFIX") or "chert-bridge-"


class RoomClosed(Exception):
    """The room closed before a caller arrived. Chert recycles its waiting
    room every few minutes, so this is routine, not an error."""


def is_bridge(identity: str, prefix: str = BRIDGE_PREFIX) -> bool:
    return identity.startswith(prefix)


async def wait_for_bridge(room: Any, prefix: str = BRIDGE_PREFIX) -> Any:
    """Return the bridge participant, waiting for it to join if needed.

    `room` is a livekit.rtc.Room (anything with .remote_participants, .on and
    .off works). Other participants are ignored.
    """
    for p in room.remote_participants.values():
        if is_bridge(p.identity, prefix):
            return p

    found: asyncio.Future = asyncio.get_running_loop().create_future()

    def on_join(p: Any) -> None:
        if not found.done() and is_bridge(p.identity, prefix):
            found.set_result(p)

    def on_close(*_: Any) -> None:
        if not found.done():
            found.set_exception(RoomClosed())

    room.on("participant_connected", on_join)
    room.on("disconnected", on_close)
    try:
        # Re-check in case the bridge joined between the scan and the subscription.
        for p in room.remote_participants.values():
            on_join(p)
        if hasattr(room, "isconnected") and not room.isconnected():
            on_close()
        return await found
    finally:
        room.off("participant_connected", on_join)
        room.off("disconnected", on_close)
