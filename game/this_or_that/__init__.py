"""This or That (CHE-50): plain-code state machine, prompt packs and host script.

    game.this_or_that.machine   the prompts, the answers and who thinks alike
    game.this_or_that.answers   reads "2" or "tacos"
    game.this_or_that.packs     the prompts (packs.json), and which come up next
    game.this_or_that.script    everything the host says

The rules are in docs/THIS_OR_THAT.md.
"""

from game.this_or_that.machine import (
    KIND,
    MAX_PLAYERS,
    MIN_PLAYERS,
    ROUNDS,
    Phase,
    Prompt,
    Result,
    ThisOrThat,
)

__all__ = ["KIND", "MAX_PLAYERS", "MIN_PLAYERS", "ROUNDS", "Phase", "Prompt", "Result",
           "ThisOrThat"]
