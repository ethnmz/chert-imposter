"""The Kiss, Marry, Kill host on the call (CHE-59, CHE-61): when to say which line, what to
record, and what the tile shows.

What the host says comes from `game.kmk.script`. Everything about being on a call
(asking, listening, joining by text) is shared with Impostor: `facetime.host` and
`facetime.scenes`. As there, every change to the game goes through `act(fn)`, and
checks the phase again inside it, because texts change the same game.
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
from game.kmk import ACTIONS, KIND, MAX_PLAYERS, MIN_PLAYERS, ROUNDS, KissMarryKill, Phase, script
from game.kmk.picks import read_picks

log = logging.getLogger(__name__)

# The group talks for as long as it likes. These only keep one person who has wandered off
# from holding up the rest, and the last round from running into the end of the call.
LONGEST_TALK, SHORTEST_TALK = 240, 60  # seconds: see `talk_seconds`
REMINDER = 90  # the first time the host speaks up...
REMINDER_FOR_ONE = 30  # ...or this long after only one is left
LAST_CALL = 20  # the host's last word, this long before moving on
ANSWER_SECONDS = 15  # in a rehearsal: how long someone has to say theirs out loud

ROUND_SECONDS = 30  # the host's own lines in a round
ASK_SECONDS = 26  # a rehearsal: asking one player, twice if need be
ENDING_SECONDS = 45


def rounds_that_fit(left: float | None, asked: int = 0) -> int:
    """How many rounds fit in the `left` seconds of the call, if the group has to hurry.
    `asked`: how many players are asked out loud, in a rehearsal."""
    if left is None:
        return ROUNDS
    spare = left - ENDING_SECONDS - CALL_MARGIN
    return max(0, min(ROUNDS, int(spare // (ROUND_SECONDS + max(SHORTEST_TALK,
                                                                ASK_SECONDS * asked)))))


def talk_seconds(left: float | None, rounds: int) -> float:
    """The longest this round may wait for picks, with `rounds` still to play, this one
    included. Time a quick round doesn't use goes to the next ones."""
    if left is None:
        return LONGEST_TALK
    share = (left - ENDING_SECONDS - CALL_MARGIN) / max(1, rounds) - ROUND_SECONDS
    return max(SHORTEST_TALK, min(LONGEST_TALK, share))


# ---- the start ------------------------------------------------------------------


async def welcome(game: KissMarryKill, call, act, *, checkin=False, by_text=False,
                  sleep=asyncio.sleep, veterans=(), menu=False) -> bool:
    """Greet, find out who is playing, and say the rules in one line."""
    if checkin and (menu or not game.players):
        if not await check_in(game, call, sleep, low=MIN_PLAYERS, high=MAX_PLAYERS,
                              greeting=shared.still_here(game.players) if game.players
                              else script.greeting(),
                              note="", menu=menu):  # no note: they all talk at once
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


# ---- a round ----------------------------------------------------------------------


async def talk(game: KissMarryKill, call, sleep=asyncio.sleep, seconds: float = LONGEST_TALK,
               poll=0.5) -> None:
    """The group talks, and texts its picks (`imessage.kmk.handle_text` records them).

    The host keeps quiet: a pop for each player who is in, one reminder, and a last call.
    Returns when everyone is in, or after `seconds`."""
    waited, heard, reminded, alone = 0.0, 0, False, None
    while game.phase is Phase.PICKS and waited < seconds:
        if len(game.picks) > heard:
            heard += 1
            await effect(call, "clue_in")
        missing = game.pending
        if len(missing) == 1 and alone is None:
            alone = waited
        if missing and waited >= seconds - LAST_CALL:
            await call.say(script.last_call(missing))
            seconds, reminded = min(seconds, waited + LAST_CALL), True
            while game.phase is Phase.PICKS and waited < seconds:
                await sleep(poll)
                waited += poll
            return
        if missing and not reminded and (waited >= REMINDER or alone is not None
                                         and waited >= alone + REMINDER_FOR_ONE):
            reminded = True
            await call.say(script.still_waiting(missing))
        await sleep(poll)
        waited += poll


async def ask_aloud(game: KissMarryKill, call, player: str, act) -> None:
    """A rehearsal, where nobody can text: ask one player out loud. If only part of it was
    clear, ask once more for the rest."""
    trio, picks = game.trio, {}
    prompt = script.ask_picks(player)
    for _ in range(2):
        await call.say(prompt)
        try:
            heard = await asyncio.wait_for(call.receive(player, "picks", "voice"), ANSWER_SECONDS)
        except asyncio.TimeoutError:
            return
        if not heard:
            return
        picks = read_picks(heard, trio.options, picks)
        if len(picks) == len(ACTIONS):
            await act(lambda g: g.record_picks(player, picks)
                      if g.phase is Phase.PICKS and player in g.players else None)
            await effect(call, "clue_in")
            return
        prompt = script.ask_rest(player, trio, picks)


async def play_round(game: KissMarryKill, call, act, sleep, *, options=None, by_text=False,
                     seconds: float = LONGEST_TALK) -> None:
    """Show the three, wait for everyone's picks, and move on. Leaves the game in the next
    round's PICKS, or in RESULT.

    `options()` texts them the card. It goes out while the host talks, and never holds
    up or breaks the round."""
    trio = game.trio
    await effect(call, "round")
    sending = asyncio.ensure_future(options()) if options is not None and by_text else None
    try:
        await call.say(script.round_start(game.round, len(game.deck)))
        for index in range(len(trio.options)):
            await call.say(script.reveal(trio, index))
        await call.say(script.how_to_answer(game.round, by_text))
        if by_text:
            await talk(game, call, sleep, seconds)
        else:
            for player in list(game.pending):
                if player in game.pending:  # may have left while another was asked
                    await ask_aloud(game, call, player, act)
        silent = list(game.pending)
        await act(lambda g: g.close_picks() if g.phase is Phase.PICKS else None)
    finally:
        if sending is not None:
            sending.cancel()  # a card that is still on its way is no use now
            for problem in await asyncio.gather(sending, return_exceptions=True):
                if isinstance(problem, Exception):
                    log.warning("The options could not be texted: %s", type(problem).__name__)
    if game.phase is not Phase.PICKED:
        return  # too few players left
    await effect(call, "votes_done")
    if not game.history[-1]["picks"]:
        await call.say(script.nobody_picked())
    else:
        await call.say(script.no_picks(silent) if silent else script.everyone_in())
    await act(lambda g: g.next_round() if g.phase is Phase.PICKED else None)


# ---- the ending -----------------------------------------------------------------------


async def tell(game: KissMarryKill, call, act, recap=None) -> None:
    """Who thinks alike, with a drum roll. The recap goes out once it has been said."""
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
    favorites = [(f"Most {word}: {result.favorites[action]}", 34, SOFT, 8)
                 for action, word in (("marry", "married"), ("kill", "killed"))
                 if action in result.favorites]
    return lines_image(script.caption(result).upper(),
                       [(script.subtitle(result), 42, ACCENT, 22),
                        (script.least_alike(result), 34, SOFT, 8), *favorites], foot,
                       who or mascots.pick(KIND))


async def show_card(room, result) -> None:
    """Decoration: whatever goes wrong, the host still says goodbye."""
    try:
        await show_winner(room, result, card_image, bool(result.best))
    except Exception:
        log.warning("could not show the last card", exc_info=True)


# ---- a whole call -----------------------------------------------------------------------


async def host_session(game: KissMarryKill, call, *, deal, options=None,
                       recap=None, act=None, room=None, sleep=asyncio.sleep, checkin=False,
                       by_text=False, call_limit=None, clock=time.monotonic, veterans=(),
                       max_games=10, menu=False):
    """A whole call: who is playing, then games until they stop.

    `deal(rounds)` returns three celebrities for each round (`game.kmk.celebs.Deck.deal`).
    `options()` and `recap()` text everyone the cards (`imessage.kmk`).
    `by_text`: picks are texted. Without it (rehearsals) the host asks out loud.
    `call_limit`: seconds until Chert ends the call, counted from now. A game gets only
    as many rounds as still fit, and "play again?" is asked only if two do.
    A game saved mid-play goes on where it was.
    `menu`: the call goes on at the menu afterwards (CHE-77), so no goodbyes, and players who
    are already signed up stay in.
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
                             sleep=sleep, veterans=veterans, menu=menu):
            await act(lambda g: g.end_session())
            return None
    elif game.phase in (Phase.PICKS, Phase.PICKED):
        await call.say(script.back_mid_round())
    elif game.reveal_pending:
        await call.say(script.back_for_result())

    for _ in range(max_games):
        if game.phase is Phase.LOBBY or (game.phase is Phase.RESULT and not game.reveal_pending):
            if len(game.players) + len(game.waiting) < MIN_PLAYERS:
                await call.say(shared.too_few_checked_in(len(game.players), MIN_PLAYERS, menu=True)
                               if menu else script.too_few_to_play())
                break
            deck = deal(max(1, fit()))
            await act(lambda g: g.start_game(deck))
            if game.game_number > 1:
                await call.say(script.next_game(game.game_number))
        while game.phase in (Phase.PICKS, Phase.PICKED):
            if game.phase is Phase.PICKED:  # the host restarted between two rounds
                await act(lambda g: g.next_round() if g.phase is Phase.PICKED else None)
                continue
            rounds = len(game.deck) - game.round + 1
            await play_round(game, call, act, sleep, options=options, by_text=by_text,
                             seconds=talk_seconds(left(), rounds))
        await tell(game, call, act, recap)
        result = game.result
        # The card stays up while the host talks, as in Impostor (CHE-26).
        card = (asyncio.ensure_future(show_card(room, result))
                if room is not None and result.pairs else None)
        try:
            if fit() < 2 or len(game.players) + len(game.waiting) < MIN_PLAYERS:
                await act(lambda g: g.end_session())
                texted = recap is not None and bool(result.pairs)
                await call.say(shared.back_to_menu(texted) if menu else shared.call_back(texted))
                if not menu:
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
    texted = recap is not None and result is not None and bool(result.pairs)
    if menu:
        if result is not None:  # otherwise it has just said why there's no game
            await call.say(shared.back_to_menu(texted))
        return result
    await call.say(script.goodbye(texted))
    await effect(call, "bye")
    return result


# ---- the tile ------------------------------------------------------------------------------


class KissMarryKillDirector(Director):
    """What the tile shows at each moment (see `facetime.scenes.Director`).

    moment                          the tile shows
    ------------------------------  ------------------------------------------------
    joining by text                 a phone; a dot per player joined
    each of the three, as named     their photo, as big as it goes
    while the group talks           all three photos, numbered, and how many are in
    someone asked out loud          the same photos, with that player's name
    everyone is in                  a tick
    the ending                      a drum roll, then a dance
    """

    def _says(self, text: str) -> None:
        self._saying = text
        if self._game.phase is Phase.LOBBY:
            if text == script.greeting() or text.endswith(shared.ANYONE_ELSE):
                self._checking_in = True
            elif text.startswith((shared.checked_in(list(self._game.players)),
                                  shared.too_few_joined(len(self._game.players), MIN_PLAYERS))):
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
        if game.phase is Phase.PICKS:
            if saying == script.back_mid_round():
                return Scene(face="nervous")
            three = tuple(enumerate(game.trio.options, 1))
            for index, one in enumerate(three):
                if saying == script.reveal(game.trio, index):
                    return Scene(photos=(one,), face="happy")
            if saying == script.round_start(game.round, len(game.deck)) or self._effect == "round":
                return Scene(face="suspicious", shake=True)
            title = (player or (f"{len(game.picks)} of {len(game.players)} in" if game.picks
                                else "Kiss, marry, kill?"))
            return Scene(photos=three, title=title, face="listening" if player else "smug")
        if game.phase is Phase.PICKED:
            if not game.history[-1]["picks"]:
                return Scene(face="unimpressed")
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
