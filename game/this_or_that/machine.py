"""Deterministic This or That state machine (CHE-62).

Plain code only, like `game.machine` and `game.kmk.machine`: no clocks, no network, no AI,
and no randomness, since the prompts are handed to `start_game`. The host calls a method
for everything that happens, and reads `phase` to know what to do next.

    LOBBY -> ANSWERS -> ANSWERED -+-> RESULT -> start_game() again, or end_session() -> ENDED
                ^                 |
                +-- next_round ---+

ANSWERED is the moment between two prompts, while the host says how the group split.
Without it, a late text could count for a prompt the host hasn't read out yet.

Timeouts belong to the host. When one fires it calls `close_answers`, and the game moves
on with what it has.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from enum import StrEnum
from itertools import combinations

from game.machine import GameError, name_key

KIND = "this or that"  # the game's name in saves, and in `facetime.mascots`
MIN_PLAYERS = 2
MAX_PLAYERS = 8
ROUNDS = 8  # prompts in a game


class Phase(StrEnum):
    LOBBY = "lobby"
    ANSWERS = "answers"  # a prompt is up; players text 1 or 2
    ANSWERED = "answered"  # everyone is in, or time ran out
    RESULT = "result"
    ENDED = "ended"


@dataclass(frozen=True)
class Prompt:
    this: str
    that: str
    pack: str = ""

    @property
    def options(self) -> tuple[str, str]:
        return (self.this, self.that)


@dataclass(frozen=True)
class Result:
    """Everything the ending and the iMessage recap need."""

    game_number: int
    pack: str
    rounds: list[dict]  # {"options": [this, that], "answers": {player: option}}, as played
    pairs: list[dict]  # {"players": [a, b], "matches": n, "of": n}, most alike first
    unanimous: int  # prompts where everyone who answered (two or more) picked the same
    lone_wolf: str | None  # the one player alone in their pick most often, if there is one
    alone: dict[str, int]  # player -> times they were the only one on their side
    stopped: bool = False  # players left and too few were left to go on

    @property
    def answered(self) -> int:
        """Prompts that at least two players answered: the ones that can be compared."""
        return sum(len(done["answers"]) >= 2 for done in self.rounds)

    @property
    def best(self) -> list[dict]:
        """The pair that agreed most, or every pair level at the top. Empty if nobody
        agreed on anything."""
        top = max((pair["matches"] for pair in self.pairs), default=0)
        return [pair for pair in self.pairs if top and pair["matches"] == top]


class ThisOrThat:
    kind = KIND

    def __init__(self) -> None:
        self.phase = Phase.LOBBY
        self.players: list[str] = []
        self.waiting: list[str] = []  # joined mid-game; they play from the next game
        self.game_number = 0
        self.order: list[str] = []  # who is called first, second, ... on the first prompt
        self.deck: list[Prompt] = []  # the prompts, in order
        self.round = 0  # 1 for the first
        self.answers: dict[str, str] = {}  # this prompt: player -> option
        self.history: list[dict] = []  # finished prompts: see Result.rounds
        self.result: Result | None = None
        # False from the last prompt until the host has finished the ending, so a
        # restarted host knows to repeat it.
        self.revealed = True

    # ---- roster -----------------------------------------------------------

    def add_player(self, name: str) -> str:
        """Add a player. Mid-game joiners wait and are dealt in at the next game."""
        name = name.strip()
        if not name:
            raise GameError("A player needs a name.")
        if self.phase is Phase.ENDED:
            raise GameError("The session has ended.")
        if self._find(name, self.players + self.waiting) is not None:
            raise GameError(f"{name} is already in the game.")
        if len(self.players) + len(self.waiting) >= MAX_PLAYERS:
            raise GameError(f"The game is full ({MAX_PLAYERS} players).")
        (self.players if self.phase in (Phase.LOBBY, Phase.RESULT) else self.waiting).append(name)
        return name

    def remove_player(self, name: str) -> None:
        """A player left. What they answered on earlier prompts still counts."""
        waiting = self._find(name, self.waiting)
        if waiting is not None:
            self.waiting.remove(waiting)
            return
        player = self._player(name)
        self.players.remove(player)
        if self.phase not in (Phase.ANSWERS, Phase.ANSWERED):
            return
        if self.phase is Phase.ANSWERS:
            self.answers.pop(player, None)
        if len(self.players) < MIN_PLAYERS:
            self._finish(stopped=True)
        elif self.phase is Phase.ANSWERS and not self.pending:
            self.close_answers()

    # ---- a game -------------------------------------------------------------

    def start_game(self, deck: Sequence[Prompt], order: Sequence[str] = ()) -> None:
        """Start a game of `len(deck)` prompts. Also used for "play again".

        `order`: who is called in turn. Anyone it leaves out goes last, in join order."""
        self._require(Phase.LOBBY, Phase.RESULT)
        # Check everything before changing anything, so a GameError leaves the state as it was.
        if len(self.players) + len(self.waiting) < MIN_PLAYERS:
            raise GameError(f"Need at least {MIN_PLAYERS} players.")
        if not deck:
            raise GameError("A game needs at least one prompt.")
        if any(name_key(p.this) == name_key(p.that) or not p.this.strip() or not p.that.strip()
               for p in deck):
            raise GameError("Each prompt needs two different options.")
        self.players += self.waiting
        self.waiting = []
        named = [p for name in order if (p := self._find(name, self.players)) is not None]
        self.order = list(dict.fromkeys(named + self.players))
        self.game_number += 1
        self.deck = list(deck)
        self.round = 1
        self.answers = {}
        self.history = []
        self.result = None
        self.revealed = True
        self.phase = Phase.ANSWERS

    @property
    def prompt(self) -> Prompt | None:
        """This round's prompt."""
        return self.deck[self.round - 1] if 0 < self.round <= len(self.deck) else None

    # ---- answering ----------------------------------------------------------

    @property
    def turn_order(self) -> list[str]:
        """Who shouts first, second and so on, the same all game: it is only said once."""
        return [p for p in self.order or self.players if p in self.players]

    @property
    def pending(self) -> list[str]:
        """Who hasn't answered yet."""
        if self.phase is not Phase.ANSWERS:
            return []
        return [p for p in self.players if p not in self.answers]

    def record_answer(self, name: str, option: str) -> None:
        """One of the two. It can be changed until the last player's is in."""
        self._require(Phase.ANSWERS)
        player = self._player(name)
        chosen = next((o for o in self.prompt.options if name_key(o) == name_key(option)), None)
        if chosen is None:
            raise GameError(f"Pick {self.prompt.this} or {self.prompt.that}.")
        self.answers[player] = chosen
        if not self.pending:
            self.close_answers()

    def retract(self, names: Sequence[str]) -> None:
        """Forget these players' picks on this prompt, to hear them again."""
        self._require(Phase.ANSWERS)
        for name in names:
            self.answers.pop(name, None)

    def close_answers(self) -> None:
        """Everyone has answered, or time ran out: whoever is missing sits this one out."""
        self._require(Phase.ANSWERS)
        self.history.append({
            "options": list(self.prompt.options),
            "answers": {p: self.answers[p] for p in self.players if p in self.answers}})
        self.phase = Phase.ANSWERED

    @property
    def split(self) -> dict[str, list[str]]:
        """How the last closed prompt went: option -> who picked it, both options listed,
        the bigger side first (`this` first if level)."""
        if not self.history:
            return {}
        return sides(self.history[-1])

    def next_round(self) -> None:
        """On to the next prompt, or to the ending after the last one."""
        self._require(Phase.ANSWERED)
        if self.round >= len(self.deck):
            self._finish()
            return
        self.round += 1
        self.answers = {}
        self.phase = Phase.ANSWERS

    # ---- end --------------------------------------------------------------------

    def end_session(self) -> None:
        self.phase = Phase.ENDED

    def mark_revealed(self) -> None:
        """The host finished the ending (said it, recap sent)."""
        self._require(Phase.RESULT)
        self.revealed = True

    @property
    def reveal_pending(self) -> bool:
        """The prompts are over, but the host hasn't finished the ending."""
        return self.phase is Phase.RESULT and not self.revealed

    # ---- save and restore (host crash recovery) ---------------------------------

    def to_dict(self) -> dict:
        """JSON-safe snapshot of the whole state."""
        return {
            "kind": KIND,
            "phase": self.phase.value,
            "players": list(self.players),
            "waiting": list(self.waiting),
            "game_number": self.game_number,
            "order": list(self.order),
            "deck": [asdict(p) for p in self.deck],
            "round": self.round,
            "answers": dict(self.answers),
            "history": [_copied(done) for done in self.history],
            "result": asdict(self.result) if self.result else None,
            "revealed": self.revealed,
        }

    @classmethod
    def from_dict(cls, data: dict) -> ThisOrThat:
        game = cls()
        game.phase = Phase(data["phase"])
        game.players = list(data["players"])
        game.waiting = list(data["waiting"])
        game.game_number = data["game_number"]
        game.order = list(data.get("order") or data["players"])
        game.deck = [Prompt(**p) for p in data["deck"]]
        game.round = data["round"]
        game.answers = dict(data["answers"])
        game.history = [_copied(done) for done in data["history"]]
        game.result = Result(**data["result"]) if data["result"] else None
        game.revealed = data["revealed"]
        return game

    # ---- internals ----------------------------------------------------------------

    @staticmethod
    def _find(name: str, names: list[str]) -> str | None:
        key = name_key(name)
        return next((n for n in names if name_key(n) == key), None)

    def _player(self, name: str) -> str:
        """Match a spoken or typed name to a player, ignoring case and spaces."""
        player = self._find(name, self.players)
        if player is None:
            raise GameError(f"{name.strip()} is not playing.")
        return player

    def _require(self, *phases: Phase) -> None:
        if self.phase not in phases:
            allowed = " or ".join(p.value for p in phases)
            raise GameError(f"Not allowed during {self.phase.value}; only during {allowed}.")

    def _finish(self, stopped: bool = False) -> None:
        alone = times_alone(self.history)
        self.result = Result(
            game_number=self.game_number,
            pack=self.deck[0].pack if self.deck else "",
            rounds=[_copied(done) for done in self.history],
            pairs=pairs_alike(self.history),
            unanimous=sum(is_unanimous(done) for done in self.history),
            lone_wolf=lone_wolf(alone),
            alone=alone,
            stopped=stopped,
        )
        self.revealed = False
        self.phase = Phase.RESULT


def _copied(done: dict) -> dict:
    return {"options": list(done["options"]), "answers": dict(done["answers"])}


def sides(done: dict) -> dict[str, list[str]]:
    """Option -> who picked it, in the order they answered. The bigger side first; `this`
    first if level."""
    picked = {option: [p for p, o in done["answers"].items() if o == option]
              for option in done["options"]}
    return dict(sorted(picked.items(), key=lambda item: -len(item[1])))


def is_unanimous(done: dict) -> bool:
    """Two or more answered, and all picked the same."""
    return len(done["answers"]) >= 2 and len(set(done["answers"].values())) == 1


def alone_on(done: dict) -> str | None:
    """The one player alone on their side, when three or more answered. With two players
    a split has no odd one out."""
    if len(done["answers"]) < 3:
        return None
    small = [names for names in sides(done).values() if len(names) == 1]
    return small[0][0] if len(small) == 1 else None


def times_alone(history: list[dict]) -> dict[str, int]:
    """Player -> how many times they were alone on their side. Only players who ever were."""
    counts = Counter(player for done in history if (player := alone_on(done)))
    return dict(counts)


def lone_wolf(alone: dict[str, int]) -> str | None:
    """The one player alone most often, at least twice. None if nobody, or it's level."""
    top = max(alone.values(), default=0)
    wolves = [player for player, times in alone.items() if times == top]
    return wolves[0] if top >= 2 and len(wolves) == 1 else None


def pairs_alike(history: list[dict]) -> list[dict]:
    """How often each two players picked the same, over the prompts both answered.

    Most matches first, then in the order they first answered."""
    players = list(dict.fromkeys(p for done in history for p in done["answers"]))
    pairs = []
    for a, b in combinations(players, 2):
        both = [done["answers"] for done in history if a in done["answers"] and b in done["answers"]]
        if both:
            pairs.append({"players": [a, b], "of": len(both),
                          "matches": sum(answers[a] == answers[b] for answers in both)})
    return sorted(pairs, key=lambda pair: -pair["matches"])
