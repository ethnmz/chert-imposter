"""Kiss, Marry, Kill by text (CHE-61): the options, each player's picks, the recap.

    await send_options(session, messenger)        # game.phase is PICKS
    await poll_forever(..., handle=handle_text)   # imessage.play does the polling
    await send_recap(session, messenger)          # game.phase is RESULT

Follows docs/TEXTING.md: cards with a text that says the same, and a thumbs up
instead of "got it".
"""

from __future__ import annotations

import asyncio
import logging

from app.session import GameSession, Messenger
from facetime.mascots import Character, pick
from game import GameError
from game.kmk import ACTIONS, KIND, KissMarryKill, Phase, Result, Trio, script
from game.kmk.celebs import photo
from game.kmk.picks import read_picks
from imessage import cards, play
from imessage.client import ChertError
from imessage.play import ACK, LEFT_REPLY, draw, is_leave, mascot

logger = logging.getLogger(__name__)

SMOOCH = pick(KIND)
TITLE = "Kiss, marry, kill?"
HINT = "Reply in that order, like 2 1 3"
NICE = {"Kiss": "💋", "Marry": "💍", "Kill": "🔪"}
TOO_LATE = "⏱ Too late for that one.\nThe next one's coming up."


# ---- wording: each card, and the text that says the same -------------------------


def options_text(trio: Trio) -> str:
    return "\n".join((f"💋💍🔪 {TITLE}", "",
                      *(f"{n}. {option}" for n, option in enumerate(trio.options, 1)),
                      "", HINT))


def options_card(trio: Trio, who: Character = SMOOCH) -> bytes:
    return cards.photo_card(TITLE, [(n, o, photo(o)) for n, o in enumerate(trio.options, 1)],
                            foot=HINT, face="smug", who=who)


def unclear_text(trio: Trio) -> str:
    """They picked, but not in a way that settles all three."""
    return "\n".join(("Use each one once.", "",
                      *(f"{n}. {option}" for n, option in enumerate(trio.options, 1)), "",
                      "2 1 3 means:",
                      f"Kiss {trio.options[1]}", f"Marry {trio.options[0]}",
                      f"Kill {trio.options[2]}"))


def recap_text(result: Result) -> str:
    lines = [f"🎉 {script.caption(result)}", script.subtitle(result)]
    if least := script.least_alike(result):
        lines.append(least)
    for done in result.rounds:
        if done["picks"]:
            lines.append("")
            lines += [f"{option}: " + "  ".join(f"{NICE[action]} {names}" for action, names
                                                in script.who_picked(done, option))
                      for option in done["options"]]
    return "\n".join(lines)


def recap_card(result: Result, who: Character = SMOOCH) -> bytes:
    """Who thinks alike, and under every face what each player did with them."""
    return cards.photo_result_card(
        script.caption(result), script.subtitle(result), script.least_alike(result),
        [[(option, photo(option), script.who_picked(done, option)) for option in done["options"]]
         for done in result.rounds if done["picks"]],
        face="laughing" if result.best else "unimpressed", party=bool(result.best),
        who=who)


# ---- sending ---------------------------------------------------------------------


async def send_options(session: GameSession, messenger: Messenger) -> None:
    """Text this round's three options to everyone who hasn't picked. A card that fails is
    no loss: the host says them out loud, and they're on the tile."""

    def ask(game: KissMarryKill):
        return game.trio, list(game.pending)

    trio, players = await session.run(ask)
    if not players:
        return
    picture, text = await draw(options_card, trio, mascot(session)), options_text(trio)

    async def send(player: str) -> None:
        phone = session.phone_of(player)
        if phone is None:
            return
        try:
            await messenger.send_card(phone, picture, text)
        except ChertError as error:
            logger.warning("Could not send a player the options: %s", error)

    await asyncio.gather(*(send(player) for player in players))


async def send_recap(session: GameSession, messenger: Messenger) -> str:
    return await play.send_recap(session, messenger, recap_card, recap_text)


# ---- incoming texts ----------------------------------------------------------------


async def handle_text(session: GameSession, sender_last4: str, text: str) -> str | None:
    """Apply one incoming text to the game. Returns the reply to send, if any: see
    `imessage.play.handle_text`, which this stands in for."""
    player = session.player_for_phone(sender_last4)
    if player is None:
        return None
    if is_leave(text):
        await session.leave(player)
        return LEFT_REPLY

    def apply(game: KissMarryKill) -> str | None:
        if player not in game.players:
            return "You're in from the next game."
        if game.phase is Phase.PICKS:
            picks = read_picks(text, game.trio.options)
            if len(picks) < len(ACTIONS):
                # "lol" from someone who has already picked needs no answer.
                return None if player in game.picks else unclear_text(game.trio)
            game.record_picks(player, picks)
            return ACK
        if game.phase is Phase.PICKED and player not in game.picks \
                and len(read_picks(text, game.trio.options)) == len(ACTIONS):
            return TOO_LATE
        return None

    try:
        return await session.run(apply)
    except GameError as error:
        return str(error)
