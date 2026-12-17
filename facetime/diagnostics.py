"""Local event timings only. Never log identities, metadata or speech."""
import logging
from time import monotonic

from livekit import rtc

from facetime.greet import bridge_ready

log = logging.getLogger(__name__)


def observe(room, session, clock=monotonic):
    start = clock()
    ready = turn = None
    peak = 0
    first_output = False
    listeners = []

    def listen(source, event, callback):
        source.on(event, callback)
        listeners.append((source, event, callback))

    def snapshot(*_):
        nonlocal peak
        peers = list(room.remote_participants.values())
        peak = max(peak, len(peers))
        tracks = sum(
            pub.kind == rtc.TrackKind.KIND_AUDIO and pub.track is not None
            for peer in peers for pub in peer.track_publications.values()
        )
        log.info("remote_peers=%d peak_peers=%d subscribed_audio=%d", len(peers), peak, tracks)

    def metadata(*_):
        nonlocal ready
        if ready is None and bridge_ready(room.metadata):
            ready = clock()
            log.info("bridge_observed_ms=%.0f", (ready - start) * 1000)

    def user(event):
        nonlocal turn
        if event.new_state == "speaking":
            turn = None
        elif event.old_state == "speaking":
            turn = clock()
            log.info("input_speech_ended")

    def agent(event):
        nonlocal ready, turn, first_output
        if event.new_state != "speaking":
            return
        now = clock()
        if ready is not None and not first_output:
            log.info("bridge_to_speaking_ms=%.0f", (now - ready) * 1000)
            first_output = True
        elif turn is not None:
            log.info("turn_gap_ms=%.0f", (now - turn) * 1000)
        turn = None

    def speakers(active):
        log.info("active_remote_peers=%d", sum(p.identity in room.remote_participants for p in active))

    for event in ("participant_connected", "participant_disconnected", "track_subscribed", "track_unsubscribed"):
        listen(room, event, snapshot)
    listen(room, "active_speakers_changed", speakers)
    listen(room, "room_metadata_changed", metadata)
    listen(session, "user_state_changed", user)
    listen(session, "agent_state_changed", agent)
    snapshot()
    metadata()

    async def stop():
        while listeners:
            source, event, callback = listeners.pop()
            source.off(event, callback)
        log.info("observed_ms=%.0f peak_peers=%d", (clock() - start) * 1000, peak)

    return stop
