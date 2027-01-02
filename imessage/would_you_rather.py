"""Would You Rather by text (CHE-74): NEXT, AGAIN and DONE, and nothing else.

Nobody signs up, so the sender is unknown and there is nobody to answer: the card changing
on the tile is the answer. `imessage.play.poll_forever` does the polling.
"""

from __future__ import annotations

from app.session import GameSession
from game.would_you_rather.commands import read_command


async def handle_text(session: GameSession, sender_last4: str, text: str) -> None:
    """Carry out a texted command. Anything else, or one that comes while the host is
    reading, is ignored."""
    command = read_command(text, session.game.phase, typed=True)
    if command:
        await session.run(lambda game: game.obey(command))
