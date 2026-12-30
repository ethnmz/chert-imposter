"""Read Chert's participant feed: who joined, who left and who is speaking (CHE-22).

The voice bridge mixes everyone into one participant, so LiveKit can't show who
hung up. Chert also sends LiveKit data messages on the topic `chert.participants`,
as UTF-8 JSON. Its guide describes them but gives no sample: a `roster` (ids `p1`,
`p2` in join order, masked handles, joined and left, mute and video) and `speaking`
events with `active_speaker_id`, each with `version` and `observed_at_ms`.

No message had been seen from a real call as of Dec 29: see docs/FACETIME_TEST.md.

The exact field names are therefore a guess until a real call confirms them, so
this accepts a few likely spellings, says "unknown" rather than guess further,
and never raises.
"""

import json
from dataclasses import dataclass, field
from typing import Any

TOPIC = "chert.participants"

_HANDLE_WORDS = ("handle", "phone", "number", "address", "masked")


@dataclass(frozen=True)
class Person:
    """Someone on the call. `handle` is private: never log it."""

    id: str | None
    handle: str | None
    present: bool | None  # True joined, False left, None if the message doesn't say
    fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class Event:
    kind: str  # "roster", "speaking", "other" or "unreadable"
    version: int | None = None
    observed_at_ms: float | None = None
    people: tuple[Person, ...] = ()
    speaker: str | None = None  # the active speaker's id, or None if nobody is speaking
    fields: tuple[str, ...] = field(default=())


def read(packet: Any) -> Event | None:
    """One LiveKit data message as an Event, or None if it isn't from this feed."""
    if getattr(packet, "topic", None) != TOPIC:
        return None
    try:
        message = json.loads(bytes(packet.data).decode("utf-8"))
    except (ValueError, TypeError, RecursionError):
        return Event("unreadable")
    if not isinstance(message, dict):
        return Event("unreadable")

    # The content may sit at the top or one level down (e.g. under "roster").
    parts = [message, *(v for v in message.values() if isinstance(v, dict))]
    entries = next((v for part in parts for v in part.values()
                    if isinstance(v, list) and any(isinstance(p, dict) for p in v)), [])
    speaker = next((p["active_speaker_id"] for p in parts if "active_speaker_id" in p), None)
    return Event(
        kind=_kind(message, parts),
        version=_whole(message.get("version")),
        observed_at_ms=_time(message.get("observed_at_ms")),
        people=tuple(_person(p) for p in entries if isinstance(p, dict)),
        speaker=_text(speaker),
        fields=tuple(message),
    )


def _kind(message: dict, parts: list[dict]) -> str:
    for key in ("type", "event", "kind"):
        name = message.get(key)
        if isinstance(name, str):
            return next((k for k in ("roster", "speaking") if k in name.lower()), "other")
    if any("active_speaker_id" in part for part in parts):
        return "speaking"
    if any(k in message for k in ("roster", "participants")):
        return "roster"
    return "other"


def _person(entry: dict) -> Person:
    handle = next((v for k, v in entry.items()
                   if isinstance(v, str) and any(w in k.lower() for w in _HANDLE_WORDS)), None)
    return Person(_text(entry.get("id")), handle, _present(entry), tuple(entry))


def _present(entry: dict) -> bool | None:
    """Leaving wins: someone who left may still carry the time they joined."""
    for key in ("state", "status"):
        if entry.get(key) in ("joined", "left"):
            return entry[key] == "joined"
    if any(entry.get(k) for k in ("left", "left_at", "left_at_ms")):
        return False
    joined = [entry[k] for k in ("joined", "joined_at", "joined_at_ms")
              if entry.get(k) is not None]
    if joined:
        return any(v is not False for v in joined)  # a join time of 0 still means joined
    return None


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _whole(value: Any) -> int | None:
    return value if type(value) is int and 0 <= value < 1000 else None


def _time(value: Any) -> float | None:
    return value if type(value) in (int, float) and 0 < value < 1e15 else None
