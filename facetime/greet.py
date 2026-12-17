"""Greet the caller once, when FaceTime is actually ready.

When the line reports bridge_ready for a call, `chert dev` sets the room metadata to
{"chert_call": "<call id>", "chert_bridge_ready": true, "at": "<ISO time>"}.
Chert ends a call whose agent is silent for 10 seconds after that, so the agent
must greet then. A participant joining is not the signal: FaceTime may still be
connecting.
"""

import json
from collections.abc import Callable
from typing import Any

METADATA_CHANGED = "room_metadata_changed"


def bridge_ready(metadata: str | None) -> bool:
    """True when the room metadata carries Chert's bridge_ready signal."""
    try:
        data = json.loads(metadata or "{}")
    except ValueError:
        return False
    return isinstance(data, dict) and data.get("chert_bridge_ready") is True


def greet_on_bridge_ready(room: Any, greet: Callable[[], Any]) -> Callable[[], None]:
    """Call greet() exactly once: now if the signal is already set, else when it arrives.

    `room` is a livekit.rtc.Room (anything with .metadata, .on and .off works).
    Returns a function that stops waiting.
    """
    done = False

    def stop() -> None:
        nonlocal done
        if done:
            return
        done = True
        room.off(METADATA_CHANGED, check)

    def check(*_: Any) -> None:
        if done or not bridge_ready(room.metadata):
            return
        stop()
        greet()

    room.on(METADATA_CHANGED, check)
    check()
    return stop
