"""What the host says in Trivia, in order (CHE-67). All of it is plain code."""

from __future__ import annotations

from game.machine import name_key
from game.script import _join
from game.trivia.machine import Question, Result

NUMBERS = ("One", "Two", "Three", "Four")

# ---- start and join ---------------------------------------------------------

RULES = ("You take turns. Get it right and you score. Miss, and the next player can steal it. "
         "Most points wins.")


def greeting() -> str:
    """When players check in by text."""
    return ("Hey everyone! I'm Professor Egg, and this is Trivia. To join, text me at this same "
            "number. If you've played before, just say hi. If you're new, text your first name "
            "and your phone number.")


def greeting_by_voice() -> str:
    return "Hey everyone! I'm Professor Egg, and this is Trivia."


def welcome_back(players: list[str]) -> str:
    return f"{greeting_by_voice()} I've got {_join(players)}. Did I get everyone?"


def how_to_answer(by_text: bool = True) -> str:
    """Once, after the rules."""
    return ("Say the number or the answer. You can text it too." if by_text
            else "Say the number or the answer.")


def rules_known() -> str:
    """Instead of RULES when everyone has played on an earlier call."""
    return "You all know how this works. Brains on."


def next_game(number: int) -> str:
    return f"Game {number}. New questions."


def too_few_to_play() -> str:
    return "We need at least two players. Find a friend and call me back!"


# ---- a question -----------------------------------------------------------------


def turn(name: str, question: Question) -> str:
    return f"{name}, {question.category} for {question.points}."


def read_options(options: list[tuple[int, str]]) -> str:
    return " ".join(f"{NUMBERS[number - 1]}, {option}." for number, option in options)


# The last words before somebody answers. A phone can echo them, and the call drops the echo
# from the start of an answer (`facetime.voice.without_echo`), so none of these may end in a
# number or in an option.


def your_answer(name: str) -> str:
    return f"{name}, your answer?"


def nudge(name: str, by_text: bool = True) -> str:
    """Nothing yet, or nothing that made sense."""
    return (f"{name}, I need a number or a name. Say it, or text it."
            if by_text else f"{name}, I need a number or a name. What do you think?")


def steal(name: str, missed: str, choice: str | None) -> str:
    """The player before missed: `choice` is what they said, None if nothing."""
    what = f"Not {choice}." if choice else f"Nothing from {missed}."
    return f"{what} {name}, can you steal it?"


def right(name: str, points: int, stolen: bool) -> str:
    return f"Stolen! {points} to {name}." if stolen else f"Correct! {points} to {name}."


def nobody(answer: str) -> str:
    return f"Nobody got it. It was {answer}."


def standings(scores: dict[str, int]) -> str:
    """Between the easy and the harder questions."""
    return f"So far: {_scores(scores)}. Now they get harder."


def _scores(scores: dict[str, int]) -> str:
    return ", ".join(f"{name} {points}" for name, points in ranked(scores))


def ranked(scores: dict[str, int]) -> list[tuple[str, int]]:
    """Best first, and by name if level: the same order on the call and on the cards."""
    return sorted(scores.items(), key=lambda item: (-item[1], name_key(item[0])))


# ---- the ending -----------------------------------------------------------------


def back_for_result() -> str:
    """The host restarted before it had finished the ending."""
    return "Sorry, I dropped out for a second. Here's how it ended."


def back_mid_game() -> str:
    return "Sorry, I dropped out for a second. Where were we?"


def out_of_time() -> str:
    return "We're almost out of time on this call, so that was the last one."


def stopped() -> str:
    return "That's too few of you to keep going, so let's stop there."


def result_start(result: Result) -> str:
    """Up to the drum roll."""
    return "That's the quiz. And the winner is..."


def result_answer(result: Result) -> str:
    """The moment itself, after the drum roll."""
    if not result.winners:
        return "Nobody!"
    return "It's a tie!" if len(result.winners) > 1 else f"{result.winners[0]}!"


def result_rest(result: Result) -> str:
    if not result.winners:
        return "Zero points all round. I've taught smarter breakfasts."
    lines = []
    if len(result.winners) > 1:
        lines.append(f"{_join(result.winners)}, you share it.")
    lines.append(f"Final scores: {_scores(result.scores)}.")
    if thief := top_thief(result):
        name, times = thief
        lines.append(f"{name} stole {times} {'question' if times == 1 else 'questions'}. Shameless.")
    return " ".join(lines)


def top_thief(result: Result) -> tuple[str, int] | None:
    """Who stole the most, if one player did. Not someone who has left."""
    steals = {name: n for name, n in result.steals.items() if name in result.scores}
    top = max(steals.values(), default=0)
    best = [name for name, times in steals.items() if times == top]
    return (best[0], top) if len(best) == 1 else None


def caption(result: Result) -> str:
    """The headline of the last card, on the tile and in the recap."""
    if result.stopped:
        return "Game over"
    if not result.winners:
        return "Nobody wins"
    return "It's a tie!" if len(result.winners) > 1 else f"{result.winners[0]} wins!"


def subtitle(result: Result) -> str:
    if result.stopped:
        return "Too few players left"
    if not result.winners:
        return "Zero points all round"
    top = max(result.scores.values())
    return (f"{' & '.join(result.winners)}: {top} each" if len(result.winners) > 1
            else f"{top} points")


def facts(result: Result) -> list[tuple[str, str]]:
    """Up to two (label, value) pairs for the recap."""
    told = [("Got right", f"{result.right} of {len(result.questions)}")]
    if thief := top_thief(result):
        told.append(("Most steals", f"{thief[0]}, {thief[1]}"))
    return told


# ---- leaving ------------------------------------------------------------------------


def goodbye(recap: bool = True) -> str:
    texted = "The scores are in your texts. " if recap else ""
    return f"Class dismissed! {texted}Thanks for playing, I'm heading out."
