"""Everything the host says at the menu. Just a voice: no mascot has a part in it."""

from __future__ import annotations

from collections.abc import Sequence

from game.menu.machine import Listing

WELCOME = "Hey everyone! What do you want to play?"
NEXT = "What do you want to play next?"
ANOTHER = "Okay! What do you want to play instead?"
REMINDER = "Say the name of a game, or its number."
GOODBYE = "Thanks for playing! Call me back anytime."
NO_TIME = "We're almost out of time on this call. Call me back to keep playing!"


def starting(game: Listing) -> str:
    return f"{game.name} it is!"


def which(games: Sequence[Listing]) -> str:
    names = [game.name for game in games]
    return f"I heard {', '.join(names[:-1])} and {names[-1]}. Which one?"


def too_many(game: Listing, players: int) -> str:
    return f"{game.name} is for up to {game.high}, and {players} of you signed up. Pick another one!"


def too_late(game: Listing) -> str:
    return f"There isn't enough time left for {game.name}. Pick another one!"
