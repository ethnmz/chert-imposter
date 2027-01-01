"""The prompt packs for Kiss, Marry, Kill (CHE-60).

Four packs, curated by hand. Nothing here is written by Claude, so a call never
depends on it and nobody is surprised by who turns up. What makes a good threesome:

- **No obvious answer.** Three that are about equally good, or equally bad.
- **Mixed.** Not three men or three women, so it works whoever is playing.
- **Adults only,** also in the anime and games pack: only characters who are clearly
  grown up. No politicians, nobody in the news for harming someone, nobody who has died.
- **Easy to say.** It goes straight into a sentence: "Ana would marry the gym bro".
- **Short.** Each name fits on a card (MAX_OPTION letters) and is easy to say out loud.
  Each has a word of its own, so a reply with just "Shrek" is enough.

`Deck` deals them: a different pack each round, and nothing played recently.
"""

from __future__ import annotations

import json
import logging
import random
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from game.kmk.machine import ROUNDS, Trio
from game.machine import name_key

log = logging.getLogger(__name__)

MAX_OPTION = 21
HISTORY_SIZE = 30  # threesomes remembered across calls: about ten games


@dataclass(frozen=True)
class Pack:
    name: str  # also how KMK_PACK picks it
    line: str  # what the host says as it opens
    trios: tuple[tuple[str, str, str], ...]


PACKS: tuple[Pack, ...] = (
    Pack("Celebrities", "They will never hear about this. Probably.", (
        ("Zendaya", "Ryan Gosling", "Pedro Pascal"),
        ("Taylor Swift", "Harry Styles", "Bad Bunny"),
        ("Beyoncé", "Rihanna", "Bruno Mars"),
        ("The Rock", "Kevin Hart", "Jack Black"),
        ("Gordon Ramsay", "Guy Fieri", "Martha Stewart"),
        ("Timothée Chalamet", "Jacob Elordi", "Sydney Sweeney"),
        ("Keanu Reeves", "Tom Cruise", "Sandra Bullock"),
        ("Snoop Dogg", "Dolly Parton", "Post Malone"),
        ("Margot Robbie", "Chris Evans", "Idris Elba"),
        ("LeBron James", "Serena Williams", "Travis Kelce"),
        ("Lady Gaga", "Adam Sandler", "Cher"),
        ("SZA", "Drake", "Doja Cat"),
    )),
    Pack("Campus", "You have met all of these people.", (
        ("The gym bro", "The theater kid", "The finance bro"),
        ("The loud roommate", "The messy roommate", "The landlord"),
        ("The ghoster", "The oversharer", "The reply-all guy"),
        ("The frat president", "The class clown", "The campus squirrel"),
        ("The snooze button", "The 5 a.m. runner", "The night owl"),
        ("The guitar guy", "The improv captain", "The podcast host"),
        ("The guy with a boat", "The girl with a plan", "The friend with a van"),
        ("The food thief", "The bad driver", "The canceler"),
        ("The crypto expert", "The astrology girl", "The trivia champ"),
        ("The dining hall chef", "The library sleeper", "The parking cop"),
        ("The matcha addict", "The vape cloud", "The marathon guy"),
        ("The project boss", "The slide decorator", "The deadline denier"),
    )),
    Pack("Anime and games", "Yes, I am judging you.", (
        ("Bowser", "Princess Peach", "Luigi"),
        ("Gojo", "Nanami", "Toji"),
        ("Lara Croft", "Master Chief", "Kratos"),
        ("Geralt", "Yennefer", "Dandelion"),
        ("Zoro", "Nico Robin", "Sanji"),
        ("Levi Ackerman", "Hange", "Commander Erwin"),
        ("Goku", "Vegeta", "Bulma"),
        ("Loid Forger", "Yor Forger", "Spike Spiegel"),
        ("Jill Valentine", "Leon Kennedy", "Lady Dimitrescu"),
        ("Wario", "Waluigi", "Donkey Kong"),
        ("Arthur Morgan", "Solid Snake", "Bayonetta"),
        ("Kakashi", "Tsunade", "Jiraiya"),
    )),
    Pack("Wildcard", "None of these can love you back.", (
        ("Pizza", "Tacos", "Sushi"),
        ("Shrek", "Batman", "Dracula"),
        ("Mondays", "Traffic", "Group projects"),
        ("The ocean", "Outer space", "The woods"),
        ("Coffee", "Naps", "Online shopping"),
        ("The Duolingo owl", "Siri", "Clippy"),
        ("Target", "Costco", "IKEA"),
        ("Santa", "The tooth fairy", "The Easter bunny"),
        ("Garlic bread", "Mac and cheese", "Hot wings"),
        ("Barbie", "Shaggy", "Morticia Addams"),
        ("TikTok", "Spotify", "Netflix"),
        ("Bigfoot", "A vampire", "A ghost"),
    )),
)


def find_pack(wanted: str | None) -> Pack | None:
    """The pack called `wanted`, or whose name starts with it ("anime"). None for a mix."""
    key = name_key(wanted or "")
    if not key:
        return None
    return next((pack for pack in PACKS if name_key(pack.name).startswith(key)), None)


def pack_line(name: str) -> str:
    return next((pack.line for pack in PACKS if pack.name == name), "")


class Deck:
    """Deals each game's prompts, and remembers them across calls in a JSON file.

    No file (`path=None`) keeps them in memory only. An unreadable file is ignored
    with a warning, and a failed save is logged: neither stops a game.
    """

    def __init__(self, rng: random.Random, path: Path | None = None, pack: Pack | None = None):
        self._rng, self._path, self._pack = rng, path, pack
        self.played: list[frozenset[str]] = self._load()

    def deal(self, rounds: int = ROUNDS) -> list[Trio]:
        """`rounds` prompts, each from a different pack unless one was asked for."""
        packs = [self._pack] if self._pack else list(PACKS)
        self._rng.shuffle(packs)
        deck: list[Trio] = []
        for number in range(rounds):
            pack = packs[number % len(packs)]
            fresh = [trio for trio in pack.trios
                     if _key(trio) not in self.played and trio not in [t.options for t in deck]]
            if not fresh:  # all of it played lately: whatever was longest ago
                fresh = [min((t for t in pack.trios if t not in [d.options for d in deck]),
                             key=self._age, default=pack.trios[0])]
            deck.append(Trio(pack.name, self._rng.choice(fresh)))
        self._remember(deck)
        return deck

    def _age(self, trio) -> int:
        key = _key(trio)
        return self.played.index(key) if key in self.played else -1

    def _remember(self, deck: Iterable[Trio]) -> None:
        for trio in deck:
            key = _key(trio.options)
            self.played = [k for k in self.played if k != key] + [key]
        self.played = self.played[-HISTORY_SIZE:]
        if self._path is None:
            return
        try:
            temp = self._path.with_name(self._path.name + ".tmp")
            temp.write_text(json.dumps([sorted(key) for key in self.played], indent=1))
            temp.replace(self._path)
        except OSError as error:
            log.warning("Could not save the played prompts to %s: %s", self._path, error)

    def _load(self) -> list[frozenset[str]]:
        if self._path is None or not self._path.exists():
            return []
        try:
            return [frozenset(name_key(option) for option in trio)
                    for trio in json.loads(self._path.read_text())][-HISTORY_SIZE:]
        except (OSError, ValueError, TypeError, AttributeError) as error:
            log.warning("Ignoring the unreadable played prompts file %s: %s", self._path, error)
            return []


def _key(trio: Iterable[str]) -> frozenset[str]:
    return frozenset(name_key(option) for option in trio)
