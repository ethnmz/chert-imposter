"""The one owner of a running game (CHE-19).

The FaceTime host and the iMessage side both change the same `Game`. They must
not hold their own copies, and two answers must never be applied at the same
time. Everything goes through one `GameSession`:

    session = GameSession(store=Path("game.json"))
    await session.join("Ana", "+15551230001")
    await session.run(lambda game: game.start_game(pair))
    word = await session.run(lambda game: game.word_for("Ana"))

`run` applies one action at a time and saves the state after each one, so a
host that crashes mid-call can pick the game back up with `GameSession.load`.

The session also remembers each player's phone number, because the call knows
players by spoken name and iMessage knows them by phone.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from game import Game, name_key
from game.kmk import KIND as KISS_MARRY_KILL, KissMarryKill
from game.menu import Menu
from game.would_you_rather import KIND as WOULD_YOU_RATHER, WouldYouRather

# What a saved game is turned back into, by its "kind". Impostor saves have none.
GAMES = {"impostor": Game, KISS_MARRY_KILL: KissMarryKill, WOULD_YOU_RATHER: WouldYouRather}


class Messenger(Protocol):
    """What the game needs from iMessage. `/imessage` provides the real one."""

    async def send_private(self, phone: str, text: str) -> None:
        """Text one player. Used for replies."""

    async def send_card(self, phone: str, picture: bytes | None, text: str) -> None:
        """Send one player a picture, or `text` if it can't be sent. `text` says the same."""

    async def react(self, message_id: str, reaction: str = "like") -> None:
        """A tapback on a player's own text."""

    async def send_group(self, phones: list[str], text: str) -> None:
        """Text every player in one group chat. Plain text only."""


def _digits(phone: str) -> str:
    return "".join(ch for ch in phone if ch.isdigit())


class GameSession:
    def __init__(self, game: Game | KissMarryKill | WouldYouRather | Menu | None = None,
                 store: Path | None = None) -> None:
        self.game = game or Game()
        self.phones: dict[str, str] = {}  # player name -> phone number
        # Who each number on the vote card stands for. Not saved: a host that restarts
        # during the vote sends new cards (CHE-76).
        self.ballot: dict[int, str] = {}
        # The mascot on the tile, if it isn't the game's own. Not saved: the host sets it.
        self.mascot: str | None = None
        self._store = store
        self._lock = asyncio.Lock()

    def store_in(self, store: Path | None) -> None:
        """Save to this file from now on, in place of whatever game is in it."""
        self._store = store

    async def run[T](self, action: Callable[[Game], T]) -> T:
        """Apply one action to the game, alone, then save.

        A `GameError` from the action passes straight through. The game leaves
        its state unchanged in that case, so nothing is saved.
        """
        async with self._lock:
            result = action(self.game)
            self._save()
            return result

    async def join(self, name: str, phone: str) -> str:
        """Add a player and remember their phone. Returns the name as stored."""
        if not _digits(phone):
            raise ValueError("A player needs a phone number.")

        def add(game: Game) -> str:
            player = game.add_player(name)
            self.phones[player] = phone
            return player

        return await self.run(add)

    async def leave(self, name: str) -> None:
        def remove(game: Game) -> None:
            game.remove_player(name)
            key = name_key(name)
            self.phones = {p: n for p, n in self.phones.items() if name_key(p) != key}

        await self.run(remove)

    def phone_of(self, name: str) -> str | None:
        """Names match the way the game matches them: ignoring case and spaces."""
        key = name_key(name)
        return next((n for p, n in self.phones.items() if name_key(p) == key), None)

    def player_for_phone(self, phone: str) -> str | None:
        """Match a sender to a player by the trailing digits of their number.

        Chert's Shared plan only shows the last four digits of an inbound
        sender, so a short or masked number is accepted. If two players match,
        the sender is unknown and this returns None instead of guessing.
        """
        tail = _digits(phone)
        if len(tail) < 4:
            return None
        matches = [p for p, n in self.phones.items() if _digits(n).endswith(tail)]
        return matches[0] if len(matches) == 1 else None

    # ---- save and restore -------------------------------------------------

    def to_dict(self) -> dict:
        return {"game": self.game.to_dict(), "phones": dict(self.phones)}

    @classmethod
    def load(cls, store: Path) -> GameSession:
        """Restore a saved session, or start a new one if nothing was saved."""
        if not store.exists():
            return cls(store=store)
        data = json.loads(store.read_text())
        kind = GAMES[data["game"].get("kind", "impostor")]
        session = cls(kind.from_dict(data["game"]), store=store)
        session.phones = dict(data["phones"])
        return session

    def _save(self) -> None:
        if self._store is None:
            return
        # Write to a temp file and swap it in, so a crash mid-write cannot
        # leave a half-written save. Phone numbers are in it: owner-only access.
        temp = self._store.with_suffix(self._store.suffix + ".tmp")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as file:
            json.dump(self.to_dict(), file)
        os.replace(temp, self._store)
