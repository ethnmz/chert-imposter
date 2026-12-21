"""Word pairs for Impostor (CHE-11).

A good pair is two things from the same category that are close enough that
clues for one could plausibly fit the other, but different enough that a
careful listener can spot the odd one out (Sour Patch Kids vs. Swedish Fish).

`choose_pair` is what the host calls. It asks Claude for a fresh pair when a
client is given, checks the answer in plain code, and falls back to the
curated `WORD_BANK` on any failure, so a game can always start.

`PlayedPairs` remembers what was played across calls (CHE-31). A quick game
is one game per call, so a list kept only for the call is always empty and
the same pair kept coming back. The category is picked in plain code, away
from the last few, so Claude is not asked the same open question every time.
"""

from __future__ import annotations

import json
import logging
import random
from collections.abc import Iterable
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel

from game.machine import WordPair, name_key

if TYPE_CHECKING:
    import anthropic

log = logging.getLogger(__name__)

MODEL = "claude-opus-5-5"
MAX_WORD_LENGTH = 30  # it has to be easy to say out loud and read in a text
HISTORY_SIZE = 40  # pairs remembered across calls (about the size of the bank)
RECENT_CATEGORIES = 3  # the next pair's category differs from the last this many

# Curated pairs: the fallback, and the examples Claude is shown.
WORD_BANK: tuple[WordPair, ...] = (
    WordPair("Candy", "Sour Patch Kids", "Swedish Fish"),
    WordPair("Candy", "Twix", "Kit Kat"),
    WordPair("Fast food", "McDonald's", "Burger King"),
    WordPair("Fast food", "Chipotle", "Qdoba"),
    WordPair("Drinks", "Coffee", "Tea"),
    WordPair("Drinks", "Coke", "Pepsi"),
    WordPair("Breakfast", "Pancakes", "Waffles"),
    WordPair("Desserts", "Cupcake", "Muffin"),
    WordPair("Fruit", "Lemon", "Lime"),
    WordPair("Fruit", "Strawberry", "Raspberry"),
    WordPair("Animals", "Dolphin", "Shark"),
    WordPair("Animals", "Alligator", "Crocodile"),
    WordPair("Animals", "Rabbit", "Hamster"),
    WordPair("Places", "Beach", "Lake"),
    WordPair("Places", "Library", "Bookstore"),
    WordPair("Places", "Airport", "Train station"),
    WordPair("Campus", "Dorm", "Apartment"),
    WordPair("Campus", "Midterm", "Final"),
    WordPair("Apps", "Instagram", "TikTok"),
    WordPair("Apps", "Spotify", "Apple Music"),
    WordPair("Apps", "Uber", "Lyft"),
    WordPair("Movies", "Harry Potter", "Lord of the Rings"),
    WordPair("Movies", "Toy Story", "Finding Nemo"),
    WordPair("Sports", "Basketball", "Volleyball"),
    WordPair("Sports", "Tennis", "Badminton"),
    WordPair("Sports", "Skiing", "Snowboarding"),
    WordPair("Holidays", "Halloween", "Thanksgiving"),
    WordPair("Holidays", "Christmas", "New Year's Eve"),
    WordPair("Things at home", "Couch", "Bed"),
    WordPair("Things at home", "Shower", "Bathtub"),
    WordPair("Weather", "Snow", "Hail"),
    WordPair("Music", "Guitar", "Ukulele"),
    WordPair("Music", "Concert", "Music festival"),
    WordPair("Jobs", "Doctor", "Nurse"),
    WordPair("Jobs", "Firefighter", "Police officer"),
    WordPair("Clothes", "Hoodie", "Sweater"),
)


# Categories Claude is asked for: the bank's, plus a few more for variety.
CATEGORIES: tuple[str, ...] = tuple(sorted({p.category for p in WORD_BANK} | {
    "Snacks", "TV shows", "Video games", "Cities", "Board games", "School subjects",
    "Superheroes", "Pizza toppings", "Ice cream flavors", "Pets", "Cars", "Kitchen things",
}))


class PlayedPairs:
    """Pairs already played, oldest first, kept in a JSON file across calls.

    No file (`path=None`) keeps them in memory only. An unreadable file is
    ignored with a warning, and a failed save is logged: neither stops a game.
    """

    def __init__(self, path: Path | None = None, size: int = HISTORY_SIZE):
        self.path, self.size = path, size
        self.pairs: list[WordPair] = self._load()

    def _load(self) -> list[WordPair]:
        if self.path is None or not self.path.exists():
            return []
        try:
            pairs = [WordPair(**item) for item in json.loads(self.path.read_text())]
        except (OSError, ValueError, TypeError) as error:
            log.warning("Ignoring unreadable played-pairs file %s: %s", self.path, error)
            return []
        return pairs[-self.size:]

    def add(self, pair: WordPair) -> None:
        key = _key(pair)
        self.pairs = [p for p in self.pairs if _key(p) != key] + [pair]
        self.pairs = self.pairs[-self.size:]
        if self.path is None:
            return
        try:
            temp = self.path.with_name(self.path.name + ".tmp")
            temp.write_text(json.dumps([asdict(p) for p in self.pairs], indent=1))
            temp.replace(self.path)
        except OSError as error:
            log.warning("Could not save played pairs to %s: %s", self.path, error)

    def recent_categories(self, count: int = RECENT_CATEGORIES) -> list[str]:
        """The categories of the last `count` pairs, newest first."""
        return [p.category for p in reversed(self.pairs[-count:])]


def pick_category(rng: random.Random, avoid: Iterable[str] = ()) -> str:
    """A category for Claude, not one of `avoid` (compared ignoring case)."""
    avoid_keys = {name_key(c) for c in avoid}
    fresh = [c for c in CATEGORIES if name_key(c) not in avoid_keys]
    return rng.choice(fresh or list(CATEGORIES))


class _PairAnswer(BaseModel):
    category: str
    common: str
    odd: str


def is_valid_pair(pair: WordPair) -> bool:
    """Plain-code check on any pair before it reaches a game."""
    words = (pair.category, pair.common, pair.odd)
    if not all(w.strip() for w in words):
        return False
    if any(len(w) > MAX_WORD_LENGTH for w in words):
        return False
    common, odd = name_key(pair.common), name_key(pair.odd)
    # Identical words, or one inside the other ("Fish" vs "Swedish Fish"), make the game trivial.
    return common != odd and common not in odd and odd not in common


def pick_from_bank(
    rng: random.Random,
    used: Iterable[WordPair] | None = None,
    avoid_categories: Iterable[str] = (),
) -> WordPair:
    """A random curated pair, avoiding ones already played when possible, and
    then the recent categories too.

    The two words are swapped half the time, so the Impostor's word is not
    always the second one listed.
    """
    played = {_key(p) for p in used or ()}
    avoid_keys = {name_key(c) for c in avoid_categories}
    unused = [p for p in WORD_BANK if _key(p) not in played]
    varied = [p for p in unused if name_key(p.category) not in avoid_keys]
    pair = rng.choice(varied or unused or list(WORD_BANK))
    return _swap(pair) if rng.random() < 0.5 else pair


def generate_pair(
    client: anthropic.Anthropic,
    *,
    category: str | None = None,
    avoid: Iterable[WordPair] | None = None,
) -> WordPair | None:
    """Ask Claude for a fresh pair. Returns None on any failure; the caller falls back."""
    import anthropic  # only needed when a client is used

    avoid_words = sorted({w for p in (avoid or set()) for w in (p.common, p.odd)})
    examples = "\n".join(f"- {p.category}: {p.common} / {p.odd}" for p in WORD_BANK[:8])
    prompt = (
        "We're playing Impostor, a party game for a group of college friends on a FaceTime call. "
        "Everyone gets the same secret word except one player, the Impostor, who gets a different "
        "but related word and doesn't know they are the Impostor. Players take turns giving one-word "
        "or short clues, then vote on who had the different word.\n\n"
        "Give one category and two words for it. The two words should be close enough that a clue "
        "for one could plausibly fit the other, and different enough that careful listeners can tell "
        "them apart. Use common things most 18 to 22 year olds in the US know. Each word should be "
        "short and easy to say out loud. Neither word may contain the other.\n\n"
        f"Good examples:\n{examples}\n"
    )
    if category:
        prompt += f"\nThe category is: {category}\n"
    if avoid_words:
        prompt += f"\nDon't use any of these words, they were already played: {', '.join(avoid_words)}\n"

    try:
        response = client.messages.parse(
            model=MODEL,
            max_tokens=2048,
            output_config={"effort": "low"},  # a quick creative choice, on a live call
            messages=[{"role": "user", "content": prompt}],
            output_format=_PairAnswer,
        )
    except anthropic.APIError as error:
        log.warning("Word pair generation failed: %s", error)
        return None
    if response.stop_reason != "end_turn" or response.parsed_output is None:
        log.warning("Word pair generation stopped early: %s", response.stop_reason)
        return None

    answer = response.parsed_output
    pair = WordPair(answer.category.strip(), answer.common.strip(), answer.odd.strip())
    taken = {name_key(w) for w in avoid_words}
    if not is_valid_pair(pair) or {name_key(pair.common), name_key(pair.odd)} & taken:
        log.warning("Rejected generated word pair: %s", pair)
        return None
    return pair


def choose_pair(
    rng: random.Random,
    client: anthropic.Anthropic | None = None,
    *,
    category: str | None = None,
    used: Iterable[WordPair] | None = None,
    avoid_categories: Iterable[str] = (),
) -> WordPair:
    """The pair for the next game: from Claude if a client is given and it answers
    well, otherwise from the curated bank. Never raises for an API problem.

    Without a `category`, one is picked here (not one of `avoid_categories`),
    so repeated calls don't hand Claude the same prompt.
    """
    used = list(used or ())
    avoid_categories = list(avoid_categories)
    if client is not None:
        topic = category or pick_category(rng, avoid_categories)
        pair = generate_pair(client, category=topic, avoid=used)
        if pair is not None:
            return _swap(pair) if rng.random() < 0.5 else pair
    return pick_from_bank(rng, used, avoid_categories)


def _swap(pair: WordPair) -> WordPair:
    return WordPair(pair.category, pair.odd, pair.common)


def _key(pair: WordPair) -> frozenset[str]:
    """The same two words in either order, ignoring case."""
    return frozenset((name_key(pair.common), name_key(pair.odd)))
