"""This or That by text (CHE-63): a texted answer, and the recap.

Players shout their picks on the call; texting 1 or 2 works too.

    await poll_forever(..., handle=handle_text)   # imessage.play does the polling
    await send_recap(session, messenger)          # game.phase is RESULT

Follows docs/TEXTING.md: cards with a text that says the same, and a thumbs up instead of
"got it".
"""

from __future__ import annotations

import logging

from app.session import GameSession, Messenger
from facetime.mascots import Character, pick
from game import GameError
from game.this_or_that import KIND, Phase, Prompt, Result, ThisOrThat, script
from game.this_or_that.answers import read_choice
from game.this_or_that.machine import sides
from imessage import cards, play
from imessage.play import ACK, LEFT_REPLY, is_leave

logger = logging.getLogger(__name__)

DEWEY = pick(KIND)
HINT = "Reply 1 or 2"
TOO_LATE = "⏱ Too late for that one.\nThe next one's coming up."


# ---- wording: each card, and the text that says the same -------------------------


def unclear_text(prompt: Prompt) -> str:
    return "\n".join(("Just one of them:", "", f"1. {prompt.this}", f"2. {prompt.that}", "",
                      HINT))


def recap_text(result: Result) -> str:
    lines = [f"🎉 {script.caption(result)}", script.subtitle(result)]
    lines += [f"{label}: {value}" for label, value in script.facts(result)]
    for done in result.rounds:
        if done["answers"]:
            told = "  ".join(f"{option}: {', '.join(names) or 'nobody'}"
                             for option, names in sides(done).items())
            lines += ["", told]
    return "\n".join(lines)


def recap_card(result: Result, who: Character = DEWEY) -> bytes:
    """Who is most in sync, and two facts. The prompt by prompt split is in the text."""
    return cards.result_card(script.caption(result), script.subtitle(result),
                             facts=script.facts(result),
                             face="laughing" if result.best else "unimpressed",
                             party=bool(result.best), who=who)


# ---- sending ---------------------------------------------------------------------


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

    def apply(game: ThisOrThat) -> str | None:
        if player not in game.players:
            return "You're in from the next game."
        if game.phase is Phase.ANSWERS:
            option = read_choice(text, game.prompt)
            if option is None:
                # "lol" from someone who has already answered needs no answer.
                return None if player in game.answers else unclear_text(game.prompt)
            game.record_answer(player, option)
            return ACK
        if game.phase is Phase.ANSWERED and read_choice(text, game.prompt) is not None \
                and player not in game.history[-1]["answers"]:
            return TOO_LATE
        return None

    try:
        return await session.run(apply)
    except GameError as error:
        return str(error)
