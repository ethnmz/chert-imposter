"""The prompts for This or That (CHE-58), and which ones come up next.

`packs.json` holds four packs: Food, Dating, Hot Takes and Campus. Each is a list of
[this, that]. Add or fix prompts there: an option has to fit one line of the tile's board
(`MAX_OPTION`), and the two can't be the same.

A game is one pack. `Deck` takes the packs in turn across calls, and within a pack deals the
prompts played longest ago, so a pack's prompts don't repeat until all of them have been
played. It remembers what was played in a JSON file, like the Impostor word pairs.
"""

from __future__ import annotations

import json
import logging
import random
from pathlib import Path

from game.machine import name_key
from game.this_or_that.machine import ROUNDS, Prompt

log = logging.getLogger(__name__)

PACKS_FILE = Path(__file__).with_name("packs.json")
MAX_OPTION = 24  # letters: one line of the board on the tile, after its number
HISTORY_SIZE = 200  # prompts remembered across calls: more than all the packs hold


def is_valid(prompt: Prompt) -> bool:
    options = (prompt.this.strip(), prompt.that.strip())
    return (all(options) and all(len(o) <= MAX_OPTION for o in options)
            and name_key(options[0]) != name_key(options[1]))


def load_packs(path: Path = PACKS_FILE) -> dict[str, tuple[Prompt, ...]]:
    """Pack name -> its prompts. An invalid prompt is skipped with a warning; a pack with
    none left is dropped, and a file with no packs is an error."""
    packs = {}
    for pack, pairs in json.loads(path.read_text(encoding="utf-8")).items():
        prompts = []
        for this, that in pairs:
            prompt = Prompt(this.strip(), that.strip(), pack)
            if is_valid(prompt):
                prompts.append(prompt)
            else:
                log.warning("Skipping invalid prompt in %s: %s / %s", path, this, that)
        if prompts:
            packs[pack] = tuple(prompts)
    if not packs:
        raise ValueError(f"No usable prompts in {path}")
    return packs


PACKS: dict[str, tuple[Prompt, ...]] = load_packs()


def find_pack(name: str | None) -> str | None:
    """A pack by name, ignoring case, spaces and punctuation: "hot takes", "HotTakes"."""
    if not name:
        return None
    wanted = "".join(c for c in name.casefold() if c.isalnum())
    return next((p for p in PACKS if "".join(c for c in p.casefold() if c.isalnum()) == wanted), None)


def _key(prompt: Prompt) -> str:
    return f"{name_key(prompt.this)}|{name_key(prompt.that)}"


class Deck:
    """Deals a game's prompts. `path=None` remembers this call only.

    An unreadable history file is ignored with a warning, and a failed save is logged:
    neither stops a game."""

    def __init__(self, rng: random.Random, path: Path | None = None, pack: str | None = None,
                 packs: dict[str, tuple[Prompt, ...]] | None = None):
        self.rng, self.path, self.pack = rng, path, pack
        self.packs = packs or PACKS
        self.played: list[dict] = self._load()  # {"pack", "key"}, oldest first

    def _load(self) -> list[dict]:
        if self.path is None or not self.path.exists():
            return []
        try:
            played = [{"pack": str(item["pack"]), "key": str(item["key"])}
                      for item in json.loads(self.path.read_text())]
        except (OSError, ValueError, TypeError, KeyError) as error:
            log.warning("Ignoring unreadable played-prompts file %s: %s", self.path, error)
            return []
        return played[-HISTORY_SIZE:]

    def next_pack(self) -> str:
        """The pack asked for, or the one played longest ago (never played comes first)."""
        if self.pack in self.packs:
            return self.pack
        last = {item["pack"]: index for index, item in enumerate(self.played)}
        return min(self.packs, key=lambda pack: (last.get(pack, -1), list(self.packs).index(pack)))

    def deal(self, rounds: int = ROUNDS) -> list[Prompt]:
        """`rounds` prompts from one pack: the ones played longest ago, in a random order,
        never the same prompt twice in a game. Either option may come first."""
        pack = self.next_pack()
        prompts = list(self.packs[pack])
        last = {item["key"]: index for index, item in enumerate(self.played)}
        self.rng.shuffle(prompts)
        prompts.sort(key=lambda p: last.get(_key(p), -1))  # stable: shuffled within a group
        dealt = [Prompt(p.that, p.this, p.pack) if self.rng.random() < 0.5 else p
                 for p in prompts[:max(1, rounds)]]
        self._remember(pack, [p for p in prompts[:max(1, rounds)]])
        return dealt

    def _remember(self, pack: str, prompts: list[Prompt]) -> None:
        keys = {_key(p) for p in prompts}
        self.played = ([item for item in self.played if item["key"] not in keys]
                       + [{"pack": pack, "key": _key(p)} for p in prompts])[-HISTORY_SIZE:]
        if self.path is None:
            return
        try:
            temp = self.path.with_name(self.path.name + ".tmp")
            temp.write_text(json.dumps(self.played, indent=1))
            temp.replace(self.path)
        except OSError as error:
            log.warning("Could not save played prompts to %s: %s", self.path, error)
