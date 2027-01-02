"""The games on the menu, and which one the group picked.

    OPEN -> PICKED, or ENDED when they're done for today

It has the shape of a game (a phase, `remove_player`), so `app.session.GameSession` can
hold it and texts are read the same way. It is never saved: a host that restarts here
simply shows the menu again.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from game import kmk, machine, would_you_rather
from game.machine import GameError

KIND = "menu"


@dataclass(frozen=True)
class Listing:
    """One game on the menu, or one of anything else a menu offers."""

    kind: str  # as in `app.session.GAMES`
    name: str
    low: int
    high: int | None  # None: as many as are on the call
    heard: str  # a pattern for the ways speech-to-text writes its name

    @property
    def players(self) -> str:
        if not self.low:  # not a game: a pack of cards, say
            return ""
        return f"{self.low} to {self.high} players" if self.high else f"{self.low} or more players"


# In the order they are shown. A new game also needs a way to start: `STARTS` in
# facetime/host_agent.py.
GAMES = (
    Listing("impostor", "Impostor", machine.MIN_PLAYERS, machine.MAX_PLAYERS,
            r"impost[eo]rs?"),
    Listing(kmk.KIND, "Kiss, Marry, Kill", kmk.MIN_PLAYERS, kmk.MAX_PLAYERS,
            r"kiss\W+(?:and\W+)?(?:marry|mary|merry|married|murray)\W+(?:and\W+|or\W+)?kill|kmk"),
    Listing(would_you_rather.KIND, "Would You Rather", 2, None,
            r"would you rathers?|wyr"),
)


class Phase(StrEnum):
    OPEN = "open"
    PICKED = "picked"
    ENDED = "ended"


class Menu:
    def __init__(self, games: Sequence[Listing] = GAMES) -> None:
        self.games = tuple(games)
        self.phase = Phase.OPEN
        self.picked: Listing | None = None
        self.torn: tuple[Listing, ...] = ()  # named in the same breath: the host asks which

    def pick(self, game: Listing) -> None:
        self._require_open()
        if game not in self.games:
            raise GameError(f"{game.name} is not on the menu.")
        self.picked, self.phase = game, Phase.PICKED

    def end_session(self) -> None:
        self.phase = Phase.ENDED

    def obey(self, wanted: tuple[Listing, ...] | str | None) -> bool:
        """Carry out what `choices.read_choice` heard. False if it changes nothing."""
        if self.phase is not Phase.OPEN or not wanted:
            return False
        if wanted == "done":
            self.end_session()
        elif len(wanted) == 1:
            self.pick(wanted[0])
        else:
            self.torn = tuple(wanted)
        return True

    def asked(self) -> tuple[Listing, ...]:
        """The games to ask about, once."""
        torn, self.torn = self.torn, ()
        return torn

    def remove_player(self, name: str) -> None:
        """Nobody plays the menu: `GameSession.leave` forgets their number."""

    def to_dict(self) -> dict:
        return {"kind": KIND, "phase": self.phase.value}

    def _require_open(self) -> None:
        if self.phase is not Phase.OPEN:
            raise GameError("The menu is closed.")
