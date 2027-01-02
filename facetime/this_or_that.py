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
import random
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

TURN_SECONDS = 5  # to shout when it is your turn; over as soon as a pick is heard
DEFEND_SECONDS = 8  # after a split of two, or someone alone: time to argue it out
POLL = 0.1  # how often a turn looks for a texted pick

ROUND_SECONDS = 30  # a prompt's lines and the argument
PLAYER_SECONDS = 7  # and each player's turn, at its slowest
ENDING_SECONDS = 40
AGAIN_ROUNDS = ROUNDS // 2  # "play again?" only if at least this many prompts still fit


def rounds_that_fit(left: float | None, players: int = 2) -> int:
    """How many prompts fit in the `left` seconds of the call."""
    if left is None:
        return ROUNDS
    spare = left - ENDING_SECONDS - CALL_MARGIN
    return max(0, min(ROUNDS, int(spare // (ROUND_SECONDS + PLAYER_SECONDS * players))))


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
        await call.say(script.RULES)
    return True


# ---- a prompt ----------------------------------------------------------------------


async def hear(game: ThisOrThat, call, player: str, sleep=asyncio.sleep, act=None) -> bool:
    """Wait for `player`'s turn to be shouted, or texted. False if nothing came."""
    listening = asyncio.ensure_future(call.receive(None, "shouts", "voice"))
    waited = 0.0
    try:
        while not listening.done() and player in game.pending and waited < TURN_SECONDS:
            await sleep(POLL)
            waited += POLL
    finally:
        if not listening.done():
            listening.cancel()
        heard = (await asyncio.gather(listening, return_exceptions=True))[0]
    if isinstance(heard, Exception):
        raise heard
    if isinstance(heard, str):
        await record_pick(game, player, heard, act)
    return player not in game.pending


async def record_pick(game: ThisOrThat, player: str, heard: str, act=None) -> None:
    def apply(g):
        if g.phase is Phase.ANSWERS and player in g.pending:
            option = read_choice(heard, g.prompt)
            if option is not None:
                g.record_answer(player, option)

    await (act or direct(game))(apply)


async def listen_round(game: ThisOrThat, call, act, sleep=asyncio.sleep) -> list[str]:
    """Give each pick to the next player in the order, until one doesn't come. The host says
    nothing in between. Returns who got one."""
    number, got = game.round, []
    for player in game.turn_order:
        if game.phase is not Phase.ANSWERS or game.round != number:
            break
        if player in game.pending:  # not already texted, or gone
            if not await hear(game, call, player, sleep, act):
                break  # the next shout can't be told apart from this one
            got.append(player)
    return got


async def play_round(game: ThisOrThat, call, act, sleep, *, say_order=False) -> None:
    """Read the two options, listen for the picks in order, say how it split, and move on.
    Leaves the game in the next prompt's ANSWERS, or in RESULT."""
    prompt, asked = game.prompt, len(game.players)
    await effect(call, "round")
    await call.say(script.ask(prompt, game.round, len(game.deck)))
    if say_order or game.round == 1:
        await call.say(script.order_is(game.turn_order))
    got = await listen_round(game, call, act, sleep)
    # A turn nobody took: someone may have gone early, so hear the whole order once more.
    if game.phase is Phase.ANSWERS and got and game.pending:
        await act(lambda g: g.retract([p for p in got if p in g.players])
                  if g.phase is Phase.ANSWERS else None)
        first = next(p for p in game.turn_order if p in game.pending)
        await call.say(script.again(first, len(got)))
        await listen_round(game, call, act, sleep)
    await act(lambda g: g.close_answers() if g.phase is Phase.ANSWERS else None)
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


async def host_session(game: ThisOrThat, call, *, deal, recap=None, act=None,
                       room=None, sleep=asyncio.sleep, checkin=False, by_text=False,
                       call_limit=None, clock=time.monotonic, veterans=(), max_games=10, rng=None):
    """A whole call: who is playing, then games until they stop.

    `deal(rounds)` returns a game's prompts (`game.this_or_that.packs.Deck.deal`).
    `recap()` texts everyone the last card (`imessage.this_or_that`).
    `by_text`: players join by text. Without it (rehearsals) names are said out loud.
    `rng` shuffles the order players are called in.
    `call_limit`: seconds until Chert ends the call, counted from now. A game gets only as
    many prompts as still fit, and "play again?" is asked only if half a game does.
    A game saved mid-play goes on where it was.
    Returns the last Result, or None if nobody played.
    """
    act = act or direct(game)
    rng = rng or random.Random()
    started = clock()

    def left() -> float | None:
        return None if call_limit is None else call_limit - (clock() - started)

    def fit() -> int:
        return rounds_that_fit(left(), len(game.players) + len(game.waiting))

    if game.phase is Phase.ENDED:
        return game.result
    if game.phase is Phase.LOBBY:
        if not await welcome(game, call, act, checkin=checkin, by_text=by_text,
                             sleep=sleep, veterans=veterans):
            await act(lambda g: g.end_session())
            return None
    resumed = game.phase in (Phase.ANSWERS, Phase.ANSWERED)  # the order needs saying again
    if resumed:
        await call.say(script.back_mid_round())
    if game.reveal_pending:
        await call.say(script.back_for_result())

    for _ in range(max_games):
        if game.phase is Phase.LOBBY or (game.phase is Phase.RESULT and not game.reveal_pending):
            if len(game.players) + len(game.waiting) < MIN_PLAYERS:
                await call.say(script.too_few_to_play())
                break
            deck = deal(max(1, fit()))
            await act(lambda g: g.start_game(
                deck, rng.sample(g.players + g.waiting, len(g.players + g.waiting))))
            pack = deck[0].pack
            if game.game_number > 1:
                await call.say(script.next_game(game.game_number, pack))
            elif pack:
                await call.say(script.pack_intro(pack))
        while game.phase in (Phase.ANSWERS, Phase.ANSWERED):
            if game.phase is Phase.ANSWERED:  # the host restarted between two prompts
                await act(lambda g: g.next_round() if g.phase is Phase.ANSWERED else None)
                continue
            await play_round(game, call, act, sleep, say_order=resumed)
            resumed = False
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
    someone's turn                  the same board, with that player's name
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
        if kind == "shouts":  # whose turn it is, in the order
            player = next((p for p in game.turn_order if p in game.pending), None)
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
