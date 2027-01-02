"""The Trivia questions (CHE-69), and which ones come up next.

`packs.json` holds four packs: Pop Culture, Music, Movies and Random Facts. Each has
questions worth 100, 200 and 300. Add or fix them there, no code needed: `problem` says
what a question has to be like, and tests/test_trivia_game.py checks every one.

`Deck` deals a game: easy questions first, a different pack for each player in a lap, and
the questions asked longest ago. It remembers what was asked in a JSON file, like the
Impostor word pairs.
"""

from __future__ import annotations

import json
import logging
import random
from pathlib import Path

from game.machine import name_key
from game.trivia.answers import is_number, read_answer
from game.trivia.machine import CHOICES, TIERS, Question

log = logging.getLogger(__name__)

PACKS_FILE = Path(__file__).with_name("packs.json")
MAX_QUESTION = 60  # letters: one line on the card people can still read
MAX_OPTION = 22  # letters: one line of the board on the tile
HISTORY_SIZE = 500  # questions remembered across calls: more than all the packs hold


def problem(question: Question) -> str | None:
    """What is wrong with a question, or None if it can be asked."""
    if question.points not in TIERS:
        return f"points must be one of {TIERS}"
    if not question.text.strip().endswith("?") or len(question.text) > MAX_QUESTION:
        return f"it must be a question of at most {MAX_QUESTION} letters"
    if len({name_key(option) for option in question.options}) != CHOICES:
        return "it needs four different options"
    if any(not option.strip() or len(option) > MAX_OPTION for option in question.options):
        return f"an option has 1 to {MAX_OPTION} letters"
    if question.answer not in question.options:
        return "the answer must be one of the options"
    for number, option in enumerate(question.options, 1):
        if is_number(option) or read_answer(option, question.options) != number:
            return f"{option!r}, said out loud, could be taken for something else"
    return None


def load_packs(path: Path = PACKS_FILE) -> dict[str, tuple[Question, ...]]:
    """Pack name -> its questions. A bad question is skipped with a warning."""
    packs = {}
    for pack, entries in json.loads(path.read_text(encoding="utf-8")).items():
        questions = []
        for entry in entries:
            question = Question(pack, entry["points"], entry["question"],
                                (entry["answer"], *entry["wrong"]), entry["answer"])
            if wrong := problem(question):
                log.warning("Skipping a question in %s (%s): %s", pack, wrong, question.text)
            else:
                questions.append(question)
        if questions:
            packs[pack] = tuple(questions)
    if not packs:
        raise ValueError(f"No usable questions in {path}")
    return packs


PACKS = load_packs()


def find_pack(name: str | None) -> str | None:
    """A pack by name, ignoring case, spaces and punctuation: "pop culture", "PopCulture"."""
    def squashed(text: str) -> str:
        return "".join(c for c in text.casefold() if c.isalnum())
    return next((p for p in PACKS if name and squashed(p) == squashed(name)), None)


def tier_of(lap: int, laps: int) -> int:
    """The points in a lap (0 for the first): 100s first, 300s last, as even as it gets."""
    return TIERS[lap * len(TIERS) // laps]


class Deck:
    """Deals a game's questions. `path=None` remembers this call only.

    An unreadable history file is ignored with a warning, and a failed save is logged:
    neither stops a game."""

    def __init__(self, rng: random.Random, path: Path | None = None, pack: str | None = None,
                 packs: dict[str, tuple[Question, ...]] | None = None):
        self.rng, self.path = rng, path
        packs = packs or PACKS
        self.packs = {pack: packs[pack]} if pack in packs else packs
        self.asked: list[str] = self._load()  # oldest first

    def deal(self, players: int, laps: int) -> list[Question]:
        """`laps` questions for each of `players`, lap by lap. The options are shuffled."""
        names = list(self.packs)
        self.rng.shuffle(names)
        dealt: list[Question] = []
        for lap in range(laps):
            for seat in range(players):
                # One pack further each lap, so a player gets a different one every time.
                dealt.append(self._next(names[(seat + lap) % len(names)], tier_of(lap, laps),
                                        {question.text for question in dealt}))
        self._remember([question.text for question in dealt])
        return [Question(q.category, q.points, q.text,
                         tuple(self.rng.sample(q.options, len(q.options))), q.answer)
                for q in dealt]

    def _next(self, pack: str, points: int, used: set[str]) -> Question:
        """The question from this pack and tier asked longest ago. If the game has used
        them all, one from another tier or pack; only then one again."""
        last = {text: index for index, text in enumerate(self.asked)}
        everything = [q for questions in self.packs.values() for q in questions]
        self.rng.shuffle(everything)
        return min(everything, key=lambda q: (q.text in used, q.points != points,
                                              q.category != pack, last.get(q.text, -1)))

    def _load(self) -> list[str]:
        if self.path is None or not self.path.exists():
            return []
        try:
            asked = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(asked, list) or not all(isinstance(text, str) for text in asked):
                raise ValueError("expected a list of questions")
        except (OSError, ValueError) as error:
            log.warning("Ignoring unreadable asked-questions file %s: %s", self.path, error)
            return []
        return asked[-HISTORY_SIZE:]

    def _remember(self, texts: list[str]) -> None:
        self.asked = ([t for t in self.asked if t not in texts] + texts)[-HISTORY_SIZE:]
        if self.path is None:
            return
        try:
            temp = self.path.with_name(self.path.name + ".tmp")
            temp.write_text(json.dumps(self.asked, indent=1, ensure_ascii=False), encoding="utf-8")
            temp.replace(self.path)
        except OSError as error:
            log.warning("Could not save asked questions to %s: %s", self.path, error)
