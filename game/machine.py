"""Deterministic Impostor game state machine (CHE-17).

Plain code only: no clocks, no network, no AI. The host (FaceTime or iMessage)
calls a method for everything that happens, and reads `phase` to know what to
do next. The only randomness is the injected `rng` (impostor pick and first
speaking order), so a seeded rng replays a game exactly.

Phases, in order:

    LOBBY -> WORDS -> CLUES -> INTERROGATION -> DECISION -+-> DISCUSSION -> VOTING -> REVEAL
                        ^                                 |                              |
                        +------ "another round" ----------+       start_game() again <---+
                                                                  or end_session() -> ENDED

A tie for the most votes goes VOTING -> TIEBREAK -> REVEAL (CHE-40).

Timeouts belong to the host. When one fires, the host calls the matching
close_*/skip_*/end_* method and the game moves on with what it has.
"""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import asdict, dataclass, field
from enum import StrEnum

MIN_PLAYERS = 3
MAX_PLAYERS = 8
MAX_ROUNDS = 3  # full game: after this many clue rounds the group has to vote
DISCUSSION_SECONDS = 60  # cap: the vote starts sooner if a player says "let's vote" or texts VOTE
TIEBREAK_SECONDS = 30  # how long the group has to agree on one of the tied players (CHE-40)


def name_key(name: str) -> str:
    """Compare names ignoring case and all whitespace: speech-to-text may hear
    "Mary Jane" as "maryjane" or "Mary  Jane"."""
    return "".join(name.split()).casefold()


class GameError(Exception):
    """An action that is not allowed in the current state. The state is unchanged."""


class Phase(StrEnum):
    LOBBY = "lobby"
    WORDS = "words"
    CLUES = "clues"
    INTERROGATION = "interrogation"
    DECISION = "decision"
    DISCUSSION = "discussion"
    VOTING = "voting"
    TIEBREAK = "tiebreak"
    REVEAL = "reveal"
    ENDED = "ended"


class Choice(StrEnum):
    CONTINUE = "continue"  # "Another round"
    VOTE = "vote"  # "Guess the Impostor"


class Outcome(StrEnum):
    CREW_WINS = "crew_wins"  # the Impostor alone got the most votes, or was picked after a tie
    IMPOSTOR_WINS = "impostor_wins"  # anyone else on top or picked, a tie nobody broke, or no votes
    IMPOSTOR_LEFT = "impostor_left"  # the Impostor dropped mid-game; nobody scores
    NOT_ENOUGH_PLAYERS = "not_enough_players"  # drops left fewer than MIN_PLAYERS; nobody scores


@dataclass(frozen=True)
class WordPair:
    category: str
    common: str  # the word everyone else gets
    odd: str  # the Impostor's word


@dataclass(frozen=True)
class Format:
    """How long a game runs. The host picks one for the session (docs/RULES.md)."""

    name: str
    max_rounds: int  # 1 means no "another round or guess?" step
    discussion_seconds: int
    questions_per_round: int  # interrogation questions after each clue round
    story_words: int  # upper bound for Claude's line before the reveal
    play_again: bool = True  # False: one game per call, then "call me back"
    # Worst case for one more game in the same call, in seconds: base + per player
    # (CHE-32). From the host-script time model in docs/RULES.md, already scaled to
    # real-call speed: every round played, the full discussion, a 30 s text vote,
    # and a tie the group argues over to the end (CHE-40, 45 s).
    game_seconds: tuple[int, int] = (0, 0)

    def worst_case_seconds(self, players: int) -> int:
        """How long another game could take with this many players."""
        base, per_player = self.game_seconds
        return base + per_player * players


# Calls last up to 15 minutes (Dec 27): the full game is the default, and a
# second one is offered only if it still fits (CHE-32).
FULL = Format("full", MAX_ROUNDS, DISCUSSION_SECONDS, questions_per_round=2, story_words=35,
              game_seconds=(419, 24))
# One clue round, one game per call. Made for Chert's old 5-minute limit (CHE-7,
# Dec 18); still available with GAME_FORMAT=quick.
QUICK = Format("quick", max_rounds=1, discussion_seconds=DISCUSSION_SECONDS, questions_per_round=1,
               story_words=25, play_again=False, game_seconds=(257, 10))
FORMATS = {f.name: f for f in (FULL, QUICK)}


@dataclass(frozen=True)
class Result:
    """Everything the reveal story and the iMessage recap need."""

    game_number: int
    outcome: Outcome
    impostor: str
    category: str
    common_word: str
    odd_word: str
    rounds: int
    votes: dict[str, str]  # voter -> who they voted for
    accused: list[str]  # who the group accused; more than one means a tie nobody broke
    clues: list[dict]  # {"round", "player", "text", "source"}; text is None when skipped
    interrogations: list[dict]  # {"round", "player", "question", "answer"}
    scores: dict[str, int]  # running total for the whole session
    format: str = FULL.name  # the Format's name (older saves have none: full)
    tied: list[str] = field(default_factory=list)  # who tied for the most votes, if anyone did


class Game:
    def __init__(self, rng: random.Random | None = None, format: Format = FULL) -> None:
        self._rng = rng or random.Random()
        self.format = format
        self.phase = Phase.LOBBY
        self.players: list[str] = []
        self.waiting: list[str] = []  # joined mid-game; they play from the next game
        self.scores: dict[str, int] = {}
        self.game_number = 0
        self.pair: WordPair | None = None
        self.impostor: str | None = None
        self.confirmed: set[str] = set()
        self.round = 0
        self.order: list[str] = []
        self.turn = 0
        self.clues: list[dict] = []
        self.interrogations: list[dict] = []
        self.decisions: dict[str, Choice] = {}  # "round or guess?" by text, one per player
        # ...and by voice (CHE-49): one entry per "round" or "vote" heard. The call is one
        # mixed track, so these can't be told apart by player and aren't limited to one each.
        self.heard: list[Choice] = []
        self.votes: dict[str, str] = {}
        self.tied: list[str] = []  # who tied for the most votes
        self.picks: dict[str, str] = {}  # tiebreak: player -> which tied player they texted
        self.result: Result | None = None
        # False from the vote count (or a stopped game) until the host has finished
        # the reveal, so a restarted host knows to repeat it (CHE-45).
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
        if self.phase in (Phase.LOBBY, Phase.REVEAL):
            self.players.append(name)
            self.scores.setdefault(name, 0)
        else:
            self.waiting.append(name)
        return name

    def remove_player(self, name: str) -> None:
        """A player dropped. Mid-game this can end the game; see Outcome."""
        waiting = self._find(name, self.waiting)
        if waiting is not None:
            self.waiting.remove(waiting)
            return
        player = self._player(name)
        self.players.remove(player)
        if self.phase in (Phase.LOBBY, Phase.REVEAL, Phase.ENDED):
            return

        if player in self.order:
            index = self.order.index(player)
            self.order.remove(player)
            if index < self.turn:
                self.turn -= 1
        self.confirmed.discard(player)
        self.decisions.pop(player, None)
        # Their vote goes, and anyone who voted for them votes again.
        self.votes = {v: t for v, t in self.votes.items() if player not in (v, t)}
        self.picks = {v: t for v, t in self.picks.items() if player not in (v, t)}
        if player in self.tied:
            self.tied.remove(player)

        if player == self.impostor:
            self._reveal(Outcome.IMPOSTOR_LEFT)
        elif len(self.players) < MIN_PLAYERS:
            self._reveal(Outcome.NOT_ENOUGH_PLAYERS)
        else:
            self._advance_if_complete()

    # ---- start and words --------------------------------------------------

    def start_game(self, pair: WordPair) -> None:
        """Deal a new game. Also used for "play again" after a reveal."""
        self._require(Phase.LOBBY, Phase.REVEAL)
        # Check everything before changing anything, so a GameError leaves the state as it was.
        if len(self.players) + len(self.waiting) < MIN_PLAYERS:
            raise GameError(f"Need at least {MIN_PLAYERS} players.")
        if name_key(pair.common) == name_key(pair.odd):
            raise GameError("The two words must be different.")
        for name in self.waiting:
            self.players.append(name)
            self.scores.setdefault(name, 0)
        self.waiting = []

        # A game that ended during the deal (round 0: nobody gave a clue) was
        # never played, so the redeal keeps its number.
        if not (self.phase is Phase.REVEAL and self.round == 0):
            self.game_number += 1
        self.pair = pair
        self.impostor = self._rng.choice(self.players)
        self.confirmed = set()
        self.round = 0
        self.order = []
        self.turn = 0
        self.clues = []
        self.interrogations = []
        self.decisions = {}
        self.heard = []
        self.votes = {}
        self.tied = []
        self.picks = {}
        self.result = None
        self.phase = Phase.WORDS

    def word_for(self, name: str) -> str:
        """The secret word to DM this player. The Impostor is not told their role."""
        if self.pair is None or self.phase in (Phase.LOBBY, Phase.ENDED):
            raise GameError("No game is running.")
        player = self._player(name)
        return self.pair.odd if player == self.impostor else self.pair.common

    def confirm_word(self, name: str) -> None:
        self._require(Phase.WORDS)
        self.confirmed.add(self._player(name))
        self._advance_if_complete()

    def close_confirmations(self) -> None:
        """Timeout: start the clues even though someone has not confirmed."""
        self._require(Phase.WORDS)
        self._start_round()

    # ---- clue rounds ------------------------------------------------------

    @property
    def current_speaker(self) -> str | None:
        if self.phase is Phase.CLUES and self.turn < len(self.order):
            return self.order[self.turn]
        return None

    def record_clue(self, name: str, text: str, source: str = "voice") -> None:
        """source is "voice" or "text" (the iMessage fallback)."""
        player = self._speaker(name)
        text = text.strip()
        if not text:
            raise GameError("A clue cannot be empty.")
        self._add_clue(player, text, source)

    def skip_clue(self, name: str) -> None:
        """Timeout: the current speaker gave no clue."""
        self._add_clue(self._speaker(name), None, "skipped")

    # ---- interrogation ----------------------------------------------------

    def record_interrogation(self, name: str, question: str, answer: str) -> None:
        self._require(Phase.INTERROGATION)
        self.interrogations.append(
            {"round": self.round, "player": self._player(name), "question": question, "answer": answer}
        )

    def end_interrogation(self) -> None:
        """After the format's last round there is no "another round" question: straight to discussion."""
        self._require(Phase.INTERROGATION)
        self.decisions = {}
        self.heard = []
        self.phase = Phase.DISCUSSION if self.round >= self.format.max_rounds else Phase.DECISION

    # ---- another round or vote --------------------------------------------

    def record_decision(self, name: str, choice: Choice) -> None:
        """A texted ROUND or VOTE. A player's later text replaces their earlier one."""
        self._require(Phase.DECISION)
        self.decisions[self._player(name)] = Choice(choice)
        self._advance_if_complete()

    def hear_decision(self, choice: Choice, times: int = 1) -> None:
        """"Round" or "vote" said on the call, `times` times (CHE-49). Nobody knows who said
        it, so it never settles the question early: the host closes it after the window."""
        self._require(Phase.DECISION)
        self.heard += [Choice(choice)] * max(0, times)

    def close_decision(self) -> None:
        """The window is over: decide with the texts and everything heard, all counted alike.
        More VOTE than ROUND means vote; a tie, or nothing at all, means another round
        (CHE-49). The round cap still ends it: after the last round nobody is asked."""
        self._require(Phase.DECISION)
        counts = Counter(self.decisions.values()) + Counter(self.heard)
        if counts[Choice.VOTE] > counts[Choice.CONTINUE]:
            self.phase = Phase.DISCUSSION
        else:
            self._start_round()

    # ---- discussion and voting --------------------------------------------

    def end_discussion(self) -> None:
        """A player called the vote (said "let's vote" or texted VOTE), or the cap ran out."""
        self._require(Phase.DISCUSSION)
        self.votes = {}
        self.phase = Phase.VOTING

    @property
    def pending_voters(self) -> list[str]:
        if self.phase is not Phase.VOTING:
            return []
        return [p for p in self._seating() if p not in self.votes]

    def record_vote(self, voter: str, target: str) -> None:
        """A vote can be changed until the last one comes in."""
        self._require(Phase.VOTING)
        voter, target = self._player(voter), self._player(target)
        if voter == target:
            raise GameError("You cannot vote for yourself.")
        self.votes[voter] = target
        self._advance_if_complete()

    def close_voting(self) -> None:
        """Timeout: tally the votes so far. Missing votes are abstentions."""
        self._require(Phase.VOTING)
        self._tally()

    # ---- breaking a tie (CHE-40) --------------------------------------------

    def tied_for(self, name: str) -> list[str]:
        """The tied players this one can pick: never themselves."""
        player = self._player(name)
        return [p for p in self.tied if p != player]

    def record_pick(self, name: str, target: str) -> None:
        """Which tied player this one says the group chose. It can be changed.

        The pick stands once more than half the players have sent the same name,
        so one player (the Impostor, say) can't decide for everyone.
        """
        self._require(Phase.TIEBREAK)
        player, target = self._player(name), self._player(target)
        if player == target:
            raise GameError("You cannot pick yourself.")
        if target not in self.tied:
            raise GameError(f"{target} is not one of the tied players.")
        self.picks[player] = target
        self._advance_if_complete()

    def close_tiebreak(self) -> None:
        """Timeout: the group didn't agree, so the tie stands and the Impostor wins."""
        self._require(Phase.TIEBREAK)
        self._reveal(Outcome.IMPOSTOR_WINS, list(self.tied))

    # ---- end --------------------------------------------------------------

    def end_session(self) -> None:
        self.phase = Phase.ENDED

    def mark_revealed(self) -> None:
        """The host finished the reveal (scores read, recap sent)."""
        self._require(Phase.REVEAL)
        self.revealed = True

    @property
    def reveal_pending(self) -> bool:
        """Votes were counted, or the game stopped, but the reveal wasn't finished.

        Never for a game that ended before any clue (a word text failed): the host
        deals again instead of revealing it.
        """
        return (self.phase is Phase.REVEAL and not self.revealed
                and self.result is not None and bool(self.result.clues))

    # ---- save and restore (host crash recovery) ---------------------------

    def to_dict(self) -> dict:
        """JSON-safe snapshot of the whole state."""
        return {
            "format": self.format.name,
            "phase": self.phase.value,
            "players": list(self.players),
            "waiting": list(self.waiting),
            "scores": dict(self.scores),
            "game_number": self.game_number,
            "pair": asdict(self.pair) if self.pair else None,
            "impostor": self.impostor,
            "confirmed": sorted(self.confirmed),
            "round": self.round,
            "order": list(self.order),
            "turn": self.turn,
            "clues": [dict(c) for c in self.clues],
            "interrogations": [dict(i) for i in self.interrogations],
            "decisions": {p: c.value for p, c in self.decisions.items()},
            "heard": [c.value for c in self.heard],
            "votes": dict(self.votes),
            "tied": list(self.tied),
            "picks": dict(self.picks),
            "result": asdict(self.result) if self.result else None,
            "revealed": self.revealed,
        }

    @classmethod
    def from_dict(cls, data: dict, rng: random.Random | None = None) -> Game:
        game = cls(rng, FORMATS[data.get("format", FULL.name)])
        game.phase = Phase(data["phase"])
        game.players = list(data["players"])
        game.waiting = list(data["waiting"])
        game.scores = dict(data["scores"])
        game.game_number = data["game_number"]
        game.pair = WordPair(**data["pair"]) if data["pair"] else None
        game.impostor = data["impostor"]
        game.confirmed = set(data["confirmed"])
        game.round = data["round"]
        game.order = list(data["order"])
        game.turn = data["turn"]
        game.clues = [dict(c) for c in data["clues"]]
        game.interrogations = [dict(i) for i in data["interrogations"]]
        game.decisions = {p: Choice(c) for p, c in data["decisions"].items()}
        game.heard = [Choice(c) for c in data.get("heard", [])]  # older saves: nothing heard
        game.votes = dict(data["votes"])
        game.tied = list(data.get("tied", []))  # older saves have no tiebreak
        game.picks = dict(data.get("picks", {}))
        game.revealed = data.get("revealed", True)  # older saves: as before, never replayed
        if data["result"]:
            game.result = Result(**{**data["result"], "outcome": Outcome(data["result"]["outcome"])})
        return game

    # ---- internals --------------------------------------------------------

    def _seating(self) -> list[str]:
        """Speaking order if there is one, else join order."""
        return list(self.order) if self.order else list(self.players)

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

    def _speaker(self, name: str) -> str:
        self._require(Phase.CLUES)
        player = self._player(name)
        if player != self.current_speaker:
            raise GameError(f"It is {self.current_speaker}'s turn, not {player}'s.")
        return player

    def _add_clue(self, player: str, text: str | None, source: str) -> None:
        self.clues.append({"round": self.round, "player": player, "text": text, "source": source})
        self.turn += 1
        self._advance_if_complete()

    def _start_round(self) -> None:
        """Round 1 is a random order; each later round starts one player further on."""
        self.round += 1
        if self.round == 1:
            self.order = list(self.players)
            self._rng.shuffle(self.order)
        else:
            self.order = self.order[1:] + self.order[:1]
        self.turn = 0
        self.phase = Phase.CLUES

    def _advance_if_complete(self) -> None:
        if self.phase is Phase.WORDS and self.confirmed >= set(self.players):
            self._start_round()
        elif self.phase is Phase.CLUES and self.turn >= len(self.order):
            self.phase = Phase.INTERROGATION
        elif self.phase is Phase.DECISION and set(self.decisions) >= set(self.players):
            self.close_decision()
        elif self.phase is Phase.VOTING and set(self.votes) >= set(self.players):
            self._tally()
        elif self.phase is Phase.TIEBREAK:
            agreed = next((p for p, n in Counter(self.picks.values()).items()
                           if n > len(self.players) / 2), None)
            if agreed is None and len(self.tied) == 1:
                agreed = self.tied[0]  # everyone they were tied with has left
            if agreed is not None:
                self._accuse([agreed])

    def _tally(self) -> None:
        counts = Counter(self.votes.values())
        top = max(counts.values(), default=0)
        accused = [p for p in self._seating() if top and counts[p] == top]
        if len(accused) > 1:
            self.tied = accused
            self.picks = {}
            self.phase = Phase.TIEBREAK
        else:
            self._accuse(accused)

    def _accuse(self, accused: list[str]) -> None:
        caught = accused == [self.impostor]
        self._reveal(Outcome.CREW_WINS if caught else Outcome.IMPOSTOR_WINS, accused)

    def _reveal(self, outcome: Outcome, accused: list[str] | None = None) -> None:
        assert self.pair is not None and self.impostor is not None
        if outcome is Outcome.CREW_WINS:
            winners = [p for p in self.players if p != self.impostor]
        elif outcome is Outcome.IMPOSTOR_WINS:
            winners = [self.impostor]
        else:
            winners = []
        for player in winners:
            self.scores[player] = self.scores.get(player, 0) + 1
        self.result = Result(
            game_number=self.game_number,
            outcome=outcome,
            impostor=self.impostor,
            category=self.pair.category,
            common_word=self.pair.common,
            odd_word=self.pair.odd,
            rounds=self.round,
            votes=dict(self.votes),
            accused=accused or [],
            clues=[dict(c) for c in self.clues],
            interrogations=[dict(i) for i in self.interrogations],
            scores=dict(self.scores),
            format=self.format.name,
            tied=list(self.tied),
        )
        self.revealed = False
        self.phase = Phase.REVEAL
