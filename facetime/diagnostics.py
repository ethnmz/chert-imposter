"""Local event timings only. Never log identities, metadata or speech."""
import logging
import re
from collections import Counter
from time import monotonic, time

from livekit import rtc

from facetime import participants
from facetime.greet import bridge_ready

log = logging.getLogger(__name__)


# Words a field name may be made of. Any other word could be a player's name.
_FIELD_WORDS = frozenset("""
    active address agent at audio bot call camera connected count data display event events
    first handle handles host id ids identity index is joined kind last left line masked member
    members message ms mute muted name number observed off on order participant participants
    people person phone present reason role roster screen seq sequence server since speaker
    speakers speaking started state status time timestamp topic ts type unmuted updated user
    users version video
""".split())


def field_names(names):
    """Field names for the log. Any with a word we don't know is hidden: it could be private."""
    def known(name):
        words = re.sub(r"([a-z])([A-Z])", r"\1_\2", name).lower().split("_")
        return all(word in _FIELD_WORDS for word in words)
    return ",".join(sorted({n if known(n) else "<hidden>" for n in names})) or "none"


def observe(room, session, clock=monotonic, wall=time):
    start = clock()
    ready = turn = None
    peak = 0
    first_output = False
    feed = Counter()  # Chert's participant feed: messages of each kind
    known = set()  # ids seen in a roster; never logged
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

    def participant_feed(packet):
        """CHE-22: what Chert sends about who is on the call, as counts and field names only."""
        event = participants.read(packet)
        if event is None:
            return
        feed[event.kind] += 1
        if event.kind == "unreadable":
            log.info("participant_feed kind=unreadable")
            return
        delay = "unknown" if event.observed_at_ms is None else f"{wall() * 1000 - event.observed_at_ms:.0f}"
        about = (f"kind={event.kind} version={event.version} delay_ms={delay} "
                 f"fields={field_names(event.fields)}")
        if event.people:
            known.update(p.id for p in event.people if p.id)
            states = Counter(p.present for p in event.people)
            digits = sum(bool(re.search(r"[0-9]{4}$", p.handle or "")) for p in event.people)
            about += (f" people={len(event.people)} joined={states[True]} left={states[False]} "
                      f"unclear={states[None]} handles_with_4_digits={digits} "
                      f"person_fields={field_names(n for p in event.people for n in p.fields)}")
        if event.kind == "speaking":
            about += f" someone_speaking={event.speaker is not None} in_roster={event.speaker in known}"
        log.info("participant_feed %s", about)

    for event in ("participant_connected", "participant_disconnected", "track_subscribed", "track_unsubscribed"):
        listen(room, event, snapshot)
    listen(room, "active_speakers_changed", speakers)
    listen(room, "room_metadata_changed", metadata)
    listen(room, "data_received", participant_feed)
    listen(session, "user_state_changed", user)
    listen(session, "agent_state_changed", agent)
    snapshot()
    metadata()

    async def stop():
        while listeners:
            source, event, callback = listeners.pop()
            source.off(event, callback)
        log.info("observed_ms=%.0f peak_peers=%d", (clock() - start) * 1000, peak)
        log.info("participant_feed_total roster=%d speaking=%d other=%d unreadable=%d",
                 *(feed[k] for k in ("roster", "speaking", "other", "unreadable")))

    return stop
