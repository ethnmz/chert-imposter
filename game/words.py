"""Word pairs for Impostor (CHE-11).

A good pair is two things from the same category that share a setting, a
feeling or a use, so clues for one could plausibly fit the other, but that are
not each other's obvious twin or rival (Karaoke / Comedy club, not Tennis /
Pickleball; CHE-36).

The curated pairs live in `word_pairs.json` (`WORD_BANK`, CHE-48), and by
default every game takes one, rotating through all of them before any comes
back. `choose_pair` is what the host calls. Given a Claude client (the host
passes one only with `WORD_PAIRS=claude`), it asks Claude for a fresh pair
instead, checks the answer in plain code, and falls back to the bank on any
failure, so a game can always start.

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
HISTORY_SIZE = 300  # pairs remembered across calls: more than the bank holds, so it all rotates
RECENT_CATEGORIES = 6  # the next pair's category differs from the last this many

BANK_FILE = Path(__file__).with_name("word_pairs.json")


def load_bank(path: Path = BANK_FILE) -> tuple[WordPair, ...]:
    """The curated pairs (CHE-48): a JSON list of {"category", "common", "odd"}.

    Kept as data so pairs can be added or fixed without touching code. An
    invalid entry is skipped with a warning; a missing or unreadable file is
    an error, since the host can't deal without pairs.
    """
    pairs = []
    for item in json.loads(path.read_text(encoding="utf-8")):
        pair = WordPair(item["category"].strip(), item["common"].strip(), item["odd"].strip())
        if is_valid_pair(pair):
            pairs.append(pair)
        else:
            log.warning("Skipping invalid word pair in %s: %s", path, pair)
    if not pairs:
        raise ValueError(f"No usable word pairs in {path}")
    return tuple(pairs)


# The first pair anyone thinks of. Rejected if Claude suggests one (CHE-36).
OBVIOUS_PAIRS: tuple[tuple[str, str], ...] = (
    ("Coke", "Pepsi"),
    ("McDonald's", "Burger King"),
    ("Chipotle", "Qdoba"),
    ("Twix", "Kit Kat"),
    ("Coffee", "Tea"),
    ("Pancakes", "Waffles"),
    ("Cupcake", "Muffin"),
    ("Lemon", "Lime"),
    ("Strawberry", "Raspberry"),
    ("Dolphin", "Shark"),
    ("Alligator", "Crocodile"),
    ("Spotify", "Apple Music"),
    ("Uber", "Lyft"),
    ("Instagram", "TikTok"),
    ("Tennis", "Badminton"),
    ("Tennis", "Pickleball"),
    ("Skiing", "Snowboarding"),
    ("Shower", "Bathtub"),
    ("Snow", "Hail"),
    ("Guitar", "Ukulele"),
    ("Concert", "Music festival"),
    ("Doctor", "Nurse"),
    ("Hoodie", "Sweater"),
    ("Couch", "Bed"),
    ("Beach", "Lake"),
    ("Library", "Bookstore"),
    ("Midterm", "Final"),
)
_OBVIOUS = {frozenset(map(name_key, pair)) for pair in OBVIOUS_PAIRS}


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


# Curated pairs (CHE-48): where pairs come from by default, the fallback when
# Claude writes them, and the examples Claude is shown. CHE-36: not the obvious
# twin (Tennis / Pickleball). The two share a setting, a feeling or a use, so
# honest clues overlap without the words being near-synonyms.
WORD_BANK: tuple[WordPair, ...] = load_bank()

# Categories Claude is asked for: the bank's, plus a few more for variety.
CATEGORIES: tuple[str, ...] = tuple(sorted({p.category for p in WORD_BANK} | {
    "Cities", "Board games", "School subjects", "Pizza toppings", "Cars", "Kitchen things",
    "Things at a party", "Vacations", "Hobbies", "Childhood", "Bad habits", "Superpowers",
}))


def pick_from_bank(
    rng: random.Random,
    used: Iterable[WordPair] | None = None,
    avoid_categories: Iterable[str] = (),
) -> WordPair:
    """A random curated pair, never one already played until the whole bank has
    been, and away from the recent categories when possible (CHE-48). `used`
    is oldest first, as `PlayedPairs.pairs`. Once every pair has been played,
    the pick comes from the quarter played longest ago.

    The two words are swapped half the time, so the Impostor's word is not
    always the second one listed.
    """
    history = [_key(p) for p in used or ()]
    avoid_keys = {name_key(c) for c in avoid_categories}
    played = set(history)
    unused = [p for p in WORD_BANK if _key(p) not in played]
    if not unused:  # every pair has been played: the longest ago come back first
        last = {key: index for index, key in enumerate(history)}
        oldest = sorted(WORD_BANK, key=lambda p: last[_key(p)])
        unused = oldest[: max(1, len(oldest) // 4)]
    varied = [p for p in unused if name_key(p.category) not in avoid_keys]
    pair = rng.choice(varied or unused)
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
    examples = "\n".join(f"- {p.category}: {p.common} / {p.odd}" for p in WORD_BANK[::7])
    prompt = (
        "We're playing Impostor, a party game for a group of college friends on a FaceTime call. "
        "Everyone gets the same secret word except one player, the Impostor, who gets a different "
        "but related word and doesn't know they are the Impostor. Players take turns giving one-word "
        "or short clues, then vote on who had the different word.\n\n"
        "Give one category and two words for it. The two words should share a setting, a feeling or "
        "a use, so that at least three good clues fit both, and still be different enough that "
        "careful listeners can tell them apart. Do NOT pick near-synonyms, direct rivals or the "
        "first pair anyone would think of (not Coke / Pepsi, not Tennis / Pickleball): the "
        "second word should be a surprise. "
        "Use common things most 18 to 22 year olds in the US know. Each word should be "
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
    if (not is_valid_pair(pair) or _key(pair) in _OBVIOUS
            or {name_key(pair.common), name_key(pair.odd)} & taken):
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
