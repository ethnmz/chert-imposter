"""The FaceTime game host (CHE-20): when to say which line, and what to record.

What the host says comes from `game.script` (CHE-11). The only extra lines are
the ones a single mixed audio feed forces: per-player decision and vote turns
when players can't text, and collecting names by voice when there is no players.json (rehearsals).

Every change to the game goes through `act(fn)`, which applies `fn(game)`.
Pass `GameSession.run` so the host and iMessage (`imessage.play.handle_text`)
share one serialized, saved owner. Each change re-checks its phase inside
`act`, so a text that lands mid-prompt can't make the host write to a stale
phase. Reading `game.phase` and friends directly is fine.

Claude is used through two injected async functions, both with plain-code
fallbacks in `game.script`: `questions(game)` and `story(result)`.
"""
import asyncio
import logging
import time
from typing import TYPE_CHECKING, Protocol

from facetime.answers import (calls_vote, confirmed, decision, play_again, player_count,
                              roster_name, spoken_name)
from game import script

if TYPE_CHECKING:
    from game import Game

log = logging.getLogger(__name__)

ONE_AT_A_TIME = "I hear everyone through one line, so please talk one at a time."
TEXT_WAIT = 14  # seconds to wait for a texted answer after offering it (inside ask's 15 s)
WORD_PAUSE = 5  # seconds to read the word text before the clues start (CHE-29)
VOTE_SECONDS = 30  # how long players have to text their vote (CHE-29)
DECISION_SECONDS = 15  # how long players have to text ROUND or VOTE after a round
DECISION_REMINDER = 6  # one spoken reminder if a ROUND or VOTE is still missing by then
VOTE_REMINDER = 15  # one spoken reminder if a vote is still missing by then
TIE_WARNING = 10  # seconds left when the host asks again for the group's pick after a tie
CHECKIN_SECONDS = 45  # how long players have to text their name at the start of a call
CHECKIN_REMINDER = 20  # one spoken reminder if there are too few players by then
CHECKIN_MIN = 20  # the shortest check-in: a new player needs time to type a number
CHECKIN_QUIET = 10  # start once nobody new has joined for this long
CALL_MARGIN = 30  # seconds kept spare when deciding if another game fits in the call
MAX_REDEALS = 2  # deals in a row that a failed word text may end before the host gives up
CANNOT_TEXT = ("I can't text enough of you to play right now. Check that everyone has "
               "texted me, then call me back.")
CANNOT_TEXT_MENU = "I can't text enough of you to play that right now. Back to the menu!"


class Call(Protocol):
    async def say(self, text: str) -> None:
        """Return after playout."""
        ...

    async def receive(self, player: str | None, kind: str, source: str) -> str | None:
        """Return only a verified player's answer, or None on ambiguous audio."""
        ...


def direct(game):
    """Default `act` for a game with no other writer (tests, rehearsals)."""
    async def act(fn):
        return fn(game)
    return act


def plain_questions(game):
    """`questions` with no Claude: the script's plain-code questions."""
    async def questions(g):
        return script.interrogation_questions(g, None)
    return questions


async def plain_story(result):
    return script.reveal_story(result, None)


def texted(game, wait=TEXT_WAIT, poll=0.5):
    """VoiceCall text listener. `imessage.play.handle_text` applies texted clues
    straight to the game, so the host only waits for the turn to be
    settled, then moves on. Its phase-checked writes then do nothing."""
    from game import Phase

    def settled(turn):
        if turn.kind == "clue":
            return game.phase != Phase.CLUES or game.current_speaker != turn.player
        return True

    async def listen(turn, call):
        for _ in range(int(wait / poll)):
            if settled(turn):
                break
            await asyncio.sleep(poll)
        return False
    return listen


async def ask(call, player, kind, prompt, fallback=None):
    """Say `prompt`, wait for a voice answer, then optionally offer text.

    `fallback` is the line that offers text (True: the script's clue hint).
    Returns (answer, source), or (None, None) when nothing usable came back.
    """
    if fallback is True:
        fallback = script.text_fallback_hint(player)
    await call.say(prompt)
    for source in (("voice", "text") if fallback else ("voice",)):
        if source == "text":
            await call.say(fallback)
        try:
            answer = await asyncio.wait_for(call.receive(player, kind, source), 15)
        except TimeoutError:
            continue
        if answer and answer.strip():
            return answer.strip(), source
    return None, None


async def ask_count(call, low, high, tries=3):
    """With no roster, the host can't count people on one mixed feed, so it asks."""
    for _ in range(tries):
        heard, _ = await ask(call, None, "count", f"How many people are playing? {low} to {high}.")
        count = player_count(heard)
        if count is not None and low <= count <= high:
            return count
        await call.say(f"Sorry, I need a number from {low} to {high}.")
    return None


async def effect(call, name):
    """Play a sound effect (`facetime.sounds`) if this call can. Rehearsals can't."""
    play_effect = getattr(call, "effect", None)
    if play_effect is not None:
        await play_effect(name)


def spoken_list(names):
    return script._join(list(names))


async def check_in(game: "Game", call: Call, sleep=asyncio.sleep, poll=0.5, *,
                   low=None, high=None, greeting=None, note=ONE_AT_A_TIME, menu=False):
    """Players join by text (`imessage.play.check_in` adds them).

    The host can't know how many are coming: a saved player may be absent and a
    new one may still be typing. So it starts once enough have joined and nobody
    new has for CHECKIN_QUIET seconds, and never waits past CHECKIN_SECONDS.
    True once at least `low` have joined (default: MIN_PLAYERS), up to `high`.
    `greeting` is another game's first line, and `note` what follows the names, if anything.
    `menu`: with too few, the call goes on at the menu (CHE-77).
    """
    from game import MAX_PLAYERS, MIN_PLAYERS

    low, high = low or MIN_PLAYERS, high or MAX_PLAYERS
    waited, reminded, greeted = 0.0, False, len(game.players)  # from an earlier game
    await call.say(greeting or script.text_your_name())
    joined, last_join = 0, 0.0

    async def greet():
        nonlocal greeted
        while greeted < len(game.players):  # one pop per player, also the last one in
            greeted += 1
            await effect(call, "join")

    while waited < CHECKIN_SECONDS and len(game.players) < high:
        if len(game.players) != joined:
            joined, last_join = len(game.players), waited
            await greet()
        if joined >= low:
            if waited >= CHECKIN_MIN and waited - last_join >= CHECKIN_QUIET:
                break
        elif not reminded and waited >= CHECKIN_REMINDER:
            reminded = True
            await call.say(script.still_waiting(list(game.players)))
        await sleep(poll)
        waited += poll
    await greet()  # anyone who joined in the last moment
    if len(game.players) < low:
        await call.say(script.too_few_checked_in(len(game.players), low, menu))
        return False
    await call.say(f"{script.checked_in(list(game.players))} {note}".strip())
    return True


async def names_by_voice(game: "Game", call: Call, act, low: int, high: int,
                         count: int | None = None) -> bool:
    """Ask how many are playing, then for each name (rehearsals: no players.json)."""
    from game import GameError

    if count is None:
        count = await ask_count(call, low, high)
        if count is None:
            return False
    for _ in range(count * 2):
        heard, _ = await ask(call, None, "name",
                             "Next player, say: my name is, and then your name.")
        name = spoken_name(heard)
        if not name or len(name) > 32:
            await call.say("Sorry, I didn't catch that.")
            continue
        yes, _ = await ask(call, name, "confirmation", f"I heard {name}. Is that right?")
        if not confirmed(yes):
            await call.say("No problem, let's try that again.")
            continue
        try:
            await act(lambda g: g.add_player(name))
        except GameError:
            await call.say(script.name_taken(name))
            continue
        if len(game.players) == count:
            break
    else:
        return False
    await call.say(f"Great, that's everyone: {spoken_list(game.players)}.")
    return True


async def read_back(call: Call, line: str) -> bool:
    """Players are already in (a resumed game): read them out and ask if that's everyone."""
    yes, _ = await ask(call, None, "again", line)
    if confirmed(yes):
        await call.say(ONE_AT_A_TIME)
        return True
    await call.say("Okay. Ask whoever runs the game to fix the player list, then call me back.")
    return False


def all_known(players, veterans) -> bool:
    """Everyone here has played on an earlier call, so they can skip the rules (CHE-35)."""
    known = {script.name_key(name) for name in veterans}
    return all(script.name_key(name) in known for name in players)


async def welcome(game: "Game", call: Call, count: int | None = None, act=None, *,
                  checkin: bool = False, sleep=asyncio.sleep, veterans=(), menu=False):
    """Greet and settle the roster, then explain the rules.

    `veterans`: names known from earlier calls. If that's everyone, this is a
    rematch in a new call, and the rules are skipped (CHE-35).

    `checkin`: the host asks everyone to text in and waits for them. With players
    already joined (a resumed game), it reads them out and asks the group to
    confirm. With neither, it collects names by voice (rehearsals).
    `menu`: players already joined come from another game on this call (CHE-77), so
    they stay in, and others can still text in.
    """
    from game import MAX_PLAYERS, MIN_PLAYERS

    act = act or direct(game)
    if checkin and (menu or not game.players):
        if not await check_in(game, call, sleep, menu=menu, greeting=script.still_here(
                game.players) if game.players else None):
            return False
    elif game.players:
        if not await read_back(call, script.welcome(game.players)):
            return False
    else:
        if count is not None and not MIN_PLAYERS <= count <= MAX_PLAYERS:
            raise ValueError("Unsupported group size")
        await call.say("Hey everyone! I'm your Impostor host. " + ONE_AT_A_TIME)
        if not await names_by_voice(game, call, act, MIN_PLAYERS, MAX_PLAYERS, count):
            return False
    if all_known(game.players, veterans):
        await call.say(script.rules_known())
    else:
        await call.say(script.rules(game.format))
    return True


async def vote_called(game: "Game", call: Call, seconds: float, sleep=asyncio.sleep,
                      poll=0.5) -> bool:
    """Wait up to `seconds` of discussion. True as soon as the vote is called:
    someone on the call says "let's vote" (any voice counts, so no turn is
    directed at a player), or a texted VOTE has already ended the discussion
    (`imessage.play.handle_text`)."""
    from game import Phase

    async def hear():
        try:
            while True:
                if calls_vote(await call.receive(None, "discussion", "voice")):
                    return True
                await asyncio.sleep(0)  # chatter: keep listening
        except Exception:  # a broken listener must not cut the talk short
            log.exception("Stopped listening for a spoken vote call; the cap still applies")
            await asyncio.Event().wait()

    async def texted():
        while game.phase == Phase.DISCUSSION:
            await asyncio.sleep(poll)
        return True

    timer = asyncio.ensure_future(sleep(seconds))
    tasks = [asyncio.ensure_future(hear()), asyncio.ensure_future(texted())]
    try:
        await asyncio.wait([timer, *tasks], return_when=asyncio.FIRST_COMPLETED)
        return any(t.done() for t in tasks) or game.phase != Phase.DISCUSSION
    finally:
        for task in (timer, *tasks):
            task.cancel()
        await asyncio.gather(timer, *tasks, return_exceptions=True)


async def discuss(game: "Game", call: Call, act, sleep=asyncio.sleep, text_votes=False):
    """Open discussion until a player calls the vote, capped at the format's
    discussion_seconds so the reveal still fits in the call (CHE-26)."""
    from game import Phase

    seconds = game.format.discussion_seconds
    warn = min(10, seconds)
    await call.say(script.discussion_start(seconds))
    await effect(call, "go")
    called = await vote_called(game, call, seconds - warn, sleep)
    if not called:
        await call.say(script.discussion_warning(warn))
        called = await vote_called(game, call, warn, sleep)
    await act(lambda g: g.end_discussion() if g.phase == Phase.DISCUSSION else None)
    await call.say(script.discussion_end(called, by_text=text_votes))


async def collect_text_votes(game: "Game", call: Call, sleep=asyncio.sleep, poll=0.5,
                             ballot=None):
    """Everyone texts their vote at once (`imessage.play.handle_text` records it).

    `ballot()` (optional) texts everyone the card with the names (CHE-76). It goes out
    while the host asks, and never holds up or breaks the vote.

    Returns when the last vote is in or after VOTE_SECONDS, with one spoken
    reminder. The caller closes the voting: missing votes are abstentions.
    """
    from game import Phase

    sending = asyncio.ensure_future(ballot()) if ballot is not None else None
    try:
        await call.say(script.vote_by_text())
        waited, reminded, heard = 0.0, False, len(game.votes)
        while game.phase == Phase.VOTING and waited < VOTE_SECONDS:
            if len(game.votes) > heard:  # one pop per vote; the last one gets "votes_done"
                heard += 1
                await effect(call, "clue_in")
            if not reminded and waited >= VOTE_REMINDER:
                reminded = True
                missing = [p for p in game.players if p not in game.votes]
                await call.say(script.waiting_for_votes(missing))
            await sleep(poll)
            waited += poll
    finally:
        if sending is not None:
            sending.cancel()  # a card that is still on its way is no use now
            for problem in await asyncio.gather(sending, return_exceptions=True):
                if isinstance(problem, Exception):
                    log.warning("The vote cards failed: %s", type(problem).__name__)


async def break_tie(game: "Game", call: Call, sleep=asyncio.sleep, poll=0.5):
    """The vote tied (CHE-40): the group argues it out, and everyone texts the name
    they agreed on (`imessage.play.handle_text` records it).

    Returns once more than half have texted the same name or after TIEBREAK_SECONDS,
    with a pop per player and one warning. The caller closes the tiebreak.
    """
    from game import TIEBREAK_SECONDS, Phase

    await call.say(script.tie_start(list(game.tied)))
    await effect(call, "go")
    waited, warned, heard = 0.0, False, len(game.picks)
    while game.phase == Phase.TIEBREAK and waited < TIEBREAK_SECONDS:
        if len(game.picks) > heard:
            heard += 1
            await effect(call, "clue_in")
        if not warned and waited >= TIEBREAK_SECONDS - TIE_WARNING:
            warned = True
            if game.phase == Phase.TIEBREAK:  # not settled during the pop
                await call.say(script.tie_warning(TIE_WARNING))
        await sleep(poll)
        waited += poll


async def collect_text_decisions(game: "Game", call: Call, sleep=asyncio.sleep, poll=0.5):
    """Everyone texts ROUND or VOTE at once (`imessage.play.handle_text` records it),
    so nobody hears the others' answers first and the host doesn't go round the call.

    Returns when the last answer is in (the game then decides by itself) or after
    DECISION_SECONDS, with a pop per answer and one spoken reminder, so the wait is
    never silent (the Dec 29 call had 15 s of nothing here). It never stops early on a clear majority: a late VOTE would then
    end the discussion, and a late ROUND could be taken as a clue (CHE-41).
    The caller closes the decision: missing answers don't count.
    """
    from game import Phase

    await call.say(script.decision_by_text())
    waited, reminded, heard = 0.0, False, len(game.decisions)
    while game.phase == Phase.DECISION and waited < DECISION_SECONDS:
        if len(game.decisions) > heard:
            heard += 1
            await effect(call, "clue_in")
        if not reminded and waited >= DECISION_REMINDER:
            reminded = True
            missing = [p for p in game.players if p not in game.decisions]
            if game.phase == Phase.DECISION and missing:  # not settled during the pop
                await call.say(script.waiting_for_decisions(missing))
        await sleep(poll)
        waited += poll


async def play(game: "Game", call: Call, questions=None, sleep=asyncio.sleep, *, room=None,
               act=None, story=None, recap=None, ballot=None, text_votes=False):
    """Run one game from the clue rounds through the reveal. Returns the Result.

    `text_votes`: players text their votes (CHE-29) and their "round or guess?"
    answers. Without it (rehearsals, no texting) the host asks each player out loud.

    `ballot()` (optional) texts the vote cards (see `collect_text_votes`).
    `recap()` (optional) is sent right after the spoken reveal, while the host
    reads the scores and before the 10 s winner card, so a call cut off by
    Chert's 5-minute limit still gets it.
    """
    from game import Choice, GameError, Outcome, Phase

    act = act or direct(game)
    questions = questions or plain_questions(game)
    story = story or plain_story

    def when(*phases, player=None):
        """Wrap a change so it applies only if the game is still where we left it."""
        def wrap(fn):
            def guarded(g):
                if g.phase in phases and (player is None or player in g.players):
                    return fn(g)
            return guarded
        return wrap

    # A saved game can resume in any of these (CHE-33): pick up where it was.
    while game.phase in (Phase.CLUES, Phase.INTERROGATION, Phase.DECISION):
        if game.phase == Phase.CLUES:
            if game.turn == 0:  # resumed mid-round: skip the intro, ask whoever is next
                await effect(call, "round")
                await call.say(script.round_start(game.round, list(game.order)))
            while game.phase == Phase.CLUES:
                player, number = game.current_speaker, game.round
                clue, source = await ask(call, player, "clue", script.your_turn(player), True)

                def take(g, player=player, clue=clue, source=source):
                    if g.phase != Phase.CLUES or g.current_speaker != player:
                        return False
                    if clue:
                        g.record_clue(player, clue, source=source)
                        return False
                    g.skip_clue(player)
                    return True
                if await act(take):
                    await call.say(script.clue_skipped(player))
                elif any(c["player"] == player and c["round"] == number and c["text"]
                         for c in game.clues):  # said or texted
                    await effect(call, "clue_in")
        if game.phase == Phase.INTERROGATION:
            # Claude writes the questions while the host reacts, so nobody waits in
            # silence (CHE-41).
            drafting = asyncio.ensure_future(questions(game))
            try:
                await call.say(script.clues_heard(game.round, script.variety(game.pair)))
                asked = await drafting
            finally:
                drafting.cancel()
            before = {i["player"] for i in game.interrogations if i["round"] == game.round}
            answered = False
            for item in asked:
                target, question = item["player"], item["question"]
                if game.phase != Phase.INTERROGATION:
                    break
                if target not in game.players or target in before:
                    continue  # dropped while waiting, or answered before a restart
                await effect(call, "question")
                answer, _ = await ask(call, target, "explanation", question)
                answered = bool(answer)
                if answer:
                    await act(when(Phase.INTERROGATION, player=target)(
                        lambda g, p=target, q=question, a=answer: g.record_interrogation(p, q, a)))
            if answered and game.phase == Phase.INTERROGATION:
                await call.say(script.comeback(game.round, script.variety(game.pair)))
            await act(when(Phase.INTERROGATION)(lambda g: g.end_interrogation()))
            if game.phase == Phase.DISCUSSION:  # round cap: nobody is asked "round or guess?"
                await call.say(script.last_round_done(game.format.max_rounds))
        if game.phase == Phase.DECISION:
            await effect(call, "decide")
            if text_votes:
                await collect_text_decisions(game, call, sleep)
            else:
                await call.say(script.decision_prompt())
            choice = {"continue": Choice.CONTINUE, "vote": Choice.VOTE}
            for player in [p for p in game.players if not text_votes]:
                if game.phase != Phase.DECISION:
                    break
                if player in game.decisions:
                    continue  # already answered by text
                answer, _ = await ask(call, player, "decision", f"{player}, round or guess?")
                key = decision(answer)
                if key in choice:
                    await act(when(Phase.DECISION, player=player)(
                        lambda g, p=player, c=choice[key]: g.record_decision(p, c)))
            await act(when(Phase.DECISION)(lambda g: g.close_decision()))
            await call.say(script.decision_result(game.phase == Phase.CLUES))

    if game.phase == Phase.DISCUSSION:
        await discuss(game, call, act, sleep, text_votes)

    telling = None
    if game.phase == Phase.VOTING:
        # Claude needs 6 to 8 s for the story and it doesn't use the votes, so it is
        # written while players vote (CHE-41).
        telling = asyncio.ensure_future(story(story_so_far(game)))
        if text_votes:
            await collect_text_votes(game, call, sleep, ballot=ballot)
        for player in [p for p in game.order if p in game.players and not text_votes]:
            if game.phase != Phase.VOTING or player in game.votes:
                continue
            prompt = script.ask_vote(player)
            for _ in range(2):
                vote, _ = await ask(call, player, "vote", prompt)
                if not vote or game.phase != Phase.VOTING or player not in game.players:
                    break
                others = [p for p in game.players if p != player]
                target = roster_name(vote, others)
                if target is None:
                    self_vote = roster_name(vote, [player]) == player
                    prompt = (script.no_self_vote(player) if self_vote
                              else script.vote_unclear(player, others))
                    continue
                try:
                    await act(when(Phase.VOTING, player=player)(
                        lambda g, p=player, t=target: g.record_vote(p, t)))
                    break
                except GameError:
                    prompt = script.vote_unclear(player, others)
        await act(when(Phase.VOTING)(lambda g: g.close_voting()))
        if game.phase in (Phase.TIEBREAK, Phase.REVEAL):
            await effect(call, "votes_done")
            await call.say(script.votes_in())

    if game.phase == Phase.TIEBREAK:
        if text_votes:  # picks are texted, so in a rehearsal the tie stands
            await break_tie(game, call, sleep)
        await act(when(Phase.TIEBREAK)(lambda g: g.close_tiebreak()))
        if text_votes and game.result.outcome in (Outcome.CREW_WINS, Outcome.IMPOSTOR_WINS):
            await call.say(script.tie_end(game.result.accused))

    if game.phase != Phase.REVEAL:
        raise ValueError("Expected confirmed words or a resumed game")
    result = game.result
    if result.outcome in (Outcome.IMPOSTOR_LEFT, Outcome.NOT_ENOUGH_PLAYERS):
        told = ""  # a game that stopped gets no story, even one written during the vote
        if telling is not None:
            telling.cancel()
    else:
        told = await (telling if telling is not None else story(result))
    if told:
        await call.say(told)
    if who := script.votes_reveal(result):
        await call.say(who)
    parts = script.reveal_parts(result)
    if parts is None:  # someone left and the game stopped: no show
        await call.say(script.reveal_facts(result))
    else:
        start, name, rest = parts
        await call.say(start)
        await effect(call, "drumroll")
        await call.say(name)
        await effect(call, "reveal")
        await call.say(rest)
    # The recap names the Impostor, so it goes out only after the spoken reveal,
    # but it is sent while the host reads the scores rather than after.
    sending = asyncio.ensure_future(recap()) if recap is not None else None
    try:
        if parts is not None:
            await effect(call, "crew_wins" if result.outcome is Outcome.CREW_WINS else "imp_wins")
            await effect(call, "scores")
        await call.say(script.scoreboard(result.scores))
    finally:
        if sending is not None:
            await sending
    # Only now: a host that restarts before this repeats the reveal (CHE-45).
    await act(lambda g: g.mark_revealed() if g.phase == Phase.REVEAL else None)
    if room is not None:
        await show_card(room, result)
    return result


def story_so_far(game):
    """The result this game would have if voting closed now, from a copy, for the story."""
    from game import Game, Phase

    copy = Game.from_dict(game.to_dict())
    copy.close_voting()
    if copy.phase == Phase.TIEBREAK:
        copy.close_tiebreak()
    return copy.result


async def show_card(room, result):
    from facetime.camera import show_winner

    await show_winner(room, result)


async def host_session(game: "Game", call: Call, *, pick_pair, deliver_words, questions=None,
                       story=None, recap=None, ballot=None, act=None, room=None, sleep=asyncio.sleep,
                       max_games=10, checkin=False, text_votes=False, call_limit=None,
                       clock=time.monotonic, veterans=(), menu=False):
    """A whole call: settle the roster, then games until players stop.

    `pick_pair()` returns a WordPair (`game.words.choose_pair`).
    `deliver_words(game, call, act)` texts each word and starts the clues after a
    short pause (`imessage.play.deal_words`).
    `recap()` sends each player the recap (`imessage.play.send_recap`), or None.
    `ballot()` texts everyone the vote card (`imessage.play.send_ballots`), or None.
    `checkin`: players join by text (see `check_in`).
    `text_votes`: votes are texted instead of spoken (see `play`).
    `veterans`: players known from earlier calls, who don't need the rules (see `welcome`).
    `call_limit`: seconds until Chert ends the call, counted from now (CHE-32).
    "Play again?" is asked only if another game still fits; otherwise the host
    says goodbye and asks the group to call back. None: no limit.
    `menu`: the call goes on at the menu afterwards (CHE-77), so no goodbyes.
    A game saved mid-play resumes at its phase, restarting that phase's timer.
    Returns the last Result, or None if the group never got going.
    """
    from game import MIN_PLAYERS, GameError, Phase

    act = act or direct(game)
    started = clock()

    def another_fits():
        if call_limit is None:
            return True
        left = call_limit - (clock() - started)
        return left >= game.format.worst_case_seconds(len(game.players)) + CALL_MARGIN

    if game.phase == Phase.ENDED:
        return game.result
    # A reveal the host didn't finish before a restart is repeated, with the
    # saved votes (CHE-45). Any other saved reveal is over: deal the next game.
    replay = game.reveal_pending
    start = game.phase == Phase.LOBBY or (game.phase == Phase.REVEAL and not replay)
    if replay:
        await call.say(script.back_for_reveal())
    if game.phase == Phase.LOBBY and not await welcome(game, call, act=act,
                                                         checkin=checkin, sleep=sleep,
                                                         veterans=veterans, menu=menu):
        await act(lambda g: g.end_session())
        return None
    if game.phase == Phase.WORDS:  # resumed during the pause to read the words
        await act(lambda g: g.close_confirmations() if g.phase == Phase.WORDS else None)

    result = last_played = game.result
    redeals = 0
    for _ in range(max_games):
        if start:
            pair = await pick_pair()
            try:
                await act(lambda g: g.start_game(pair))
            except GameError:
                await call.say(script.too_few_checked_in(len(game.players), MIN_PLAYERS, menu=True)
                               if menu else "We need at least three players to play. Find "
                               "another friend and call me back!")
                break
            await deliver_words(game, call, act)
            if game.phase == Phase.REVEAL:
                # A word text failed and that ended the game before a clue was
                # given. Never reveal it: nobody played, and the result would
                # name the player who couldn't be texted. Deal again instead.
                redeals += 1
                if redeals > MAX_REDEALS:
                    await call.say(CANNOT_TEXT_MENU if menu else CANNOT_TEXT)
                    result = last_played
                    break
                await call.say(script.redeal())
                continue
            redeals = 0
            if game.game_number > 1:
                await call.say(script.next_game(game.game_number))
        start = True
        result = last_played = await play(game, call, questions, sleep, act=act,
                                          story=story, recap=recap, ballot=ballot,
                                          text_votes=text_votes)
        # CHE-26: the winner card stays up while the host talks (goodbye or
        # "play again?") instead of holding everything for its 10 s.
        card = asyncio.ensure_future(show_card(room, result)) if room is not None else None
        try:
            if not game.format.play_again or not another_fits():  # it would be cut off
                await act(lambda g: g.end_session() if g.phase != Phase.ENDED else None)
                await call.say(script.back_to_menu(recap is not None) if menu
                               else script.call_back(recap is not None))
                if not menu:
                    await effect(call, "bye")
                return result
            again, _ = await ask(call, None, "again", script.play_again_prompt())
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
    await act(lambda g: g.end_session() if g.phase != Phase.ENDED else None)
    if menu:
        if last_played is not None:  # otherwise it has just said why there's no game
            await call.say(script.back_to_menu(recap is not None))
        return result
    await call.say(script.goodbye() if recap is not None
                   else "That's a wrap! Thanks for playing, I'm heading out.")
    await effect(call, "bye")
    return result
