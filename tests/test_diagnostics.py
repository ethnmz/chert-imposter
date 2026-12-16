import logging
from types import SimpleNamespace as NS

import pytest
from livekit import rtc
from livekit.agents import AgentSession

from facetime.diagnostics import observe


@pytest.mark.asyncio
async def test_observe(caplog):
    caplog.set_level(logging.INFO, logger="facetime.diagnostics")
    room = rtc.EventEmitter()
    session = AgentSession()
    room.metadata = ""
    pub = NS(kind=rtc.TrackKind.KIND_AUDIO, track=object())
    peer = NS(identity="private", track_publications={"audio": pub})
    room.remote_participants = {"private": peer}
    stop = observe(room, session, iter([0, 1, 1.25, 2, 2.7, 2.8, 3]).__next__)
    room.metadata = '{"chert_bridge_ready":true}'
    room.emit("room_metadata_changed", "", room.metadata)
    room.emit("active_speakers_changed", [peer])
    speaking = NS(new_state="speaking")
    session.emit("agent_state_changed", speaking)
    session.emit("user_state_changed", NS(old_state="speaking", new_state="listening"))
    session.emit("agent_state_changed", speaking)
    session.emit("agent_state_changed", speaking)
    room.remote_participants.clear()
    room.emit("participant_disconnected", peer)
    await stop()
    before = caplog.text
    room.emit("participant_connected", peer)
    assert caplog.text == before
    assert "private" not in before
    assert "subscribed_audio=1" in before
    assert "active_remote_peers=1" in before
    assert "remote_peers=0 peak_peers=1" in before
    assert "bridge_to_speaking_ms=250" in before
    assert before.count("turn_gap_ms=") == 1
    assert "turn_gap_ms=700" in before
