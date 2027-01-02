"""Trivia (CHE-55): plain-code state machine, question packs and host script.

    game.trivia.machine   turns, steals, points and who wins
    game.trivia.answers   reads "2", "the second one" or "Taylor Swift"
    game.trivia.packs     the questions (packs.json), and which ones come up next
    game.trivia.script    everything the host says

The rules are in docs/TRIVIA.md.
"""

from game.trivia.machine import (
    KIND,
    MAX_PLAYERS,
    MIN_PLAYERS,
    TIERS,
    Phase,
    Question,
    Result,
    Trivia,
)

__all__ = [
    "KIND",
    "MAX_PLAYERS",
    "MIN_PLAYERS",
    "TIERS",
    "Phase",
    "Question",
    "Result",
    "Trivia",
]
