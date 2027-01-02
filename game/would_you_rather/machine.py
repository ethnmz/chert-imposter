"""Deterministic Would You Rather state machine (CHE-72).

Plain code only, like `game.machine`: no clocks, no network, no AI and no randomness. The
dilemmas are handed to `start_game`.

    PACK -> READING -> TALKING -> SPLIT -+-> AGAIN -> PACK, for another game
              ^                          |
              +------- next card --------+     go_back() -> PACK, and
                                               end_session() -> ENDED, from anywhere

READING is while the host reads a card out, and SPLIT the moment the percentages are up.
"Next" doesn't count then, so two people who ask at once get one card, not two.

There are no players, votes or points: the game never needs to know who is on the call.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from enum import StrEnum

from game.machine import GameError

KIND = "would you rather"  # the game's name in saves, and in `facetime.mascots`


class Phase(StrEnum):
    PACK = "pack"  # which dilemmas? The menu of packs is up
    READING = "reading"
    TALKING = "talking"  # the card stays up until someone moves on
    SPLIT = "split"  # how the answers split, for a moment
    AGAIN = "again"  # every card was played: "Play again?"
    ENDED = "ended"


CARD_UP = (Phase.READING, Phase.TALKING, Phase.SPLIT)


@dataclass(frozen=True)
class Dilemma:
    """Both options finish the sentence "Would you rather ..."."""

    this: str
    that: str
    share: int = 50  # the percentage that picks `this`: see packs.py

    def __str__(self) -> str:
        """The whole question, as the host reads it out."""
        return f"Would you rather {self.this}, or {self.that}?"


class WouldYouRather:
    def __init__(self) -> None:
        self.phase = Phase.PACK
        self.game_number = 0
        self.deck: list[Dilemma] = []
        self.card = 0  # which card is up, from 0
        # The `game.menu.Menu` of packs while it is up. Not saved: the host makes it.
        self.menu = None

    @property
    def dilemma(self) -> Dilemma | None:
        """The card on screen, if there is one."""
        return self.deck[self.card] if self.phase in CARD_UP else None

    @property
    def moment(self) -> tuple[int, int, Phase]:
        """Changes whenever anything does."""
        return self.game_number, self.card, self.phase

    def start_game(self, deck: Sequence[Dilemma]) -> None:
        self._require(Phase.PACK)
        if not deck:
            raise GameError("A game needs at least one dilemma.")
        self.deck, self.card = list(deck), 0
        self.game_number += 1
        self.phase = Phase.READING

    def finish_reading(self) -> None:
        self._require(Phase.READING)
        self.phase = Phase.TALKING

    def show_split(self) -> None:
        self._require(Phase.TALKING)
        self.phase = Phase.SPLIT

    def next_card(self) -> None:
        self._require(Phase.SPLIT)
        if self.card + 1 < len(self.deck):
            self.card += 1
            self.phase = Phase.READING
        else:
            self.phase = Phase.AGAIN

    def play_again(self) -> None:
        self._require(Phase.AGAIN)
        self.phase = Phase.PACK

    def go_back(self) -> None:
        """To the packs, from any card."""
        if self.phase in (Phase.PACK, Phase.ENDED):
            raise GameError("There is no card to go back from.")
        self.phase = Phase.PACK

    def end_session(self) -> None:
        self.phase = Phase.ENDED

    def obey(self, command: str | None) -> bool:
        """Carry out a command (see `commands`). False if it means nothing right now."""
        if command == "next" and self.phase is Phase.TALKING:
            self.show_split()
        elif command == "again" and self.phase is Phase.AGAIN:
            self.play_again()
        elif command == "back" and self.phase not in (Phase.PACK, Phase.ENDED):
            self.go_back()
        elif command == "done" and self.phase is not Phase.ENDED:
            self.end_session()
        else:
            return False
        return True

    def resume(self) -> None:
        """A host that restarted has to speak right away, or Chert ends the call. So it reads
        the card again, or asks for a pack if it was at "Play again?"."""
        if self.phase in (Phase.TALKING, Phase.SPLIT):
            self.phase = Phase.READING
        elif self.phase is Phase.AGAIN:
            self.phase = Phase.PACK

    # ---- save and restore ------------------------------------------------------------

    def to_dict(self) -> dict:
        return {"kind": KIND, "phase": self.phase.value, "game_number": self.game_number,
                "deck": [asdict(dilemma) for dilemma in self.deck], "card": self.card}

    @classmethod
    def from_dict(cls, data: dict) -> WouldYouRather:
        game = cls()
        game.phase = Phase(data["phase"])
        game.game_number = data["game_number"]
        game.deck = [Dilemma(**dilemma) for dilemma in data["deck"]]
        game.card = data["card"]
        return game

    def _require(self, phase: Phase) -> None:
        if self.phase is not phase:
            raise GameError(f"Not possible during {self.phase.value}.")
