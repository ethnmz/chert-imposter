"""Transport-independent host for the CHE-17 Game interface (PR #4).

Every change to the game goes through `act(fn)`, which applies `fn(game)`.
Pass `GameSession.run` (CHE-19, PR #6) so the host and iMessage replies share
one serialized, saved owner. Each change re-checks its phase inside `act`,
so a text that lands mid-prompt can't make the host write to a stale phase.
Reading `game.phase` and friends directly is fine.
"""
import asyncio
from typing import Protocol, TYPE_CHECKING

from facetime.answers import confirmed, decision, player_count, roster_name, spoken_name

if TYPE_CHECKING:
    from game import Game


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


async def ask(call, player, kind, prompt, fallback=False):
    await call.say(prompt)
    for source in (("voice", "text") if fallback else ("voice",)):
        if source == "text":
            await call.say(f"{player}, please send your {kind} by iMessage.")
        try:
            answer = await asyncio.wait_for(call.receive(player, kind, source), 15)
        except TimeoutError:
            continue
        if answer and answer.strip():
            return answer.strip(), source
    return None, None


async def ask_count(call, low, high, tries=3):
    """The host can't count people on one mixed feed, so it asks."""
    for _ in range(tries):
        heard, _ = await ask(call, None, "count", f"How many people are playing? {low} to {high}.")
        count = player_count(heard)
        if count is not None and low <= count <= high:
            return count
        await call.say(f"Sorry, I need a number from {low} to {high}.")
    return None


async def welcome(game: "Game", call: Call, count: int | None = None, act=None):
    """Greet, get the player count if not given, then confirm each name."""
    from game import MIN_PLAYERS, MAX_PLAYERS, GameError

    act = act or direct(game)
    if count is not None and not MIN_PLAYERS <= count <= MAX_PLAYERS:
        raise ValueError("Unsupported group size")
    await call.say("Hi, I'm your Impostor host! I hear everyone on one line, "
                   "so please talk one at a time.")
    if count is None:
        count = await ask_count(call, MIN_PLAYERS, MAX_PLAYERS)
        if count is None:
            return False
    for _ in range(count * 2):
        heard, _ = await ask(call, None, "name", "Next player, say: my name is, and then your name.")
        name = spoken_name(heard)
        if not name or len(name) > 32:
            continue
        yes, _ = await ask(call, name, "confirmation", f"I heard {name}. Is that right?")
        if not confirmed(yes):
            await call.say("No problem, let's try that again.")
            continue
        try:
            await act(lambda g: g.add_player(name))
        except GameError:
            await call.say("Try a different short name.")
            continue
        if len(game.players) == count:
            await call.say(f"Great, that's everyone: {spoken_list(game.players)}.")
            return True
    return False


def spoken_list(names):
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


RULES = ("One of you has a different word and doesn't know it. Give a short clue "
         "without saying your word, then we'll find the Impostor.")


def result_title(result):
    return {
        "crew_wins": "Crew wins!",
        "impostor_wins": "Impostor wins!",
        "impostor_left": "Impostor left",
        "not_enough_players": "Too few players",
    }[result.outcome]


def reveal(result):
    def quote(text):
        return "“" + text.strip().rstrip(".!?,;:") + "”"

    story = [f'{c["player"]} said {quote(c["text"])}' for c in result.clues if c["text"]]
    if result.interrogations:
        last = result.interrogations[-1]
        story.append(f'{last["player"]} explained, {quote(last["answer"])}')
    lead = " Then ".join(story[-3:])
    tie = "The vote tied. " if len(result.accused) > 1 else ""
    board = sorted(result.scores.items(), key=lambda kv: (-kv[1], kv[0]))
    scores = ", ".join(f"{p} {s}" for p, s in board)
    return (f"{lead + '. ' if lead else ''}{tie}{result.impostor} was the Impostor "
            f"with {result.odd_word}. Everyone else had {result.common_word}. "
            f"{result_title(result)} Scores, {scores}.")


async def play(game: "Game", call: Call, choose_question, sleep=asyncio.sleep, *, room=None,
               act=None):
    """Run after word delivery/confirmation. `act` is the game's one writer."""
    from game import Choice, DISCUSSION_SECONDS, GameError, Phase

    act = act or direct(game)

    def when(*phases, player=None):
        """Wrap a change so it applies only if the game is still where we left it."""
        def wrap(fn):
            def guarded(g):
                if g.phase in phases and (player is None or player in g.players):
                    return fn(g)
            return guarded
        return wrap

    while game.phase == Phase.CLUES:
        await call.say(f"Round {game.round}. In order, " + ", ".join(game.order))
        while game.phase == Phase.CLUES:
            player = game.current_speaker
            clue, source = await ask(call, player, "clue", f"{player}, your clue?", True)
            def take(g, player=player, clue=clue, source=source):
                if g.phase != Phase.CLUES or g.current_speaker != player:
                    return
                if clue:
                    g.record_clue(player, clue, source=source)
                else:
                    g.skip_clue(player)
            await act(take)
        if game.phase != Phase.INTERROGATION:
            break
        clues = [(c["player"], c["text"]) for c in game.clues
                 if c["round"] == game.round and c["text"] and c["player"] in game.players]
        if clues:
            player, question = await choose_question(clues)
            if game.phase == Phase.INTERROGATION and player in game.players:
                answer, _ = await ask(call, player, "explanation", question)
                if answer:
                    await act(when(Phase.INTERROGATION, player=player)(
                        lambda g: g.record_interrogation(player, question, answer)))
        if game.phase != Phase.INTERROGATION:
            break
        await act(when(Phase.INTERROGATION)(lambda g: g.end_interrogation()))
        for player in list(game.players):
            if game.phase != Phase.DECISION:
                break
            answer, _ = await ask(call, player, "decision",
                                  f"{player}, another round or guess the Impostor?")
            choice = {"continue": Choice.CONTINUE, "vote": Choice.VOTE}
            key = decision(answer)
            if key in choice:
                await act(when(Phase.DECISION, player=player)(
                    lambda g, p=player, c=choice[key]: g.record_decision(p, c)))
        await act(when(Phase.DECISION)(lambda g: g.close_decision()))

    if game.phase == Phase.DISCUSSION:
        await call.say(f"You have {DISCUSSION_SECONDS} seconds to discuss. Go!")
        await sleep(DISCUSSION_SECONDS)
        await act(when(Phase.DISCUSSION)(lambda g: g.end_discussion()))

    if game.phase == Phase.VOTING:
        for player in list(game.players):
            if game.phase != Phase.VOTING or player in game.votes:
                continue
            for _ in range(2):
                vote, _ = await ask(call, player, "vote",
                                    f"{player}, say one player's name for your vote.", True)
                if not vote or game.phase != Phase.VOTING or player not in game.players:
                    break
                target = roster_name(vote, [p for p in game.players if p != player])
                if target is None:
                    await call.say("Please say just one other player's name.")
                    continue
                try:
                    await act(when(Phase.VOTING, player=player)(
                        lambda g, p=player, t=target: g.record_vote(p, t)))
                    break
                except GameError:
                    await call.say("Please choose another player on the roster.")
        await act(when(Phase.VOTING)(lambda g: g.close_voting()))
    if game.phase != Phase.REVEAL:
        raise ValueError("Expected confirmed words or a resumed game")
    await call.say(reveal(game.result))
    if room is not None:
        from facetime.camera import show_winner

        await show_winner(room, game.result)
    return game.result


async def host_session(game: "Game", call: Call, *, choose_question, pick_pair, deliver_words,
                       act=None, room=None, sleep=asyncio.sleep, max_games=10):
    """A whole call: greet and confirm names, then games until players stop.

    `pick_pair()` returns a WordPair (CHE-11 owns word selection).
    `deliver_words(game, call, act)` sends each word privately and returns once
    confirmations are in or closed (CHE-18 owns the texts).
    Returns the last Result, or None if the group never got going.
    """
    act = act or direct(game)
    if not await welcome(game, call, act=act):
        await call.say("I couldn't get everyone's names, so let's try again later. Bye!")
        return None
    result = None
    for _ in range(max_games):
        pair = await pick_pair()
        await act(lambda g: g.start_game(pair))
        await deliver_words(game, call, act)
        await call.say(RULES if game.game_number == 1 else "New words are out. Same rules.")
        result = await play(game, call, choose_question, sleep, room=room, act=act)
        again, _ = await ask(call, None, "again", "Play again? Say yes or no.")
        if not confirmed(again):
            break
    await act(lambda g: g.end_session())
    await call.say("Thanks for playing! I'm leaving now, but your call keeps going.")
    return result
