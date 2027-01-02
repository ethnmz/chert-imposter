"""The dilemmas (CHE-68): packs.json, all written for this game.

Each is ["this", "that", share]. Both options finish the sentence "Would you rather ...", and
have to be read on a phone, so at most `MAX_OPTION` letters. Nothing about looks, identity or
real people. `share` is the percentage of people who pick the first one.

**The shares are placeholders.** They were made up on Jan 1; Diego will supply real ones.
Replace them before the game is played by anyone who would take them for real.

A pack can have any number of dilemmas: each game is `CARDS` of them at random, and nothing
is remembered from game to game.
"""

from __future__ import annotations

import json
import random
from functools import cache
from pathlib import Path

from game.machine import name_key
from game.menu import Listing
from game.would_you_rather.machine import Dilemma

FILE = Path(__file__).parent / "packs.json"
MAX_OPTION = 50
CARDS = 20  # in a game
GENERAL = "General"  # a mix of all the packs

# How speech-to-text may write a pack's name. One that isn't here is heard as it is written.
_HEARD = {
    GENERAL: r"generals?|random|(?:a )?(?:mix|bit) of everything|everything|all of them",
    "Chaotic": r"chaotic|chaos",
    "School/Life": r"school\W*(?:slash|and|or)?\W*life|school|life",
    "Hot Takes": r"hot\W*takes?",
}


@cache
def load_packs() -> dict[str, tuple[Dilemma, ...]]:
    """Every pack by its name: "Chaotic"."""
    packs = json.loads(FILE.read_text(encoding="utf-8"))
    return {name: tuple(Dilemma(*card) for card in cards) for name, cards in packs.items()}


def listings() -> tuple[Listing, ...]:
    """The menu of packs: General first."""
    return tuple(Listing(name, name, 0, None, _HEARD.get(name, name.casefold()))
                 for name in (GENERAL, *load_packs()))


def find_pack(wanted: str | None) -> str | None:
    """The pack called `wanted`, or whose name starts with it: "school"."""
    key = name_key(wanted or "")
    return next((name for name in (GENERAL, *load_packs())
                 if key and name_key(name).startswith(key)), None)


def deal(pack: str, rng: random.Random, cards: int = CARDS) -> list[Dilemma]:
    """A game's dilemmas, all different, from one pack or, for General, from all of them."""
    packs = load_packs()
    pile = [card for each in packs.values() for card in each] if pack == GENERAL else packs[pack]
    return rng.sample(pile, min(cards, len(pile)))
