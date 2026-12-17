"""Tests for the bridge_ready greeting signal (CHE-7)."""

import json

from facetime.greet import METADATA_CHANGED, bridge_ready, greet_on_bridge_ready

READY = json.dumps({"chert_call": "abc", "chert_bridge_ready": True, "at": "2026-12-14T00:00:00Z"})


class FakeRoom:
    def __init__(self, metadata: str = "") -> None:
        self.metadata = metadata
        self.listeners: list = []

    def on(self, event: str, listener) -> None:
        assert event == METADATA_CHANGED
        self.listeners.append(listener)

    def off(self, event: str, listener) -> None:
        self.listeners.remove(listener)

    def set_metadata(self, new: str) -> None:
        old, self.metadata = self.metadata, new
        for listener in list(self.listeners):
            listener(old, new)  # livekit passes (old_metadata, new_metadata)


def test_bridge_ready_only_on_true_flag():
    assert bridge_ready(READY)
    assert not bridge_ready(None)
    assert not bridge_ready("")
    assert not bridge_ready("not json")
    assert not bridge_ready("[]")
    assert not bridge_ready('{"chert_bridge_ready": false}')
    assert not bridge_ready('{"chert_bridge_ready": "true"}')
    assert not bridge_ready('{"chert_call": "abc"}')


def test_greets_immediately_when_signal_already_set():
    room, calls = FakeRoom(READY), []

    stop = greet_on_bridge_ready(room, lambda: calls.append(1))
    stop()  # Shutdown after the immediate greeting must not detach twice.

    assert calls == [1]
    assert room.listeners == []


def test_waits_for_signal_then_greets_once():
    room, calls = FakeRoom(), []
    greet_on_bridge_ready(room, lambda: calls.append(1))

    room.set_metadata('{"chert_call": "abc"}')
    assert calls == []

    room.set_metadata(READY)
    room.set_metadata(READY)
    assert calls == [1]
    assert room.listeners == []


def test_stop_cancels_the_greeting():
    room, calls = FakeRoom(), []
    stop = greet_on_bridge_ready(room, lambda: calls.append(1))

    stop()
    room.set_metadata(READY)

    assert calls == []
