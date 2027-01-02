"""Trivia by text (CHE-70): each question as a card, texted answers, the recap.

    await send_question(session, messenger)       # game.phase is QUESTION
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
from game.trivia import KIND, Phase, Question, Result, Trivia, script
from game.trivia.answers import is_pass, read_answer
from imessage import cards, play
from imessage.client import ChertError
from imessage.play import ACK, LEFT_REPLY, draw, is_leave, mascot

logger = logging.getLogger(__name__)

PROFESSOR = pick(KIND)
TOO_LATE = "⏱ Too late for that one."


# ---- wording: each card, and the text that says the same -------------------------


def _hint(player: str, question: Question) -> str:
    """Whose it is, and for how much. Everyone gets the same card."""
    return f"{player}, for {question.points}. Say or text the number."


def question_text(question: Question, player: str) -> str:
    return "\n".join((f"🎓 {question.text}", "",
                      *(f"{n}. {option}" for n, option in enumerate(question.options, 1)),
                      "", _hint(player, question)))


def question_card(question: Question, player: str, who: Character = PROFESSOR) -> bytes:
    return cards.choice_card(question.text, list(enumerate(question.options, 1)),
                             foot=_hint(player, question), face="thinking", who=who)


def unclear_text(options: list[tuple[int, str]]) -> str:
    return "\n".join(("Reply with one number:", "", *(f"{n}. {o}" for n, o in options)))


def recap_text(result: Result) -> str:
    return "\n".join((
        f"🎓 {script.caption(result)}", script.subtitle(result), "",
        *(f"{label}: {value}" for label, value in script.facts(result)), "",
        *(f"{name}: {points}" for name, points in script.ranked(result.scores))))


def recap_card(result: Result, who: Character = PROFESSOR) -> bytes:
    return cards.result_card(script.caption(result), script.subtitle(result),
                             facts=script.facts(result), scores=result.scores,
                             face="happy" if result.winners else "unimpressed",
                             party=bool(result.winners), who=who)


# ---- sending ---------------------------------------------------------------------


async def send_question(session: GameSession, messenger: Messenger) -> None:
    """Text the question to everyone, since anyone may get to steal it. A card that fails
    is no loss: the host reads it out, and the options are on the tile."""

    def ask(game: Trivia):
        return game.question, game.asked, list(game.players)

    question, asked, players = await session.run(ask)
    picture = await draw(question_card, question, asked, mascot(session))
    text = question_text(question, asked)

    async def send(player: str) -> None:
        phone = session.phone_of(player)
        if phone is None:
            return
        try:
            await messenger.send_card(phone, picture, text)
        except ChertError as error:
            logger.warning("Could not send a player the question: %s", error)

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

    def apply(game: Trivia) -> str | None:
        if player not in game.players:
            return "You're in from the next game."
        if game.phase in (Phase.QUESTION, Phase.STEAL):
            number = read_answer(text, game.question.options)
            if player != game.answering:
                # Chat needs no answer. An answer out of turn does, or they'd think it counted.
                return f"It's {game.answering}'s turn." if number else None
            if number is not None:
                game.record_answer(player, number)
                return ACK  # right or wrong, the host says so on the call
            if is_pass(text):
                game.pass_turn(player)
                return ACK
            return unclear_text(game.open_options)
        if game.phase is Phase.ANSWERED and read_answer(text, game.question.options) and any(
                attempt == {"player": player, "choice": None} for attempt in game.tries):
            return TOO_LATE
        return None

    try:
        return await session.run(apply)
    except GameError as error:
        return str(error)
