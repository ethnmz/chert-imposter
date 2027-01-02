"""The menu (CHE-77): which game the group wants to play. Plain code.

    game.menu.machine   what is on offer, and what was picked
    game.menu.choices   reads "let's play Impostor", "number two", "we're done", "go back"

How a call goes from menu to game and back is in docs/MENU.md.
"""

from game.menu.machine import GAMES, KIND, Listing, Menu, Phase

__all__ = ["GAMES", "KIND", "Listing", "Menu", "Phase"]
