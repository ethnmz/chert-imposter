"""Correlate one pending host prompt with one verified response.

The transport supplies verified player names, never names guessed from words
or active-speaker volume. Each transcript must retain the turn ID captured
at speech onset, even if recognition finishes during a later turn.
"""
import asyncio
from dataclasses import dataclass


# Prompts anyone may answer: who speaks doesn't matter for these.
OPEN_KINDS = frozenset({"name", "count", "again", "discussion", "shouts"})


@dataclass(frozen=True)
class Turn:
    number: int
    player: str | None
    kind: str
    source: str


class TurnCall:
    def __init__(self, say, listen, effect=None):
        self.say = say
        self.effect = effect  # plays a sound effect by name, if the transport can
        self._listen = listen
        self._serial = 0
        self._pending = None

    async def receive(self, player, kind, source):
        if self._pending is not None:
            raise RuntimeError("Another turn is already active")
        self._serial += 1
        turn = Turn(self._serial, player, kind, source)
        reply = asyncio.get_running_loop().create_future()
        self._pending = turn, reply
        listening = None
        try:
            # The adapter can reject voice immediately if no verified route
            # exists, so the host can request an attributed text response.
            if source != "text":  # open voice at once, before anyone can speak
                return await reply if await self._listen(turn) else None
            # A text listener keeps waiting while voice is open too, so an
            # answer ends the turn even if the listener hasn't returned.
            listening = asyncio.ensure_future(self._listen(turn))
            await asyncio.wait([listening, reply], return_when=asyncio.FIRST_COMPLETED)
            if not reply.done() and not listening.result():
                return None
            return await reply
        finally:
            self._pending = None
            reply.cancel()
            if listening is not None:
                listening.cancel()
                await asyncio.gather(listening, return_exceptions=True)

    def submit(self, turn, player, text):
        """Call on the session event loop with the original turn token."""
        if not self._pending:
            return False
        expected, reply = self._pending
        if turn is not expected or reply.done() or not text.strip():
            return False
        if expected.player is None:
            if expected.kind not in OPEN_KINDS:
                return False
        elif player != expected.player:
            return False
        reply.set_result(text.strip())
        return True
