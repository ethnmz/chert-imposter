"""Plain-code Impostor game state machine, word pairs (game.words) and host script (game.script)."""

from game.machine import (
    DISCUSSION_SECONDS,
    MAX_PLAYERS,
    MAX_ROUNDS,
    MIN_PLAYERS,
    Choice,
    Game,
    GameError,
    Outcome,
    Phase,
    Result,
    WordPair,
    name_key,
)

__all__ = [
    "DISCUSSION_SECONDS",
    "MAX_PLAYERS",
    "MAX_ROUNDS",
    "MIN_PLAYERS",
    "Choice",
    "Game",
    "GameError",
    "Outcome",
    "Phase",
    "Result",
    "WordPair",
    "name_key",
]
