"""Kiss, Marry, Kill (CHE-51): plain-code state machine, celebrities and host script.

    game.kmk.machine   the rounds, the picks and who thinks alike
    game.kmk.picks     reads "2 1 3" or "marry Batman, kill Dracula"
    game.kmk.celebs    who can turn up, and their photos (game/kmk/people)
    game.kmk.script    everything the host says

The rules are in docs/KISS_MARRY_KILL.md.
"""

from game.kmk.machine import (
    ACTIONS,
    KIND,
    MAX_PLAYERS,
    MIN_PLAYERS,
    ROUNDS,
    KissMarryKill,
    Phase,
    Result,
    Trio,
)

__all__ = [
    "ACTIONS",
    "KIND",
    "MAX_PLAYERS",
    "MIN_PLAYERS",
    "ROUNDS",
    "KissMarryKill",
    "Phase",
    "Result",
    "Trio",
]
