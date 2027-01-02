"""Deterministic Trivia state machine (CHE-67).

Plain code only, like `game.machine`: no clocks, no network, no AI and no randomness. The
questions are handed to `start_game`. The host calls a method for everything that happens,
and reads `phase` to know what to do next.

    LOBBY -> QUESTION -+-------------> ANSWERED -+-> RESULT -> start_game() again,
               ^       +-> STEAL ------^         |             or end_session() -> ENDED
               +------- next question -----------+

One player is asked at a time, because the call's audio is one mixed track: nobody can tell
who shouted first. If they miss, the next player gets one try at the same points.

ANSWERED is the moment between two questions, so a late text can't count for the next one.

Timeouts belong to the host. When one fires it calls `pass_turn`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from enum import StrEnum

from game.machine import GameError, name_key

KIND = "trivia"  # the game's name in saves, and in `facetime.mascots`
MIN_PLAYERS = 2
MAX_PLAYERS = 4
TIERS = (100, 200, 300)  # points, easiest first
CHOICES = 4


class Phase(StrEnum):
    LOBBY = "lobby"
    QUESTION = "question"  # the player whose question it is can answer
    STEAL = "steal"  # they missed: the next player can
    ANSWERED = "answered"  # somebody got it, or nobody did
    RESULT = "result"
    ENDED = "ended"


@dataclass(frozen=True)
class Question:
    category: str
    points: int
    text: str
    options: tuple[str, ...]  # as numbered on the card, 1 to 4
    answer: str  # one of the options


@dataclass(frozen=True)
class Result:
    """Everything the ending and the iMessage recap need."""

    game_number: int
    scores: dict[str, int]  # everyone still playing, in seating order
    winners: list[str]  # more than one: a tie. Empty: nobody scored, or the game stopped
    questions: list[dict]  # as played: see `Trivia.history`
    stopped: bool = False  # players left and too few were left to go on

    @property
    def right(self) -> int:
        """How many questions somebody got."""
        return sum(done["winner"] is not None for done in self.questions)

    @property
    def steals(self) -> dict[str, int]:
        """Player -> questions they took from somebody else. Only those who did."""
        taken: dict[str, int] = {}
        for done in self.questions:
            if done["winner"] is not None and done["winner"] != done["player"]:
                taken[done["winner"]] = taken.get(done["winner"], 0) + 1
        return taken


class Trivia:
    kind = KIND

    def __init__(self) -> None:
        self.phase = Phase.LOBBY
        self.players: list[str] = []
        self.waiting: list[str] = []  # joined mid-game; they play from the next game
        self.game_number = 0
        self.order: list[str] = []  # seating: who is asked after whom
        self.deck: list[dict] = []  # {"player", "lap", "question"}: who is asked what
        self.index = 0  # the question that is up
        self.answering: str | None = None  # whose answer counts right now
        self.tries: list[dict] = []  # this question: {"player", "choice"}; None: no answer
        self.scores: dict[str, int] = {}  # this game
        # Finished: {"player", "category", "points", "text", "answer", "tries", "winner"}
        self.history: list[dict] = []
        self.result: Result | None = None
        # False from the last question until the host has finished the ending, so a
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
        """A player left. The questions still meant for them are dropped, so everyone
        else gets as many as before."""
        waiting = self._find(name, self.waiting)
        if waiting is not None:
            self.waiting.remove(waiting)
            return
        player = self._player(name)
        if self.phase not in (Phase.QUESTION, Phase.STEAL, Phase.ANSWERED):
            self.players.remove(player)
            return
        if len(self.players) - 1 < MIN_PLAYERS:
            self.players.remove(player)
            self._finish(stopped=True)  # both scores are still shown
            return
        if self.answering == player:
            self._miss(None)
        self.players.remove(player)
        self.order.remove(player)
        self.scores.pop(player, None)
        self.deck = [slot for i, slot in enumerate(self.deck)
                     if i <= self.index or slot["player"] != player]

    # ---- a game -------------------------------------------------------------

    def start_game(self, questions: Sequence[Question]) -> None:
        """Start a game. Also used for "play again". Questions go round the table, so there
        must be the same number for everyone: `len(questions)` is laps x players."""
        self._require(Phase.LOBBY, Phase.RESULT)
        # Check everything before changing anything, so a GameError leaves the state as it was.
        players = self.players + self.waiting
        if len(players) < MIN_PLAYERS:
            raise GameError(f"Need at least {MIN_PLAYERS} players.")
        if not questions or len(questions) % len(players):
            raise GameError("Everyone needs the same number of questions.")
        for question in questions:
            if (len({name_key(option) for option in question.options}) != CHOICES
                    or question.answer not in question.options or question.points <= 0):
                raise GameError("A question needs four different options, one of them right.")
        self.players, self.waiting = players, []
        self.game_number += 1
        first = (self.game_number - 1) % len(players)  # somebody else starts each game
        self.order = players[first:] + players[:first]
        self.deck = [{"player": self.order[i % len(players)], "lap": i // len(players),
                      "question": question} for i, question in enumerate(questions)]
        self.scores = {player: 0 for player in players}
        self.history = []
        self.result = None
        self.revealed = True
        self._ask(0)

    @property
    def question(self) -> Question | None:
        return self.deck[self.index]["question"] if self.index < len(self.deck) else None

    @property
    def asked(self) -> str | None:
        """Whose question it is, also while somebody else tries to steal it."""
        return self.deck[self.index]["player"] if self.index < len(self.deck) else None

    @property
    def open_options(self) -> list[tuple[int, str]]:
        """(number, option) for what nobody has tried yet. Numbers stay as on the card."""
        if self.question is None:
            return []
        tried = {attempt["choice"] for attempt in self.tries}
        return [(n, o) for n, o in enumerate(self.question.options, 1) if o not in tried]

    @property
    def coming(self) -> dict | None:
        """The next question's {"player", "lap", "question"}. None after the last one."""
        return self.deck[self.index + 1] if self.index + 1 < len(self.deck) else None

    # ---- answering ------------------------------------------------------------

    def record_answer(self, name: str, number: int) -> bool:
        """`number` is the option's, 1 to 4. The first answer counts. True if it's right."""
        self._answers(name)
        option = dict(self.open_options).get(number)
        if option is None:
            if 1 <= number <= CHOICES:
                raise GameError("That one was already wrong. Pick another.")
            raise GameError(f"Pick a number from 1 to {CHOICES}.")
        if option != self.question.answer:
            self._miss(option)
            return False
        self.tries.append({"player": self.answering, "choice": option})
        self.scores[self.answering] += self.question.points
        self._close(self.answering)
        return True

    def pass_turn(self, name: str) -> None:
        """They don't know, or said nothing in time."""
        self._answers(name)
        self._miss(None)

    def next_question(self) -> None:
        """On to the next question, or to the ending after the last one."""
        self._require(Phase.ANSWERED)
        if self.coming is None:
            self._finish()
        else:
            self._ask(self.index + 1)

    def finish_early(self) -> None:
        """The call is running out. Use it between laps, so everyone had as many questions."""
        self._require(Phase.ANSWERED)
        self._finish()

    # ---- end --------------------------------------------------------------------

    def end_session(self) -> None:
        self.phase = Phase.ENDED
        self.answering = None

    def mark_revealed(self) -> None:
        """The host finished the ending (scores read out, recap sent)."""
        self._require(Phase.RESULT)
        self.revealed = True

    @property
    def reveal_pending(self) -> bool:
        """The questions are over, but the host hasn't finished the ending."""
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
            "deck": [{**slot, "question": {**asdict(slot["question"]),
                                           "options": list(slot["question"].options)}}
                     for slot in self.deck],
            "index": self.index,
            "answering": self.answering,
            "tries": [dict(attempt) for attempt in self.tries],
            "scores": dict(self.scores),
            "history": [_copied(done) for done in self.history],
            "result": asdict(self.result) if self.result else None,
            "revealed": self.revealed,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Trivia:
        game = cls()
        game.phase = Phase(data["phase"])
        game.players = list(data["players"])
        game.waiting = list(data["waiting"])
        game.game_number = data["game_number"]
        game.order = list(data["order"])
        game.deck = [{**slot, "question": Question(**{
            **slot["question"], "options": tuple(slot["question"]["options"])})}
            for slot in data["deck"]]
        game.index = data["index"]
        game.answering = data["answering"]
        game.tries = [dict(attempt) for attempt in data["tries"]]
        game.scores = dict(data["scores"])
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

    def _answers(self, name: str) -> None:
        self._require(Phase.QUESTION, Phase.STEAL)
        if self._player(name) != self.answering:
            raise GameError(f"It's {self.answering}'s turn.")

    def _ask(self, index: int) -> None:
        self.index = index
        self.tries = []
        self.answering = self.deck[index]["player"]
        self.phase = Phase.QUESTION

    def _miss(self, choice: str | None) -> None:
        """Whoever is answering missed: the next player can steal, once."""
        self.tries.append({"player": self.answering, "choice": choice})
        if self.phase is Phase.QUESTION:
            seat = self.order.index(self.answering)
            self.answering = self.order[(seat + 1) % len(self.order)]
            self.phase = Phase.STEAL
        else:
            self._close(None)

    def _close(self, winner: str | None) -> None:
        question = self.question
        self.history.append({
            "player": self.asked, "category": question.category, "points": question.points,
            "text": question.text, "answer": question.answer,
            "tries": [dict(attempt) for attempt in self.tries], "winner": winner})
        self.answering = None
        self.phase = Phase.ANSWERED

    def _finish(self, stopped: bool = False) -> None:
        top = max(self.scores.values(), default=0)
        self.result = Result(
            game_number=self.game_number,
            scores=dict(self.scores),
            winners=[p for p, points in self.scores.items()
                     if top and points == top and not stopped],
            questions=[_copied(done) for done in self.history],
            stopped=stopped,
        )
        self.answering = None
        self.revealed = False
        self.phase = Phase.RESULT


def _copied(done: dict) -> dict:
    return {**done, "tries": [dict(attempt) for attempt in done["tries"]]}
