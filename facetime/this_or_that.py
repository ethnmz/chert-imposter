"""The This or That host on the call (CHE-63): when to say which line, what to record, and
what the tile shows.

What the host says comes from `game.this_or_that.script`. Everything about being on a call
(asking, listening, joining by text) is shared with the other games: `facetime.host` and
`facetime.scenes`. As there, every change to the game goes through `act(fn)`, and checks the
phase again inside it, because texts change the same game.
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
from facetime.look import ACCENT, SOFT
from facetime.scenes import Director
from facetime.visualizer import Scene
from game import script as shared
from game.this_or_that import KIND, MAX_PLAYERS, MIN_PLAYERS, ROUNDS, Phase, ThisOrThat, script
from game.this_or_that.answers import read_choice
from game.this_or_that.machine import sides

log = logging.getLogger(__name__)

ANSWER_SECONDS = 20  # to text 1 or 2; over as soon as everyone has
REMINDER = 12  # the host names who is missing, once
DEFEND_SECONDS = 8  # after a split of two, or someone alone: time to argue it out
ALOUD_SECONDS = 10  # in a rehearsal: how long someone has to say theirs out loud

ROUND_SECONDS = 45  # a whole prompt at its longest: the lines, the answers and the argument
ASK_SECONDS = 12  # a rehearsal: asking one player
ENDING_SECONDS = 40
AGAIN_ROUNDS = ROUNDS // 2  # "play again?" only if at least this many prompts still fit


def rounds_that_fit(left: float | None, asked: int = 0) -> int:
    """How many prompts fit in the `left` seconds of the call. `asked`: how many players are
    asked out loud, in a rehearsal."""
    if left is None:
        return ROUNDS
    spare = left - ENDING_SECONDS - CALL_MARGIN
    return max(0, min(ROUNDS, int(spare // (ROUND_SECONDS + ASK_SECONDS * asked))))


def board(game: ThisOrThat) -> tuple[tuple[str, str], ...]:
    """The two options, numbered, for the tile."""
    return tuple((str(n), option) for n, option in enumerate(game.prompt.options, 1))


# ---- the start ------------------------------------------------------------------


async def welcome(game: ThisOrThat, call, act, *, checkin=False, by_text=False,
                  sleep=asyncio.sleep, veterans=()) -> bool:
    """Greet, find out who is playing, and say the rules in one line."""
    if checkin and not game.players:
        if not await check_in(game, call, sleep, low=MIN_PLAYERS, high=MAX_PLAYERS,
                              greeting=script.greeting(), note=""):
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
        await call.say(script.RULES if by_text else script.RULES_BY_VOICE)
    return True


# ---- a prompt ----------------------------------------------------------------------


async def collect(game: ThisOrThat, call, sleep=asyncio.sleep, poll=0.5) -> None:
    """Wait for the texts (`imessage.this_or_that.handle_text` records them): a pop for each
    one, a single reminder naming who is missing, and on after ANSWER_SECONDS."""
    waited, heard, reminded = 0.0, 0, False
    while game.phase is Phase.ANSWERS and waited < ANSWER_SECONDS:
        if len(game.answers) > heard:
            heard = len(game.answers)
            await effect(call, "clue_in")
        if not reminded and waited >= REMINDER and game.pending:
            reminded = True
            await call.say(script.still_waiting(game.pending))
        await sleep(poll)
        waited += poll


async def ask_aloud(game: ThisOrThat, call, player: str, act) -> None:
    """A rehearsal, where nobody can text: ask one player out loud, once."""
    prompt = game.prompt
    await call.say(script.ask_aloud(player, prompt))
    try:
        heard = await asyncio.wait_for(call.receive(player, "choice", "voice"), ALOUD_SECONDS)
    except asyncio.TimeoutError:
        return
    option = read_choice(heard, prompt)
    if option is not None:
        await act(lambda g: g.record_answer(player, option)
                  if g.phase is Phase.ANSWERS and player in g.players else None)
        await effect(call, "clue_in")


async def play_round(game: ThisOrThat, call, act, sleep, *, options=None,
                     by_text=False) -> None:
    """Ask, wait for everyone, say how it split, and move on. Leaves the game in the next
    prompt's ANSWERS, or in RESULT.

    `options()` texts them the card. It goes out while the host talks, and never holds up or
    breaks the round."""
    prompt, asked = game.prompt, len(game.players)
    await effect(call, "round")
    sending = asyncio.ensure_future(options()) if options is not None and by_text else None
    try:
        await call.say(script.ask(prompt, game.round, len(game.deck)))
        if game.round == 1:
            await call.say(script.how_to_answer(by_text))
        if by_text:
            await collect(game, call, sleep)
        else:
            for player in list(game.pending):
                if player in game.pending:  # may have left while another was asked
                    await ask_aloud(game, call, player, act)
        await act(lambda g: g.close_answers() if g.phase is Phase.ANSWERS else None)
    finally:
        if sending is not None:
            sending.cancel()  # a card that is still on its way is no use now
            for problem in await asyncio.gather(sending, return_exceptions=True):
                if isinstance(problem, Exception):
                    log.warning("The options could not be texted: %s", type(problem).__name__)
    if game.phase is not Phase.ANSWERED:
        return  # too few players left
    await effect(call, "votes_done")
    split = sides(game.history[-1])
    await call.say(script.split(prompt, split, asked))
    if script.defends(split):
        await sleep(DEFEND_SECONDS)
        await call.say(script.moving_on())
    await act(lambda g: g.next_round() if g.phase is Phase.ANSWERED else None)


# ---- the ending -----------------------------------------------------------------------


async def tell(game: ThisOrThat, call, act, recap=None) -> None:
    """Who is most in sync, with a drum roll. The recap goes out once it has been said."""
    result = game.result
    if result.stopped:
        await call.say(script.stopped())
    if not result.pairs:
        await call.say(script.nothing_to_tell())
        recap = None
    else:
        await call.say(script.result_start(result))
        await effect(call, "drumroll")
        await call.say(script.result_answer(result))
        await effect(call, "reveal")
    sending = asyncio.ensure_future(recap()) if recap is not None else None
    try:
        if result.pairs:
            await effect(call, "crew_wins" if result.best else "imp_wins")
            if rest := script.result_rest(result):
                await call.say(rest)
    finally:
        if sending is not None:
            for problem in await asyncio.gather(sending, return_exceptions=True):
                if isinstance(problem, Exception):
                    log.warning("The recap failed: %s", type(problem).__name__)
    # Only now: a host that restarts before this repeats the ending.
    await act(lambda g: g.mark_revealed() if g.phase is Phase.RESULT else None)


def card_image(result, foot=0, who=None):
    """The last card, for the host's tile. `foot`: see `facetime.camera.card_image`."""
    facts = [(f"{label}: {value}", 34, SOFT, 8) for label, value in script.facts(result)]
    return lines_image(script.caption(result).upper(),
                       [(script.subtitle(result), 42, ACCENT, 22), *facts], foot,
                       who or mascots.pick(KIND))


async def show_card(room, result) -> None:
    """Decoration: whatever goes wrong, the host still says goodbye."""
    try:
        await show_winner(room, result, card_image, bool(result.best))
    except Exception:
        log.warning("could not show the last card", exc_info=True)


# ---- a whole call -----------------------------------------------------------------------


async def host_session(game: ThisOrThat, call, *, deal, options=None, recap=None, act=None,
                       room=None, sleep=asyncio.sleep, checkin=False, by_text=False,
                       call_limit=None, clock=time.monotonic, veterans=(), max_games=10):
    """A whole call: who is playing, then games until they stop.

    `deal(rounds)` returns a game's prompts (`game.this_or_that.packs.Deck.deal`).
    `options()` and `recap()` text everyone the cards (`imessage.this_or_that`).
    `by_text`: answers are texted. Without it (rehearsals) the host asks out loud.
    `call_limit`: seconds until Chert ends the call, counted from now. A game gets only as
    many prompts as still fit, and "play again?" is asked only if half a game does.
    A game saved mid-play goes on where it was.
    Returns the last Result, or None if nobody played.
    """
    act = act or direct(game)
    started = clock()

    def left() -> float | None:
        return None if call_limit is None else call_limit - (clock() - started)

    def fit() -> int:
        return rounds_that_fit(left(), 0 if by_text else len(game.players) + len(game.waiting))

    if game.phase is Phase.ENDED:
        return game.result
    if game.phase is Phase.LOBBY:
        if not await welcome(game, call, act, checkin=checkin, by_text=by_text,
                             sleep=sleep, veterans=veterans):
            await act(lambda g: g.end_session())
            return None
    elif game.phase in (Phase.ANSWERS, Phase.ANSWERED):
        await call.say(script.back_mid_round())
    elif game.reveal_pending:
        await call.say(script.back_for_result())

    for _ in range(max_games):
        if game.phase is Phase.LOBBY or (game.phase is Phase.RESULT and not game.reveal_pending):
            if len(game.players) + len(game.waiting) < MIN_PLAYERS:
                await call.say(script.too_few_to_play())
                break
            deck = deal(max(1, fit()))
            await act(lambda g: g.start_game(deck))
            pack = deck[0].pack
            if game.game_number > 1:
                await call.say(script.next_game(game.game_number, pack))
            elif pack:
                await call.say(script.pack_intro(pack))
        while game.phase in (Phase.ANSWERS, Phase.ANSWERED):
            if game.phase is Phase.ANSWERED:  # the host restarted between two prompts
                await act(lambda g: g.next_round() if g.phase is Phase.ANSWERED else None)
                continue
            await play_round(game, call, act, sleep, options=options, by_text=by_text)
        await tell(game, call, act, recap)
        result = game.result
        # The card stays up while the host talks, as in Impostor (CHE-26).
        card = (asyncio.ensure_future(show_card(room, result))
                if room is not None and result.pairs else None)
        try:
            if fit() < AGAIN_ROUNDS or len(game.players) + len(game.waiting) < MIN_PLAYERS:
                await act(lambda g: g.end_session())
                await call.say(shared.call_back(recap is not None and bool(result.pairs)))
                await effect(call, "bye")
                return result
            again, _ = await ask(call, None, "again", shared.play_again_prompt())
        except asyncio.CancelledError:  # everyone hung up: nobody is watching the card
            if card is not None:
                card.cancel()
                card = None
            raise
        finally:
            if card is not None:
                await card
        if not play_again(again):
            break
    result = game.result
    await act(lambda g: g.end_session())
    await call.say(script.goodbye(recap is not None and result is not None
                                  and bool(result.pairs)))
    await effect(call, "bye")
    return result


# ---- the tile ------------------------------------------------------------------------------


class ThisOrThatDirector(Director):
    """What the tile shows at each moment (see `facetime.scenes.Director`).

    moment                          the tile shows
    ------------------------------  ------------------------------------------------
    joining by text                 a phone; a dot per player joined
    a prompt is up                  the two options, numbered; a dot per answer in
    someone asked out loud          the same board, with that player's name
    how it split                    a tick, or a surprised face for someone alone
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
        player, kind, _ = self._waiting or (None, "", "")
        if player and player not in game.players:
            player = None
        if game.phase is Phase.LOBBY:
            if self._checking_in:
                joined = len(game.players)
                return Scene(icon="phone", dots=(joined, max(MIN_PLAYERS, joined)))
            return Scene(face="listening") if self._waiting else Scene()
        if game.phase is Phase.ANSWERS:
            if saying == script.back_mid_round():
                return Scene(face="nervous")
            return Scene(clues=board(game), title=player or "",
                         dots=(len(game.answers), len(game.players)),
                         face="listening" if player else "smug")
        if game.phase is Phase.ANSWERED:
            done = game.history[-1]
            if not done["answers"]:
                return Scene(face="unimpressed")
            split = sides(done)
            if script.defends(split):
                return Scene(face="surprised", shake=True)
            return Scene(icon="tick", face="happy")
        result = game.result
        if game.phase is Phase.RESULT and result is not None:
            if self._waiting and kind == "again":
                return Scene(icon="again", face="happy")
            if not result.pairs:
                return Scene(face="sad")
            if self._effect == "drumroll":
                return Scene(icon="waiting", hold=True, face="suspicious", shake=True)
            if self._effect == "reveal" or saying == script.result_answer(result):
                return Scene(icon="exclamation", face="surprised")
            if saying == script.result_start(result):
                return Scene(face="suspicious", shake=True)
            return Scene(face="happy", hop=True) if result.best else Scene(face="laughing")
        if game.phase is Phase.ENDED:
            return Scene(face="happy" if result is not None else "sad")
        return Scene()
