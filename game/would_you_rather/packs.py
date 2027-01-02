"""The dilemmas (CHE-68): four packs of 20 in packs.json, all written for this game.

What belongs in them: something a group of friends can argue about. Both options finish the
sentence "Would you rather ...", and have to be read on a phone, so at most `MAX_OPTION`
letters. Nothing about looks, identity or real people.

`Deck` deals one whole pack a game, the one played longest ago, and remembers across calls.
So nothing repeats for four games.
"""

from __future__ import annotations

import json
import logging
import random
from functools import cache
from pathlib import Path

from game.machine import name_key
from game.would_you_rather.machine import Dilemma

log = logging.getLogger(__name__)

FILE = Path(__file__).parent / "packs.json"
MAX_OPTION = 50


@cache
def load_packs() -> dict[str, tuple[Dilemma, ...]]:
    """Every pack by its name: "Chaotic"."""
    packs = json.loads(FILE.read_text(encoding="utf-8"))
    return {name: tuple(Dilemma(this, that) for this, that in cards)
            for name, cards in packs.items()}


def find_pack(wanted: str | None) -> str | None:
    """The pack called `wanted`, or whose name starts with it: "school"."""
    key = name_key(wanted or "")
    return next((name for name in load_packs() if key and name_key(name).startswith(key)), None)


class Deck:
    """Deals each game's dilemmas, and remembers the packs played in a JSON file.

    No file (`path=None`) keeps them in memory only. An unreadable file is ignored with a
    warning, and a failed save is logged: neither stops a game. `pack` sticks to one pack.
    """

    def __init__(self, rng: random.Random, path: Path | None = None, pack: str | None = None):
        self._rng, self._path, self._pack = rng, path, pack
        self.played: list[str] = self._load()  # the longest ago first

    def deal(self) -> list[Dilemma]:
        names = [self._pack] if self._pack else list(load_packs())
        self._rng.shuffle(names)
        pack = min(names, key=lambda n: self.played.index(n) if n in self.played else -1)
        cards = list(load_packs()[pack])
        self._rng.shuffle(cards)
        self._remember(pack)
        return cards

    def _remember(self, pack: str) -> None:
        self.played = [name for name in self.played if name != pack] + [pack]
        if self._path is None:
            return
        try:
            temp = self._path.with_name(self._path.name + ".tmp")
            temp.write_text(json.dumps(self.played))
            temp.replace(self._path)
        except OSError as error:
            log.warning("Could not save the packs played to %s: %s", self._path, error)

    def _load(self) -> list[str]:
        if self._path is None or not self._path.exists():
            return []
        try:
            played = json.loads(self._path.read_text())
            if not isinstance(played, list) or not all(isinstance(n, str) for n in played):
                raise ValueError("not a list of packs")
            return played
        except (OSError, ValueError) as error:
            log.warning("Ignoring the unreadable history %s: %s", self._path, error)
            return []
