"""Deterministic Kiss, Marry, Kill state machine (CHE-59).

Plain code only, like `game.machine`: no clocks, no network, no AI, and here no
randomness either, since the prompts are handed to `start_game`. The host calls a
method for everything that happens, and reads `phase` to know what to do next.

    LOBBY -> PICKS -> ROASTS -+-> RESULT -> start_game() again, or end_session() -> ENDED
               ^              |
               +- next round -+

Timeouts belong to the host. When one fires it calls the matching close_*/end_*
method, and the game moves on with what it has.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from enum import StrEnum
from itertools import combinations

from game.machine import GameError, name_key

KIND = "kiss marry kill"  # the game's name in saves, and in `facetime.mascots`
MIN_PLAYERS = 2
MAX_PLAYERS = 4
ROUNDS = 3
ACTIONS = ("kiss", "marry", "kill")  # the order of a numbered answer: "2 1 3"


class Phase(StrEnum):
    LOBBY = "lobby"
    PICKS = "picks"  # everyone texts who they'd kiss, marry and kill, in secret
    ROASTS = "roasts"  # the picks are read out, and a player or two defends theirs
    RESULT = "result"
    ENDED = "ended"


@dataclass(frozen=True)
class Trio:
    pack: str
    options: tuple[str, str, str]


@dataclass(frozen=True)
class Result:
    """Everything the ending and the iMessage recap need."""

    game_number: int
    rounds: list[dict]  # {"pack", "options", "picks": {player: {action: option}}}, as played
    pairs: list[dict]  # {"players": [a, b], "matches": n, "of": n}, most alike first
    favorites: dict[str, str]  # "marry" and "kill" -> the option picked most for it
    stopped: bool = False  # players left and too few were left to go on

    @property
    def best(self) -> list[dict]:
        """The pair that agreed most, or every pair level at the top. Empty if nobody
        agreed on anything."""
        top = max((pair["matches"] for pair in self.pairs), default=0)
        return [pair for pair in self.pairs if top and pair["matches"] == top]

    @property
    def played(self) -> bool:
        """Somebody's picks were read out, so there is something to tell."""
        return any(done["picks"] for done in self.rounds)


class KissMarryKill:
    kind = KIND

    def __init__(self) -> None:
        self.phase = Phase.LOBBY
        self.players: list[str] = []
        self.waiting: list[str] = []  # joined mid-game; they play from the next game
        self.game_number = 0
        self.deck: list[Trio] = []  # this game's prompts, one per round
        self.round = 0  # 1 for the first
        self.picks: dict[str, dict[str, str]] = {}  # this round: player -> action -> option
        self.history: list[dict] = []  # finished picking: see Result.rounds
        self.defenses: list[dict] = []  # {"round", "player", "question", "answer"}
        self.result: Result | None = None
        # False from the last round until the host has finished the ending, so a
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
        """A player left. What they picked in earlier rounds still counts."""
        waiting = self._find(name, self.waiting)
        if waiting is not None:
            self.waiting.remove(waiting)
            return
        player = self._player(name)
        self.players.remove(player)
        if self.phase not in (Phase.PICKS, Phase.ROASTS):
            return
        if self.phase is Phase.PICKS:
            self.picks.pop(player, None)
        if len(self.players) < MIN_PLAYERS:
            self._finish(stopped=True)
        elif self.phase is Phase.PICKS and not self.pending:
            self.close_picks()

    # ---- a game -------------------------------------------------------------

    def start_game(self, deck: Sequence[Trio]) -> None:
        """Start a game of `len(deck)` rounds. Also used for "play again"."""
        self._require(Phase.LOBBY, Phase.RESULT)
        # Check everything before changing anything, so a GameError leaves the state as it was.
        if len(self.players) + len(self.waiting) < MIN_PLAYERS:
            raise GameError(f"Need at least {MIN_PLAYERS} players.")
        if not deck:
            raise GameError("A game needs at least one round.")
        if any(len({name_key(option) for option in trio.options}) != 3 for trio in deck):
            raise GameError("Each round needs three different options.")
        self.players += self.waiting
        self.waiting = []
        self.game_number += 1
        self.deck = list(deck)
        self.round = 1
        self.picks = {}
        self.history = []
        self.defenses = []
        self.result = None
        self.revealed = True
        self.phase = Phase.PICKS

    @property
    def trio(self) -> Trio | None:
        """This round's three options."""
        return self.deck[self.round - 1] if 0 < self.round <= len(self.deck) else None

    # ---- picking ------------------------------------------------------------

    @property
    def pending(self) -> list[str]:
        """Who hasn't picked yet."""
        if self.phase is not Phase.PICKS:
            return []
        return [p for p in self.players if p not in self.picks]

    def record_picks(self, name: str, picks: dict[str, str]) -> None:
        """All three at once. They can be changed until the last player's are in."""
        self._require(Phase.PICKS)
        player = self._player(name)
        if set(picks) != set(ACTIONS) or set(picks.values()) != set(self.trio.options):
            raise GameError("Use each of the three exactly once.")
        self.picks[player] = {action: picks[action] for action in ACTIONS}
        if not self.pending:
            self.close_picks()

    def close_picks(self) -> None:
        """Everyone has picked, or time ran out: whoever is missing sits this round out."""
        self._require(Phase.PICKS)
        self.history.append({
            "pack": self.trio.pack, "options": list(self.trio.options),
            "picks": {p: dict(self.picks[p]) for p in self.players if p in self.picks}})
        self.phase = Phase.ROASTS

    # ---- defending ------------------------------------------------------------

    def record_defense(self, name: str, question: str, answer: str) -> None:
        self._require(Phase.ROASTS)
        self.defenses.append({"round": self.round, "player": self._player(name),
                              "question": question, "answer": answer})

    def end_roasts(self) -> None:
        """On to the next round, or to the ending after the last one."""
        self._require(Phase.ROASTS)
        if self.round >= len(self.deck):
            self._finish()
            return
        self.round += 1
        self.picks = {}
        self.phase = Phase.PICKS

    # ---- end --------------------------------------------------------------------

    def end_session(self) -> None:
        self.phase = Phase.ENDED

    def mark_revealed(self) -> None:
        """The host finished the ending (pairs read out, recap sent)."""
        self._require(Phase.RESULT)
        self.revealed = True

    @property
    def reveal_pending(self) -> bool:
        """The rounds are over, but the host hasn't finished the ending."""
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
            "deck": [{"pack": t.pack, "options": list(t.options)} for t in self.deck],
            "round": self.round,
            "picks": {p: dict(picks) for p, picks in self.picks.items()},
            "history": [_copied(done) for done in self.history],
            "defenses": [dict(d) for d in self.defenses],
            "result": asdict(self.result) if self.result else None,
            "revealed": self.revealed,
        }

    @classmethod
    def from_dict(cls, data: dict) -> KissMarryKill:
        game = cls()
        game.phase = Phase(data["phase"])
        game.players = list(data["players"])
        game.waiting = list(data["waiting"])
        game.game_number = data["game_number"]
        game.deck = [Trio(t["pack"], tuple(t["options"])) for t in data["deck"]]
        game.round = data["round"]
        game.picks = {p: dict(picks) for p, picks in data["picks"].items()}
        game.history = [_copied(done) for done in data["history"]]
        game.defenses = [dict(d) for d in data["defenses"]]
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
        self.result = Result(
            game_number=self.game_number,
            rounds=[_copied(done) for done in self.history],
            pairs=pairs_alike(self.history),
            favorites={action: favorite for action in ("marry", "kill")
                       if (favorite := most_picked(self.history, action))},
            stopped=stopped,
        )
        self.revealed = False
        self.phase = Phase.RESULT


def _copied(done: dict) -> dict:
    return {"pack": done["pack"], "options": list(done["options"]),
            "picks": {p: dict(picks) for p, picks in done["picks"].items()}}


def same_picks(a: dict[str, str], b: dict[str, str]) -> int:
    """How many of the three two players agree on: 0, 1 or 3."""
    return sum(a[action] == b[action] for action in ACTIONS)


def pairs_alike(history: list[dict]) -> list[dict]:
    """How much each two players agreed, over the rounds both of them picked in.

    Most matches first, then in the order they joined."""
    players = list(dict.fromkeys(p for done in history for p in done["picks"]))
    pairs = []
    for a, b in combinations(players, 2):
        both = [done["picks"] for done in history if a in done["picks"] and b in done["picks"]]
        if both:
            pairs.append({"players": [a, b], "of": len(ACTIONS) * len(both),
                          "matches": sum(same_picks(picks[a], picks[b]) for picks in both)})
    return sorted(pairs, key=lambda pair: -pair["matches"])


def most_picked(history: list[dict], action: str) -> str | None:
    """What was picked most for `action` in the whole game, the earlier one if level.
    None if nothing was picked twice: one vote is nobody's favorite."""
    counts = Counter(picks[action] for done in history for picks in done["picks"].values())
    option, times = counts.most_common(1)[0] if counts else (None, 0)
    return option if times > 1 else None
