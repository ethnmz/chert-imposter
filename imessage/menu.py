"""The menu by text (CHE-77): a game's name or number, or DONE.

Nobody has to sign up to pick, so there may be nobody to answer: the game starting is the
answer. Someone who signed up earlier in the call can still text LEAVE GAME.
"""

from __future__ import annotations

from app.session import GameSession
from game.menu.choices import read_choice
from imessage.play import LEFT_REPLY, is_leave


async def handle_text(session: GameSession, sender_last4: str, text: str) -> str | None:
    if is_leave(text):
        player = session.player_for_phone(sender_last4)
        if player is None:
            return None
        await session.leave(player)
        return LEFT_REPLY
    wanted = read_choice(text, session.game.games)
    if wanted:
        await session.run(lambda menu: menu.obey(wanted))
    return None
