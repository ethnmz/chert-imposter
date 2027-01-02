"""Would You Rather (CHE-57): plain-code state machine, commands and dilemmas.

    game.would_you_rather.machine    which card is up, and what comes after it
    game.would_you_rather.commands   reads "next", "play again" and "we're done"
    game.would_you_rather.packs      the dilemmas (packs.json), one pack a game

The rules are in docs/WOULD_YOU_RATHER.md.
"""

from game.would_you_rather.machine import KIND, Dilemma, Phase, WouldYouRather

__all__ = ["KIND", "Dilemma", "Phase", "WouldYouRather"]
