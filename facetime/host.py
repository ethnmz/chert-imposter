"""Transport-independent host for the CHE-17 Game interface (PR #4)."""
import asyncio
from typing import Protocol, TYPE_CHECKING

from facetime.answers import confirmed, decision, roster_name, spoken_name

if TYPE_CHECKING:
    from game import Game


class Call(Protocol):
    async def say(self, text: str) -> None:
        """Return after playout."""
        ...

    async def receive(self, player: str | None, kind: str, source: str) -> str | None:
        """Return only a verified player's answer, or None on ambiguous audio."""
        ...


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


async def welcome(game: "Game", call: Call, count: int):
    from game import MIN_PLAYERS, MAX_PLAYERS, GameError

    if not MIN_PLAYERS <= count <= MAX_PLAYERS:
        raise ValueError("Unsupported group size")
    await call.say("Hi, I'm your Impostor host! I hear everyone on one line, "
                   "so please talk one at a time. Let's get your names.")
    for _ in range(count * 2):
        heard, _ = await ask(call, None, "name", "Next player, say your first name.")
        name = spoken_name(heard)
        if not name or len(name) > 32:
            continue
        yes, _ = await ask(call, name, "confirmation", f"I heard {name}. Is that right?")
        if not confirmed(yes):
            await call.say("No problem, let's try that again.")
            continue
        try:
            game.add_player(name)
        except GameError:
            await call.say("Try a different short name.")
            continue
        if len(game.players) == count:
            await call.say("Check your private word. One person has a different word. "
                           "Give a clue without saying your word, then decide who to vote for.")
            return True
    return False


def result_title(result):
    return {
        "crew_wins": "Crew wins!",
        "impostor_wins": "Impostor wins!",
        "impostor_left": "Impostor left",
        "not_enough_players": "Too few players",
    }[result.outcome]


def reveal(result):
    story = [f'{c["player"]} said “{c["text"]}”' for c in result.clues if c["text"]]
    if result.interrogations:
        last = result.interrogations[-1]
        story.append(f'{last["player"]} explained, “{last["answer"]}”')
    lead = " Then ".join(story[-3:])
    tie = "The vote tied. " if len(result.accused) > 1 else ""
    scores = ", ".join(f"{p} {s}" for p, s in result.scores.items())
    return (f"{lead + '. ' if lead else ''}{tie}{result.impostor} was the Impostor "
            f"with {result.odd_word}. Everyone else had {result.common_word}. "
            f"{result_title(result)} Scores, {scores}.")


async def play(game: "Game", call: Call, choose_question, sleep=asyncio.sleep, *, room=None):
    """Run after word delivery/confirmation. One writer owns Game, including text replies."""
    from game import Choice, DISCUSSION_SECONDS, GameError, Phase

    while game.phase == Phase.CLUES:
        await call.say(f"Round {game.round}. In order, " + ", ".join(game.order))
        while game.phase == Phase.CLUES:
            player = game.current_speaker
            clue, source = await ask(call, player, "clue", f"{player}, your clue?", True)
            if game.phase != Phase.CLUES or player != game.current_speaker:
                continue
            if clue:
                game.record_clue(player, clue, source=source)
            else:
                game.skip_clue(player)
        if game.phase != Phase.INTERROGATION:
            break
        clues = [(c["player"], c["text"]) for c in game.clues
                 if c["round"] == game.round and c["text"] and c["player"] in game.players]
        if clues:
            player, question = await choose_question(clues)
            if game.phase == Phase.INTERROGATION and player in game.players:
                answer, _ = await ask(call, player, "explanation", question)
                if answer and game.phase == Phase.INTERROGATION and player in game.players:
                    game.record_interrogation(player, question, answer)
        if game.phase != Phase.INTERROGATION:
            break
        game.end_interrogation()
        for player in list(game.players):
            if game.phase != Phase.DECISION:
                break
            answer, _ = await ask(call, player, "decision",
                                  f"{player}, another round or guess the Impostor?")
            choice = {"continue": Choice.CONTINUE, "vote": Choice.VOTE}
            key = decision(answer)
            if game.phase == Phase.DECISION and player in game.players and key in choice:
                game.record_decision(player, choice[key])
        if game.phase == Phase.DECISION:
            game.close_decision()

    if game.phase == Phase.DISCUSSION:
        await call.say(f"You have {DISCUSSION_SECONDS} seconds to discuss. Go!")
        await sleep(DISCUSSION_SECONDS)
        if game.phase == Phase.DISCUSSION:
            game.end_discussion()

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
                    game.record_vote(player, target)
                    break
                except GameError:
                    await call.say("Please choose another player on the roster.")
        if game.phase == Phase.VOTING:
            game.close_voting()
    if game.phase != Phase.REVEAL:
        raise ValueError("Expected confirmed words or a resumed game")
    await call.say(reveal(game.result))
    if room is not None:
        from facetime.camera import show_winner

        await show_winner(room, game.result)
    return game.result
