"""What the host says in Kiss, Marry, Kill, in order (CHE-59).

All of it is plain code. The host shows three celebrities, then keeps quiet while the group
talks, so there isn't much to say. Nothing here is about how a real person looks, or claims
anything about them.
"""

from __future__ import annotations

from game.kmk.celebs import spoken
from game.kmk.machine import ACTIONS, Result, Trio
from game.script import _join

# ---- start and join ---------------------------------------------------------

RULES = ("I show you three famous people. Kiss one, marry one, kill one. "
         "Argue about it as long as you like, then text me your picks.")
RULES_BY_VOICE = "I show you three famous people. Kiss one, marry one, kill one."


def greeting() -> str:
    """When players check in by text."""
    return ("Hey everyone! I'm your host for Kiss, Marry, Kill. To join, text me at this same "
            "number. If you've played before, just say hi. If you're new, text your first name "
            "and your phone number.")


def greeting_by_voice() -> str:
    return "Hey everyone! I'm your host for Kiss, Marry, Kill."


def welcome_back(players: list[str]) -> str:
    return f"{greeting_by_voice()} I've got {_join(players)}. Did I get everyone?"


def rules_known() -> str:
    """Instead of RULES when everyone has played on an earlier call."""
    return "You all know how this works. Let's ruin some reputations."


def next_game(number: int) -> str:
    return f"Game {number}. New faces."


def too_few_to_play() -> str:
    return "We need at least two players. Find a friend and call me back!"


# ---- a round ------------------------------------------------------------------


def round_start(number: int, total: int) -> str:
    if number == 1:
        return "Here's your first three." if total > 1 else "Here's your three."
    return "Last three." if number == total else "Next three."


def reveal(trio: Trio, index: int) -> str:
    """One of the three, as their photo fills the tile. The number is how to text them."""
    return f"Number {('one', 'two', 'three')[index]}: {spoken(trio.options[index])}."


def how_to_answer(number: int, by_text: bool = True) -> str:
    """The last thing the host says before the group talks."""
    if not by_text:
        return "Talk it over. Then I'll ask each of you."
    if number == 1:
        return ("Talk it over. When you know, text me who you'd kiss, then marry, then kill. "
                "Like 2, 1, 3. Names work too.")
    return "Kiss, marry, kill. Text me when you know."


def still_waiting(names: list[str]) -> str:
    return f"No rush, but I'm still waiting on {_join(names)}."


def last_call(names: list[str]) -> str:
    return f"Last call, {_join(names)}. Text me your picks, or I'm moving on without you."


def everyone_in() -> str:
    return "Okay, everyone's in."


def ask_picks(name: str) -> str:
    """Out loud, in a rehearsal."""
    return f"{name}, who do you kiss, who do you marry, and who do you kill?"


def ask_rest(name: str, trio: Trio, so_far: dict[str, str]) -> str:
    """They only said part of it."""
    if not so_far:
        return (f"Sorry {name}, say it like this: kiss {spoken(trio.options[0])}, "
                f"marry {spoken(trio.options[1])}.")
    missing = [action for action in ACTIONS if action not in so_far]
    told = _join([f"{action} {spoken(option)}" for action, option in so_far.items()])
    return f"Got it, {told}. {name}, who do you {missing[0]}?"


def no_picks(names: list[str]) -> str:
    return f"Nothing from {_join(names)}. Too scared to answer. Moving on."


def nobody_picked() -> str:
    return "Not one answer. Incredible commitment to staying out of trouble. Moving on."


# ---- the ending -----------------------------------------------------------------


def back_for_result() -> str:
    """The host restarted before it had finished the ending."""
    return "Sorry, I dropped out for a second. Here's how you did."


def back_mid_round() -> str:
    return "Sorry, I dropped out for a second. Where were we?"


def stopped() -> str:
    return "That's too few of you to keep going, so let's wrap it up."


def result_start(result: Result) -> str:
    """Up to the drum roll."""
    if len(result.pairs) == 1:
        return "That's all of them. So, how alike do you two think? You agreed on..."
    return "That's all of them. The two of you who think most alike are..."


def result_answer(result: Result) -> str:
    """The moment itself, after the drum roll."""
    best = result.best
    if len(result.pairs) == 1:
        pair = result.pairs[0]
        return f"{pair['matches']} out of {pair['of']}!"
    if not best:
        return "Nobody!"
    if len(best) == 1:
        return f"{_join(best[0]['players'])}!"
    return "It's a tie!"


def result_rest(result: Result) -> str:
    best = result.best
    if not best:
        lines = ["You didn't agree on a single thing. I'm honestly impressed."]
    elif len(best) == 1:
        pair = best[0]
        lines = [] if len(result.pairs) == 1 else [
            f"You agreed on {pair['matches']} out of {pair['of']}."]
        lines.append(_rating(pair["matches"] / pair["of"]))
    elif len(best) == 2:
        lines = [f"{_join(best[0]['players'])}, level with {_join(best[1]['players'])}, "
                 f"on {best[0]['matches']} each. Fight about it."]
    else:
        lines = [f"{len(best)} pairs, all level on {best[0]['matches']}. "
                 "You're all equally wrong."]
    if least := result.least:
        lines.append(f"{_join(least['players'])}, you agreed on {least['matches'] or 'nothing'}. "
                     "I don't know how you're friends.")
    if "marry" in result.favorites:
        lines.append(f"Most married: {spoken(result.favorites['marry'])}.")
    if "kill" in result.favorites:
        lines.append(f"Most killed: {spoken(result.favorites['kill'])}.")
    return " ".join(lines)


def _rating(share: float) -> str:
    if share >= 0.75:
        return "That's basically one person with two phones."
    if share >= 0.4:
        return "Close enough to share a brain. Just the one."
    return "That's barely a friendship, but I'll take it."


def nothing_to_tell() -> str:
    """Too few answers to compare any two players."""
    return "I never got enough answers to compare you, so there's nothing to tell. Cowards."


def caption(result: Result) -> str:
    """The headline of the last card, on the tile and in the recap."""
    best = result.best
    if len(result.pairs) == 1:
        return f"{result.pairs[0]['matches']} out of {result.pairs[0]['of']}"
    if not best:
        return "No match"
    if len(best) == 1:
        return " & ".join(best[0]["players"])
    return "It's a tie"


def subtitle(result: Result) -> str:
    if len(result.pairs) == 1:
        return f"How alike {_join(result.pairs[0]['players'])} think"
    if not result.best:
        return "Nobody agreed on anything"
    top = result.best[0]
    return (f"Think most alike: {top['matches']} of {top['of']}" if len(result.best) == 1
            else f"{len(result.best)} pairs on {top['matches']} each")


def least_alike(result: Result) -> str:
    """The other end, for the last card and the recap. "" if there is no such pair."""
    least = result.least
    return (f"Least alike: {' & '.join(least['players'])}, {least['matches']} of {least['of']}"
            if least else "")


def who_picked(done: dict, option: str) -> list[tuple[str, str]]:
    """What became of one of a round's three: [("Kiss", "Ana, Ben"), ("Kill", "Cy")]."""
    told = []
    for action in ACTIONS:
        if names := [player for player, picks in done["picks"].items() if picks[action] == option]:
            told.append((action.capitalize(), ", ".join(names)))
    return told


# ---- play again or leave ----------------------------------------------------------


def goodbye(recap: bool = True) -> str:
    texted = "The recap's in your texts. " if recap else ""
    return f"That's a wrap! {texted}Thanks for playing, I'm heading out."
