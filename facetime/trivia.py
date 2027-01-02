"""The Trivia host on the call (CHE-67, CHE-70): when to say which line, what to record, and
what the tile shows.

What the host says comes from `game.trivia.script`. Everything about being on a call
(asking, listening, joining by text) is shared with Impostor: `facetime.host` and
`facetime.scenes`. As there, every change to the game goes through `act(fn)`, and
checks the turn again inside it, because texts change the same game.
"""
from __future__ import annotations

import asyncio
import logging
import time

from facetime import mascots
from facetime.answers import play_again
from facetime.camera import lines_image, show_winner
from facetime.host import (CALL_MARGIN, ONE_AT_A_TIME, all_known, ask, check_in, direct, effect,
                           names_by_voice, read_back)
from facetime.look import ACCENT, SCORE, SOFT
from facetime.scenes import Director
from facetime.visualizer import Scene
from game import GameError, script as shared
from game.trivia import KIND, MAX_PLAYERS, MIN_PLAYERS, Phase, Trivia, script
from game.trivia.answers import is_pass, read_answer

log = logging.getLogger(__name__)

ANSWER_SECONDS = 12  # to answer out loud, or by text...
NUDGE_SECONDS = 10  # ...and this much more after the host has asked again
STEAL_SECONDS = 12
MAX_HEARD = 6  # unclear answers in one turn before the host stops listening

QUESTION_SECONDS = 40  # a usual question, start to finish...
SLOWEST_QUESTION = 65  # ...and one that nobody answers
ENDING_SECONDS = 45


def full_laps(players: int) -> int:
    """How often a whole game goes round the table. Everyone gets as many questions of each
    value: two players 6 each, three or four players 3 each."""
    return 6 if players <= 2 else 3


def laps_that_fit(left: float | None, players: int) -> int:
    """How many laps fit in the `left` seconds of the call, at the usual pace."""
    if left is None:
        return full_laps(players)
    spare = left - ENDING_SECONDS - CALL_MARGIN
    return max(0, min(full_laps(players), int(spare // (QUESTION_SECONDS * max(1, players)))))


def another_lap_fits(left: float | None, players: int) -> bool:
    """Checked before each lap: even if nobody answers anything, the ending still fits."""
    return left is None or left >= SLOWEST_QUESTION * players + ENDING_SECONDS + CALL_MARGIN


# ---- the start ------------------------------------------------------------------


async def welcome(game: Trivia, call, act, *, checkin=False, by_text=False,
                  sleep=asyncio.sleep, veterans=()) -> bool:
    """Greet, find out who is playing, and say the rules in one line."""
    if checkin and not game.players:
        if not await check_in(game, call, sleep, low=MIN_PLAYERS, high=MAX_PLAYERS,
                              greeting=script.greeting()):
            return False
    elif game.players:
        if not await read_back(call, script.welcome_back(game.players)):
            return False
    else:
        await call.say(f"{script.greeting_by_voice()} {ONE_AT_A_TIME}")
        if not await names_by_voice(game, call, act, MIN_PLAYERS, MAX_PLAYERS):
            return False
    if all_known(game.players, veterans):
        await call.say(script.rules_known())
    else:
        await call.say(f"{script.RULES} {script.how_to_answer(by_text)}")
    return True


# ---- a question -------------------------------------------------------------------


async def listen(game: Trivia, call, player: str, theirs, sleep, seconds: float,
                 poll=0.25) -> tuple[str | None, float]:
    """What `player` says, or None, and the seconds left. Returns at once if a text
    settled the turn (`theirs()` is False)."""
    waited = 0.0

    async def until_over():
        nonlocal waited
        while theirs() and waited < seconds:
            await sleep(poll)
            waited += poll

    # "picks": any words are an answer, and one spoken over the prompt counts.
    hearing = asyncio.ensure_future(call.receive(player, "picks", "voice"))
    timer = asyncio.ensure_future(until_over())
    try:
        await asyncio.wait((hearing, timer), return_when=asyncio.FIRST_COMPLETED)
        if hearing.done():
            return hearing.result(), seconds - waited
        return None, 0.0
    finally:
        for task in (hearing, timer):
            task.cancel()
        await asyncio.gather(hearing, timer, return_exceptions=True)


async def take_answer(game: Trivia, call, act, sleep, *, by_text=False) -> None:
    """Ask whoever's turn it is, and record their answer, unless a text got there first.
    Leaves the game in STEAL or ANSWERED."""
    player, phase, number = game.answering, game.phase, game.index

    def theirs(g=game) -> bool:
        return (g.answering, g.phase, g.index) == (player, phase, number)

    if phase is Phase.STEAL:
        missed = game.tries[-1]
        await call.say(script.steal(player, missed["player"], missed["choice"]))
        left, nudged = STEAL_SECONDS, False
    else:
        await call.say(script.your_answer(player))
        left, nudged = ANSWER_SECONDS, False
    for _ in range(MAX_HEARD):
        if not theirs():
            return
        heard, left = await listen(game, call, player, theirs, sleep, left)
        if not theirs():
            return
        choice = read_answer(heard, game.question.options) if heard else None
        if choice is not None:
            try:
                await act(lambda g: g.record_answer(player, choice) if theirs(g) else None)
                return
            except GameError:  # the one that was already wrong: they get to say another
                pass
        elif heard and is_pass(heard):
            break
        if not nudged and (heard or phase is Phase.QUESTION):
            nudged = True
            await call.say(script.nudge(player, by_text))
            left = NUDGE_SECONDS
        elif not heard or left <= 0:
            break
    await act(lambda g: g.pass_turn(player) if theirs(g) else None)


async def play_question(game: Trivia, call, act, sleep, *, card=None, by_text=False) -> None:
    """Read the question out, take the answer and maybe a steal, and say how it went.
    Leaves the game in ANSWERED, or in RESULT if too few players are left.

    `card()` texts it to everyone. It goes out while the host reads, and never holds up or
    breaks the question."""
    question, number = game.question, game.index
    sending = asyncio.ensure_future(card()) if card is not None and by_text else None
    try:
        await effect(call, "question")
        if game.phase is Phase.QUESTION:  # not if a restarted host comes back to a steal
            await call.say(script.turn(game.answering, question))
        await call.say(question.text)
        await call.say(script.read_options(game.open_options))
        while game.phase in (Phase.QUESTION, Phase.STEAL) and game.index == number:
            await take_answer(game, call, act, sleep, by_text=by_text)
    finally:
        if sending is not None:
            sending.cancel()  # a card that is still on its way is no use now
            for problem in await asyncio.gather(sending, return_exceptions=True):
                if isinstance(problem, Exception):
                    log.warning("The question could not be texted: %s", type(problem).__name__)
    if game.phase is not Phase.ANSWERED:
        return
    done = game.history[-1]
    if done["winner"] is not None:
        await effect(call, "clue_in")
        await call.say(script.right(done["winner"], done["points"],
                                    done["winner"] != done["player"]))
    else:
        await call.say(script.nobody(done["answer"]))


async def move_on(game: Trivia, call, act, left) -> None:
    """From ANSWERED to the next question, or to the ending."""
    here, coming = game.deck[game.index], game.coming
    if coming is not None and coming["lap"] != here["lap"]:
        if not another_lap_fits(left(), len(game.players)):
            await call.say(script.out_of_time())
            await act(lambda g: g.finish_early() if g.phase is Phase.ANSWERED else None)
            return
        if coming["question"].points > here["question"].points:
            await effect(call, "scores")
            await call.say(script.standings(game.scores))
    await act(lambda g: g.next_question() if g.phase is Phase.ANSWERED else None)


# ---- the ending -----------------------------------------------------------------------


async def tell(game: Trivia, call, act, recap=None) -> None:
    """Who won, with a drum roll. The recap goes out once it has been said."""
    result = game.result
    if result.stopped:
        await call.say(script.stopped())
    else:
        await call.say(script.result_start(result))
        await effect(call, "drumroll")
        await call.say(script.result_answer(result))
        await effect(call, "reveal")
    sending = (asyncio.ensure_future(recap())
               if recap is not None and result.questions else None)
    try:
        if not result.stopped:
            await effect(call, "crew_wins" if result.winners else "imp_wins")
            await call.say(script.result_rest(result))
    finally:
        if sending is not None:
            for problem in await asyncio.gather(sending, return_exceptions=True):
                if isinstance(problem, Exception):
                    log.warning("The recap failed: %s", type(problem).__name__)
    # Only now: a host that restarts before this repeats the ending.
    await act(lambda g: g.mark_revealed() if g.phase is Phase.RESULT else None)


def card_image(result, foot=0, who=None):
    """The last card, for the host's tile. `foot`: see `facetime.camera.card_image`."""
    top = script.ranked(result.scores)[:MAX_PLAYERS]
    facts = [(f"{label}: {value}", 34, SOFT, 8) for label, value in script.facts(result)]
    return lines_image(script.caption(result).upper(),
                       [(script.subtitle(result), 42, ACCENT, 22), *facts,
                        ("   ".join(f"{name} {points}" for name, points in top), 32, SCORE, 0)],
                       foot, who or mascots.pick(KIND))


async def show_card(room, result) -> None:
    """Decoration: whatever goes wrong, the host still says goodbye."""
    try:
        await show_winner(room, result, card_image, bool(result.winners))
    except Exception:
        log.warning("could not show the last card", exc_info=True)


# ---- a whole call -----------------------------------------------------------------------


async def host_session(game: Trivia, call, *, deal, card=None, recap=None, act=None, room=None,
                       sleep=asyncio.sleep, checkin=False, by_text=False, call_limit=None,
                       clock=time.monotonic, veterans=(), max_games=10):
    """A whole call: who is playing, then games until they stop.

    `deal(players, laps)` returns the questions (`game.trivia.packs.Deck.deal`).
    `card()` and `recap()` text everyone the cards (`imessage.trivia`).
    `by_text`: players can text their answers too. Without it (rehearsals) it's voice only.
    `call_limit`: seconds until Chert ends the call, counted from now. A game gets only
    as many laps as still fit, and "play again?" is asked only if two do.
    A game saved mid-play goes on where it was.
    Returns the last Result, or None if nobody played.
    """
    act = act or direct(game)
    started = clock()

    def left() -> float | None:
        return None if call_limit is None else call_limit - (clock() - started)

    def seats() -> int:
        return len(game.players) + len(game.waiting)

    if game.phase is Phase.ENDED:
        return game.result
    if game.phase is Phase.LOBBY:
        if not await welcome(game, call, act, checkin=checkin, by_text=by_text,
                             sleep=sleep, veterans=veterans):
            await act(lambda g: g.end_session())
            return None
    elif game.phase is not Phase.RESULT:
        await call.say(script.back_mid_game())
    elif game.reveal_pending:
        await call.say(script.back_for_result())

    for _ in range(max_games):
        if game.phase is Phase.LOBBY or (game.phase is Phase.RESULT and not game.reveal_pending):
            # Dealt inside `act`, so nobody can join or leave between the count and the deal.
            def start(g):
                if len(g.players) + len(g.waiting) < MIN_PLAYERS:
                    return False
                table = len(g.players) + len(g.waiting)
                g.start_game(deal(table, max(1, laps_that_fit(left(), table))))
                return True
            if not await act(start):
                await call.say(script.too_few_to_play())
                break
            if game.game_number > 1:
                await call.say(script.next_game(game.game_number))
        while game.phase in (Phase.QUESTION, Phase.STEAL, Phase.ANSWERED):
            if game.phase is not Phase.ANSWERED:  # else the host restarted between two questions
                await play_question(game, call, act, sleep, card=card, by_text=by_text)
            if game.phase is Phase.ANSWERED:
                await move_on(game, call, act, left)
        await tell(game, call, act, recap)
        result = game.result
        texted = recap is not None and bool(result.questions)
        # The card stays up while the host talks, as in Impostor (CHE-26).
        showing = (asyncio.ensure_future(show_card(room, result))
                   if room is not None and result.questions else None)
        try:
            if laps_that_fit(left(), seats()) < 2 or seats() < MIN_PLAYERS:
                await act(lambda g: g.end_session())
                await call.say(shared.call_back(texted))
                await effect(call, "bye")
                return result
            again, _ = await ask(call, None, "again", shared.play_again_prompt())
        except asyncio.CancelledError:  # everyone hung up: nobody is watching the card
            if showing is not None:
                showing.cancel()
                showing = None
            raise
        finally:
            if showing is not None:
                await showing
        if not play_again(again):
            break
    result = game.result
    await act(lambda g: g.end_session())
    await call.say(script.goodbye(recap is not None and result is not None
                                  and bool(result.questions)))
    await effect(call, "bye")
    return result


# ---- the tile ------------------------------------------------------------------------------


class TriviaDirector(Director):
    """What the tile shows at each moment (see `facetime.scenes.Director`). The question
    itself is too long for it: the host reads it out, and everyone has it as a card.

    moment                          the tile shows
    ------------------------------  ------------------------------------------------
    joining by text                 a phone; a dot per player joined
    whose question it is            their name on a card, with the category and points
    the options, and the answer     the numbered options that are left, on the board
    a miss                          the next player's name on a card, "can you steal it?"
    right, or nobody got it         a tick and a happy face; an unimpressed look
    the scores so far               the board, a line per player
    the ending                      a drum roll, then a dance
    """

    def _says(self, text: str) -> None:
        self._saying = text
        if self._game.phase is Phase.LOBBY:
            if text == script.greeting():
                self._checking_in = True
            elif text.startswith((shared.checked_in(list(self._game.players)),
                                  shared.too_few_checked_in(len(self._game.players), MIN_PLAYERS))):
                self._checking_in = False

    def _plays(self, name: str) -> None:
        self._effect = name

    def _said(self, text: str) -> None:
        pass

    def _now(self) -> Scene:
        game, saying = self._game, self._saying
        kind = self._waiting[1] if self._waiting else ""
        if game.phase is Phase.LOBBY:
            if self._checking_in:
                joined = len(game.players)
                return Scene(icon="phone", dots=(joined, max(MIN_PLAYERS, joined)))
            return Scene(face="listening") if self._waiting else Scene()
        if game.phase in (Phase.QUESTION, Phase.STEAL):
            return self._asking()
        if game.phase is Phase.ANSWERED:
            if self._effect == "scores" or saying == script.standings(game.scores):
                return Scene(clues=tuple((name, str(points))
                                         for name, points in script.ranked(game.scores)))
            if game.history[-1]["winner"] is None:
                return Scene(face="unimpressed")
            return Scene(icon="tick", face="happy")
        result = game.result
        if game.phase is Phase.RESULT and result is not None:
            if self._waiting and kind == "again":
                return Scene(icon="again", face="happy")
            if result.stopped:
                return Scene(face="sad")
            if self._effect == "drumroll":
                return Scene(icon="waiting", hold=True, face="suspicious", shake=True)
            if self._effect == "reveal" or saying == script.result_answer(result):
                return Scene(icon="exclamation", face="surprised")
            if saying == script.result_start(result):
                return Scene(face="suspicious", shake=True)
            return Scene(face="happy", hop=True) if result.winners else Scene(face="laughing")
        if game.phase is Phase.ENDED:
            return Scene(face="happy" if result is not None else "sad")
        return Scene()

    def _asking(self) -> Scene:
        game, saying, question = self._game, self._saying, self._game.question
        if saying == script.back_mid_game():
            return Scene(face="nervous")
        if game.phase is Phase.STEAL:
            missed = game.tries[-1]
            if saying == script.steal(game.answering, missed["player"], missed["choice"]):
                return Scene(name=game.answering, label="Can you steal it?", face="smug")
        elif self._effect == "question" or saying in (script.turn(game.answering, question),
                                                      question.text):
            return Scene(name=game.answering, label=f"{question.category} {question.points}",
                         face="thinking")
        return Scene(clues=tuple((str(number), option) for number, option in game.open_options),
                     face="listening" if self._waiting else "plain")
