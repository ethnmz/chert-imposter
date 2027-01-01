"""The celebrities in Kiss, Marry, Kill, and their photos.

The database is `game/kmk/people`: `people.json`, one line per person, and a photo of each
in `photos`. `tools/celebs.py` fills it in; the top of that file says how to add someone.
All photos are from Wikimedia Commons, under free licences. Each entry says who took it.

Who belongs in it: famous enough that a whole group of friends knows them. Adults only, no
politicians, nobody in the news for harming someone, nobody who has died.

`Deck` deals them: three who are famous for different things, never three men or three
women, and nobody who was up in the last few games.
"""

from __future__ import annotations

import json
import logging
import random
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from game.kmk.machine import ROUNDS, Trio
from game.machine import name_key

log = logging.getLogger(__name__)

FOLDER = Path(__file__).parent / "people"
HISTORY_SIZE = 90  # people remembered across calls: ten games


@dataclass(frozen=True)
class Celebrity:
    name: str
    field: str  # what they're famous for: "Musicians"
    gender: str
    say: str  # the name as the host says it
    aka: tuple[str, ...] = ()  # other names players may text


def words(text: str) -> list[str]:
    """Lowercase words with no accents or punctuation: "Beyoncé's" is "beyonce"."""
    plain = unicodedata.normalize("NFKD", text.replace("\u2019", "'"))
    plain = "".join(c for c in plain if not unicodedata.combining(c)).casefold()
    return [re.sub(r"'s?$", "", w).replace("'", "") for w in re.findall(r"[a-z0-9']+", plain)
            if w.strip("'")]


def file_name(name: str) -> str:
    return "-".join(words(name)) + ".jpg"


# ---- the database ---------------------------------------------------------------


@cache
def everyone() -> dict[str, Celebrity]:
    """Everybody with a photo, by `name_key`."""
    people = json.loads((FOLDER / "people.json").read_text(encoding="utf-8"))
    return {name_key(p["name"]): Celebrity(p["name"], p["field"], p["gender"],
                                           p.get("say") or p["name"], tuple(p.get("aka", ())))
            for p in people if "credit" in p and (FOLDER / "photos" / file_name(p["name"])).exists()}


def photo(name: str) -> Path | None:
    """Their photo, or None for a name that isn't in the database."""
    return FOLDER / "photos" / file_name(name) if name_key(name) in everyone() else None


def spoken(name: str) -> str:
    person = everyone().get(name_key(name))
    return person.say if person else name


def nicknames(name: str) -> tuple[str, ...]:
    person = everyone().get(name_key(name))
    return person.aka if person else ()


def find_field(wanted: str | None) -> str | None:
    """The field called `wanted`, or one of whose words starts with it ("youtube")."""
    key = name_key(wanted or "")
    fields = dict.fromkeys(p.field for p in everyone().values())
    return next((f for f in fields if key and (name_key(f).startswith(key) or any(
        word.startswith(key) for word in words(f)))), None)


# ---- dealing ----------------------------------------------------------------------


class Deck:
    """Deals each game's celebrities, and remembers them across calls in a JSON file.

    No file (`path=None`) keeps them in memory only. An unreadable file is ignored
    with a warning, and a failed save is logged: neither stops a game.
    """

    def __init__(self, rng: random.Random, path: Path | None = None, field: str | None = None,
                 people: Sequence[Celebrity] | None = None):
        self._rng, self._path = rng, path
        self._people = [p for p in (people if people is not None else everyone().values())
                        if field in (None, p.field)]
        self.seen: list[str] = self._load()  # name keys, the longest ago first

    def deal(self, rounds: int = ROUNDS) -> list[Trio]:
        """`rounds` times three people, all different."""
        people = list(self._people)
        self._rng.shuffle(people)
        people.sort(key=lambda p: self._age(p.name))  # a stable sort: new faces stay shuffled
        deck = []
        for _ in range(rounds):
            trio = _three(people)
            people = [p for p in people if p not in trio]
            self._rng.shuffle(trio)
            deck.append(Trio(tuple(p.name for p in trio)))
        self._remember(name for trio in deck for name in trio.options)
        return deck

    def _age(self, name: str) -> int:
        key = name_key(name)
        return self.seen.index(key) if key in self.seen else -1

    def _remember(self, names: Iterable[str]) -> None:
        fresh = [name_key(name) for name in names]
        self.seen = ([key for key in self.seen if key not in fresh] + fresh)[-HISTORY_SIZE:]
        if self._path is None:
            return
        try:
            temp = self._path.with_name(self._path.name + ".tmp")
            temp.write_text(json.dumps(self.seen, indent=1))
            temp.replace(self._path)
        except OSError as error:
            log.warning("Could not save who was up to %s: %s", self._path, error)

    def _load(self) -> list[str]:
        if self._path is None or not self._path.exists():
            return []
        try:
            seen = json.loads(self._path.read_text())
            if not isinstance(seen, list) or not all(isinstance(key, str) for key in seen):
                raise ValueError("not a list of names")
            return seen[-HISTORY_SIZE:]
        except (OSError, ValueError) as error:
            log.warning("Ignoring the unreadable history %s: %s", self._path, error)
            return []


def _three(people: list[Celebrity]) -> list[Celebrity]:
    """The first three in `people` that go together. Fields and genders are mixed if that's
    possible; that every name has words of its own ("Kevin Hart", "Kevin Durant") always is."""
    for mixed_fields, mixed_genders in ((True, True), (False, True), (False, False)):
        for first in people:
            trio = [first]
            for person in people:
                if any(_own(person) & _own(other) for other in trio):
                    continue
                if mixed_fields and person.field in [p.field for p in trio]:
                    continue
                if mixed_genders and len(trio) == 2 and trio[0].gender == trio[1].gender == person.gender:
                    continue
                trio.append(person)
                if len(trio) == 3:
                    return trio
    raise ValueError("Too few celebrities in the database for a round.")


def _own(person: Celebrity) -> set[str]:
    return {w for w in words(" ".join((person.name, *person.aka))) if w != "the"}
