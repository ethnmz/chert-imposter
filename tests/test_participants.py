"""Chert's participant feed (CHE-22). The messages are made up from Chert's description."""

import json
import logging
from types import SimpleNamespace as NS

import pytest
import pytest_asyncio
from livekit import rtc
from livekit.agents import AgentSession

from facetime.diagnostics import field_names, observe
from facetime.participants import TOPIC, Event, read

NOW_MS = 1_800_000_000_000


def packet(message, topic=TOPIC):
    data = message if isinstance(message, bytes) else json.dumps(message).encode()
    return NS(topic=topic, data=data)


def roster(*people, **changes):
    return {"type": "roster", "version": 1, "observed_at_ms": NOW_MS - 250,
            "participants": list(people), **changes}


ANA = {"id": "p1", "handle": "•••0100", "state": "joined", "muted": False, "video": True}
BEN = {"id": "p2", "handle": "b•••@example.com", "state": "left", "muted": False, "video": True}


def test_a_roster_says_who_joined_and_left():
    event = read(packet(roster(ANA, BEN)))
    assert (event.kind, event.version, event.observed_at_ms) == ("roster", 1, NOW_MS - 250)
    assert [(p.id, p.handle, p.present) for p in event.people] == [
        ("p1", "•••0100", True), ("p2", "b•••@example.com", False)]


@pytest.mark.parametrize("entry, present", [
    ({"state": "joined"}, True),
    ({"status": "left"}, False),
    ({"joined": True, "left": False}, True),
    ({"joined": True, "left": True}, False),
    ({"joined": False}, False),
    ({"joined_at_ms": 5, "left_at_ms": None}, True),
    ({"joined_at_ms": 0}, True),
    ({"joined_at_ms": 5, "left_at_ms": 9}, False),
    ({"joined_at_ms": None}, None),
    ({"state": "ringing"}, None),
    ({"state": ["left"]}, None),
    ({}, None),
])
def test_joined_or_left_in_the_likely_spellings(entry, present):
    assert read(packet(roster({"id": "p1", **entry}))).people[0].present is present


def test_a_roster_can_be_nested_or_have_no_type():
    nested = {"version": 1, "roster": {"participants": [ANA]}}
    assert read(packet(nested)).kind == "roster"
    assert read(packet(nested)).people[0].id == "p1"


@pytest.mark.parametrize("message, speaker", [
    ({"type": "speaking", "active_speaker_id": "p2"}, "p2"),
    ({"active_speaker_id": "p2"}, "p2"),
    ({"type": "speaking", "active_speaker_id": None}, None),
])
def test_speaking_events(message, speaker):
    event = read(packet(message))
    assert (event.kind, event.speaker) == ("speaking", speaker)


def test_other_topics_are_not_ours():
    assert read(packet(roster(ANA), topic="lk.chat")) is None
    assert read(packet(roster(ANA), topic=None)) is None


@pytest.mark.parametrize("data", [
    b"", b"not json", b"\xff\xfe", b"[1, 2]", b'"p1"', b"null", b"[" * 200_000,
])
def test_a_message_we_cannot_read_never_raises(data):
    assert read(packet(data)) == Event("unreadable")


@pytest.mark.parametrize("message", [
    {}, {"type": 7}, {"type": "roster"}, {"type": "roster", "participants": "p1"},
    {"type": "roster", "participants": [None, 3, "p1"]},
    {"type": "roster", "participants": [{"id": 4, "handle": None}]},
    {"type": "speaking"}, {"type": "speaking", "active_speaker_id": {"id": "p1"}},
    {"version": "one", "observed_at_ms": "soon"}, {"version": True, "observed_at_ms": 10**400},
])
def test_missing_or_wrong_fields_become_unknown(message):
    event = read(packet(message))
    assert event.kind != "unreadable"
    assert event.version is None and event.observed_at_ms is None and event.speaker is None


# ---- what gets logged ----------------------------------------------------------


@pytest_asyncio.fixture
async def feed(caplog):
    """Send messages through a room, and return what was logged about them."""
    caplog.set_level(logging.INFO, logger="facetime.diagnostics")
    room = rtc.EventEmitter()
    room.metadata, room.remote_participants = "", {}
    stop = observe(room, AgentSession(), wall=lambda: NOW_MS / 1000)

    def send(*packets):
        for p in packets:
            room.emit("data_received", p)
        return [r.getMessage() for r in caplog.records if "participant_feed" in r.getMessage()]

    return NS(send=send, stop=stop)


@pytest.mark.asyncio
async def test_a_roster_is_logged_as_counts_and_field_names(feed):
    [line] = feed.send(packet(roster(ANA, BEN)))
    assert line == (
        "participant_feed kind=roster version=1 delay_ms=250 "
        "fields=observed_at_ms,participants,type,version "
        "people=2 joined=1 left=1 unclear=0 handles_with_4_digits=1 "
        "person_fields=handle,id,muted,state,video")


@pytest.mark.asyncio
async def test_speaking_is_logged_without_saying_who(feed):
    lines = feed.send(packet(roster(ANA)),
                      packet({"type": "speaking", "active_speaker_id": "p1"}),
                      packet({"type": "speaking", "active_speaker_id": "p9"}),
                      packet({"type": "speaking", "active_speaker_id": None}))
    assert [line.split("active_speaker_id,type ")[-1] for line in lines[1:]] == [
        "someone_speaking=True in_roster=True",
        "someone_speaking=True in_roster=False",
        "someone_speaking=False in_roster=False"]


@pytest.mark.asyncio
async def test_nothing_private_is_ever_logged(feed):
    secrets = ["5551230001", "ana@example.com", "Ana", "p1", "p77", "0100"]
    lines = feed.send(
        packet(roster({**ANA, "name": "Ana", "+15551230001": 1, "ana@example.com": 2})),
        packet({"type": "+15551230001", "p77": {"handle": "+15551230001"}, "version": "Ana"}),
        packet({"type": "speaking", "active_speaker_id": "ana@example.com"}),
        packet(b'{"handle": "+15551230001"'),
    )
    assert len(lines) == 4
    assert not [s for s in secrets for line in lines if s in line]


@pytest.mark.asyncio
async def test_the_call_ends_with_totals_and_no_more_logging(feed):
    feed.send(packet(roster(ANA)), packet(b"?"), packet({"type": "new"}),
              packet({"hello": 1}, topic="lk.chat"))
    await feed.stop()
    lines = feed.send(packet(roster(ANA)))
    assert lines[-1] == "participant_feed_total roster=1 speaking=0 other=1 unreadable=1"
    assert len(lines) == 4


@pytest.mark.asyncio
async def test_a_silent_feed_says_so(feed):
    await feed.stop()
    assert feed.send() == ["participant_feed_total roster=0 speaking=0 other=0 unreadable=0"]


def test_only_plain_words_are_logged_as_field_names():
    assert field_names(["id", "observed_at_ms", "p1", "+1555", "a b", ""]) == (
        "<hidden>,id,observed_at_ms")
    assert field_names([]) == "none"


def test_a_name_used_as_a_field_name_is_hidden():
    """The format isn't confirmed, so a player's name could turn up as a key."""
    assert field_names({"Ana": {"state": "joined"}, "type": "roster"}) == "<hidden>,type"
    assert field_names(["leftAt", "anaLeft"]) == "<hidden>,leftAt"
