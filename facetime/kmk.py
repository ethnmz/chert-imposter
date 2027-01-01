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

from facetime.answers import play_again
from facetime.camera import lines_image, show_winner
from facetime.host import (CALL_MARGIN, ONE_AT_A_TIME, all_known, ask, check_in, direct, effect,
                           names_by_voice, read_back)
from facetime.look import ACCENT, SCORE, SOFT
from facetime.scenes import Director
from facetime.visualizer import Scene
from game import script as shared
from game.kmk import ACTIONS, MAX_PLAYERS, MIN_PLAYERS, ROUNDS, KissMarryKill, Phase, script
from game.kmk.picks import read_picks

log = logging.getLogger(__name__)

PICK_SECONDS = 30  # how long players have to text their picks, from "Go!"
PICK_REMINDER = 15  # one spoken reminder if someone is still missing by then
ANSWER_SECONDS = 15  # how long someone has to say theirs out loud

# The longest a round can take, for knowing how many still fit in the call: the host's own
# lines, the full wait and two long defenses, then for each player their picks read out
# and, if they never texted, asking them out loud.
ROUND_SECONDS, ROUND_SECONDS_EACH = 105, 26
ENDING_SECONDS = 45


def rounds_that_fit(left: float | None, players: int) -> int:
    """How many rounds fit in the `left` seconds of the call, in the worst case."""
    if left is None:
        return ROUNDS
    spare = left - ENDING_SECONDS - CALL_MARGIN
    return max(0, min(ROUNDS, int(spare // (ROUND_SECONDS + ROUND_SECONDS_EACH * players))))


# ---- the start ------------------------------------------------------------------


async def welcome(game: KissMarryKill, call, act, *, checkin=False, by_text=False,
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
        await call.say(script.RULES if by_text else script.RULES_BY_VOICE)
    return True


# ---- a round ----------------------------------------------------------------------


async def text_picks(game: KissMarryKill, call, sleep=asyncio.sleep, poll=0.5) -> None:
    """Everyone texts their picks at once (`imessage.kmk.handle_text` records them).

    Returns when the last are in or after PICK_SECONDS, with a pop for each player
    and one spoken reminder."""
    waited, reminded, heard = 0.0, False, 0
    while game.phase is Phase.PICKS and waited < PICK_SECONDS:
        if len(game.picks) > heard:
            heard += 1
            await effect(call, "clue_in")
        if not reminded and waited >= PICK_REMINDER:
            reminded = True
            if missing := game.pending:  # not settled during the pop
                await call.say(script.waiting_for_picks(missing))
        await sleep(poll)
        waited += poll


async def ask_aloud(game: KissMarryKill, call, player: str, act, *, late: bool,
                    poll=0.5) -> None:
    """Ask one player for their picks out loud: everyone in a rehearsal, and on a real call
    whoever never texted. If only part of it was clear, ask once more for the rest.

    Their text still counts, and ends the wait."""
    number = game.round

    def waiting() -> bool:
        return game.phase is Phase.PICKS and game.round == number and player in game.pending

    async def answer() -> str | None:
        listening = asyncio.ensure_future(call.receive(player, "picks", "voice"))

        async def settled():
            while waiting():
                await asyncio.sleep(poll)
        texted = asyncio.ensure_future(settled())
        try:
            await asyncio.wait([listening, texted], timeout=ANSWER_SECONDS,
                               return_when=asyncio.FIRST_COMPLETED)
            return listening.result() if listening.done() else None
        finally:
            listening.cancel()
            texted.cancel()
            await asyncio.gather(listening, texted, return_exceptions=True)

    trio, picks = game.trio, {}
    prompt = script.ask_picks(player, late)
    for _ in range(2):
        if not waiting():
            return
        await call.say(prompt)
        heard = await answer()
        if not heard:
            return
        picks = read_picks(heard, trio.options, picks)
        if len(picks) == len(ACTIONS):
            await act(lambda g: g.record_picks(player, picks) if waiting() else None)
            await effect(call, "clue_in")
            return
        prompt = script.ask_rest(player, trio, picks)


async def pick(game: KissMarryKill, call, act, sleep, *, options=None, by_text=False) -> None:
    """Name the three, and get everyone's picks. Leaves the game in ROASTS, or in RESULT
    if too few players are left.

    `options()` texts them the card. It goes out while the host talks, and never holds
    up or breaks the round."""
    trio = game.trio
    await effect(call, "round")
    sending = asyncio.ensure_future(options()) if options is not None and by_text else None
    try:
        await call.say(script.round_start(game.round, len(game.deck), trio))
        await call.say(script.options(trio))
        await call.say(script.how_to_answer(game.round, by_text))
        if by_text:
            await text_picks(game, call, sleep)
        for player in list(game.pending):
            await ask_aloud(game, call, player, act, late=by_text)
        silent = list(game.pending)
        await act(lambda g: g.close_picks() if g.phase is Phase.PICKS else None)
    finally:
        if sending is not None:
            sending.cancel()  # a card that is still on its way is no use now
            for problem in await asyncio.gather(sending, return_exceptions=True):
                if isinstance(problem, Exception):
                    log.warning("The options could not be texted: %s", type(problem).__name__)
    if game.phase is Phase.ROASTS and silent and len(silent) < len(game.players):
        await call.say(script.no_picks(silent))


async def roast(game: KissMarryKill, call, act, roasts) -> None:
    """Read out everyone's picks, then make a player or two defend theirs."""
    picks = dict(game.history[-1]["picks"])
    if not picks:
        await call.say(script.nobody_picked())
        await act(lambda g: g.end_roasts() if g.phase is Phase.ROASTS else None)
        return
    # Claude writes while the host reads, so nobody waits in silence.
    drafting = asyncio.ensure_future(roasts(game))
    try:
        await effect(call, "votes_done")
        await call.say(script.picks_in())
        for names, chosen in script.groups(picks):
            await call.say(script.read_out(names, chosen))
        if line := script.verdict(picks, game.round):
            await call.say(line)
        asked = await drafting
    finally:
        drafting.cancel()
    before = {d["player"] for d in game.defenses if d["round"] == game.round}
    answered = False
    for item in asked:
        player, question = item["player"], item["question"]
        if game.phase is not Phase.ROASTS:
            break
        if player not in game.players or player in before:
            continue  # left while waiting, or answered before a restart
        await effect(call, "question")
        answer, _ = await ask(call, player, "explanation", question)
        if answer:
            answered = True
            await act(lambda g, p=player, q=question, a=answer: g.record_defense(p, q, a)
                      if g.phase is Phase.ROASTS and p in g.players else None)
    if answered and game.phase is Phase.ROASTS:
        await call.say(script.comeback(game.round, script.variety(game.deck)))
    await act(lambda g: g.end_roasts() if g.phase is Phase.ROASTS else None)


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


def card_image(result, foot=0):
    """The last card, for the host's tile. `foot`: see `facetime.camera.card_image`."""
    favorites = [(f"Most {word}: {result.favorites[action]}", 34, SOFT, 8)
                 for action, word in (("marry", "married"), ("kill", "killed"))
                 if action in result.favorites]
    top = [] if len(result.pairs) < 2 or len(result.best) != 1 else [
        (f"{result.best[0]['matches']} out of {result.best[0]['of']}", 40, SCORE, 20)]
    return lines_image(script.caption(result).upper(),
                       [(script.subtitle(result), 42, ACCENT, 22), *top, *favorites], foot)


async def show_card(room, result) -> None:
    """Decoration: whatever goes wrong, the host still says goodbye."""
    try:
        await show_winner(room, result, card_image, bool(result.best))
    except Exception:
        log.warning("could not show the last card", exc_info=True)


# ---- a whole call -----------------------------------------------------------------------


async def host_session(game: KissMarryKill, call, *, deal, roasts=None, options=None,
                       recap=None, act=None, room=None, sleep=asyncio.sleep, checkin=False,
                       by_text=False, call_limit=None, clock=time.monotonic, veterans=(),
                       max_games=10):
    """A whole call: who is playing, then games until they stop.

    `deal(rounds)` returns that many prompts (`game.kmk.packs.Deck.deal`).
    `roasts(game)` writes the questions; without it they are the ready-made ones.
    `options()` and `recap()` text everyone the cards (`imessage.kmk`).
    `by_text`: picks are texted. Without it (rehearsals) the host asks out loud.
    `call_limit`: seconds until Chert ends the call, counted from now. A game gets only
    as many rounds as still fit, and "play again?" is asked only if two do.
    A game saved mid-play goes on where it was.
    Returns the last Result, or None if nobody played.
    """
    act = act or direct(game)
    started = clock()
    if roasts is None:
        async def roasts(g):
            return script.roasts(g)

    def fit() -> int:
        left = None if call_limit is None else call_limit - (clock() - started)
        return rounds_that_fit(left, len(game.players) + len(game.waiting))

    if game.phase is Phase.ENDED:
        return game.result
    if game.phase is Phase.LOBBY:
        if not await welcome(game, call, act, checkin=checkin, by_text=by_text,
                             sleep=sleep, veterans=veterans):
            await act(lambda g: g.end_session())
            return None
    elif game.phase in (Phase.PICKS, Phase.ROASTS):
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
            if game.game_number > 1:
                await call.say(script.next_game(game.game_number))
        while game.phase in (Phase.PICKS, Phase.ROASTS):
            if game.phase is Phase.PICKS:
                await pick(game, call, act, sleep, options=options, by_text=by_text)
            if game.phase is Phase.ROASTS:
                await roast(game, call, act, roasts)
        await tell(game, call, act, recap)
        result = game.result
        # The card stays up while the host talks, as in Impostor (CHE-26).
        card = (asyncio.ensure_future(show_card(room, result))
                if room is not None and result.pairs else None)
        try:
            if fit() < 2 or len(game.players) + len(game.waiting) < MIN_PLAYERS:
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


class KissMarryKillDirector(Director):
    """What the tile shows at each moment (see `facetime.scenes.Director`).

    moment                          the tile shows
    ------------------------------  ------------------------------------------------
    joining by text                 a phone; a dot per player joined
    the options, and while picking  the three options, numbered, and how many are in
    someone asked out loud          their name on a card
    a player's picks read out       their kiss, marry and kill
    defending a pick                a smug look, then their name on a card
    after the answers               the mascot laughing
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
        if game.phase is Phase.PICKS:
            if player:
                return Scene(name=player, label="Kiss, marry, kill?", face="listening")
            if saying == script.back_mid_round():
                return Scene(face="nervous")
            return Scene(clues=tuple((str(n), o) for n, o in enumerate(game.trio.options, 1)),
                         title=(f"{len(game.picks)} of {len(game.players)} picked" if game.picks
                                else "Kiss, marry, kill?"), face="smug")
        if game.phase is Phase.ROASTS:
            if player:
                return Scene(name=player, label="Defend it", face="listening")
            picks = game.history[-1]["picks"]
            for names, chosen in script.groups(picks):
                if saying == script.read_out(names, chosen):
                    return Scene(clues=tuple((a.title(), chosen[a]) for a in ACTIONS),
                                 title=" & ".join(names), face="suspicious")
            if self._effect == "votes_done" or saying == script.picks_in():
                return Scene(icon="tick", face="happy")
            if saying == script.comeback(game.round, script.variety(game.deck)):
                return Scene(face="laughing")
            if not picks:
                return Scene(face="unimpressed")
            return Scene(face="smug" if saying or self._effect else "thinking")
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
