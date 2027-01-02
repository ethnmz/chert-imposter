"""What the host says in This or That, in order (CHE-62).

All of it is plain code. The game moves fast: the host reads the two options, waits for the
texts, says how the group split, and calls out anyone left on their own.
"""

from __future__ import annotations

from game.script import _join
from game.this_or_that.machine import Prompt, Result

# ---- start and join ---------------------------------------------------------

RULES = "Two choices, one answer. Shout your picks, one after another."


def greeting() -> str:
    """When players check in by text."""
    return ("Hey everyone! I'm your host for This or That. To join, text me at this same "
            "number. If you've played before, just say hi. If you're new, text your first name "
            "and your phone number.")


def greeting_by_voice() -> str:
    return "Hey everyone! I'm your host for This or That."


def welcome_back(players: list[str]) -> str:
    return f"{greeting_by_voice()} I've got {_join(players)}. Did I get everyone?"


def rules_known() -> str:
    """Instead of RULES when everyone has played on an earlier call."""
    return "You know the drill. Pick a side."


def pack_intro(pack: str) -> str:
    return f"Today's pack: {pack}." if pack else ""


def next_game(number: int, pack: str = "") -> str:
    return f"Game {number}. New pack: {pack}." if pack else f"Game {number}."


def too_few_to_play() -> str:
    return "We need at least two players. Find a friend and call me back!"


# ---- a prompt ------------------------------------------------------------------


def ask(prompt: Prompt, number: int, total: int) -> str:
    """The prompt itself. The board on the tile numbers the two. Every prompt but the first
    ends on "Go!", so an echo of it is never taken for a pick."""
    question = f"{prompt.this}, or {prompt.that}?"
    if number == 1:
        return f"First one. {question}"
    return f"Last one. {question} Go!" if number == total else f"{question} Go!"


def order_is(names: list[str]) -> str:
    """Said once, before anyone shouts."""
    return f"Shout in this order: {_join(names)}. Go!"


def again(name: str, heard: int) -> str:
    """Too few picks to know whose is whose. `name` goes first."""
    return f"I only caught {heard}. Again, starting with {name}. Go!"


def split(prompt: Prompt, sides: dict[str, list[str]], players: int) -> str:
    """How the group went. `sides`: option -> who picked it, bigger side first
    (`machine.sides`). `players`: how many were asked."""
    (big, with_big), (small, with_small) = sides.items()
    answered = len(with_big) + len(with_small)
    if answered == 0:
        return "Not one answer. Bold strategy. Next."
    if not with_small:
        if answered == 1:
            return f"Just {with_big[0]}, with {big}. Everyone else is scared."
        if answered == 2 and players == 2:
            return f"You both picked {big}. Cute."
        return f"Unanimous! Everyone's with {big}."
    if answered == 2:
        return f"Split! {with_big[0]} says {big}, {with_small[0]} says {small}. Fight it out."
    many = answered > 4  # too many names to read out: count instead
    if len(with_small) == 1:
        if many:
            return (f"{len(with_big)} for {big}. {with_small[0]}, you're on your own with "
                    f"{small}. Defend yourself.")
        return (f"{_join(with_big)}: {big}. {with_small[0]}, you're on your own with {small}. "
                "Defend yourself.")
    even = "Dead even. " if len(with_big) == len(with_small) else ""
    if many:
        return f"{even}{len(with_big)} for {big}, {len(with_small)} for {small}."
    return f"{even}{_join(with_big)}: {big}. {_join(with_small)}: {small}."


def defends(sides: dict[str, list[str]]) -> bool:
    """The host leaves a moment to argue: a split with two players, or one player alone."""
    small = list(sides.values())[1]
    answered = sum(len(names) for names in sides.values())
    return bool(small) and (answered == 2 or len(small) == 1)


def moving_on() -> str:
    return "Okay, moving on."


# ---- the ending -----------------------------------------------------------------


def back_for_result() -> str:
    """The host restarted before it had finished the ending."""
    return "Sorry, I dropped out for a second. Here's how you did."


def back_mid_round() -> str:
    return "Sorry, I dropped out for a second. Where were we?"


def stopped() -> str:
    return "That's too few of you to keep going, so let's wrap it up."


def nothing_to_tell() -> str:
    """Too few answers to compare any two players."""
    return "I never got enough answers to compare you, so there's nothing to tell."


def result_start(result: Result) -> str:
    """Up to the drum roll."""
    if len(result.pairs) == 1:
        return "That's the last one. So, how in sync are you two? You matched on..."
    return "That's the last one. The two of you most in sync are..."


def result_answer(result: Result) -> str:
    """The moment itself, after the drum roll."""
    if len(result.pairs) == 1:
        pair = result.pairs[0]
        return f"{pair['matches']} out of {pair['of']}!"
    best = result.best
    if not best:
        return "Nobody!"
    return f"{_join(best[0]['players'])}!" if len(best) == 1 else "It's a tie!"


def result_rest(result: Result) -> str:
    best, lines = result.best, []
    if len(result.pairs) > 1:
        if len(best) == 1:
            pair = best[0]
            lines.append(f"Same answer {pair['matches']} times out of {pair['of']}.")
        elif best:
            lines.append(f"{len(best)} pairs, level on {best[0]['matches']}. Nobody's special.")
        else:
            lines.append("Not one match. I'm honestly impressed.")
    if result.answered and len(result.pairs) > 1:
        lines.append(_together(result.unanimous, result.answered))
    if result.lone_wolf:
        times = result.alone[result.lone_wolf]
        lines.append(f"And our lone wolf: {result.lone_wolf}, on their own {times} times.")
    return " ".join(lines)


def _together(unanimous: int, of: int) -> str:
    if unanimous == 0:
        return "You never all agreed. Not once."
    if unanimous == of:
        return "You all agreed on every single one. Suspicious."
    return f"You all agreed on {unanimous} out of {of}."


def caption(result: Result) -> str:
    """The headline of the last card, on the tile and in the recap."""
    if len(result.pairs) == 1:
        return f"{result.pairs[0]['matches']} out of {result.pairs[0]['of']}"
    best = result.best
    if not best:
        return "No match"
    return " & ".join(best[0]["players"]) if len(best) == 1 else "It's a tie"


def subtitle(result: Result) -> str:
    if len(result.pairs) == 1:
        return f"How in sync {_join(result.pairs[0]['players'])} are"
    if not result.best:
        return "Nobody matched"
    top = result.best[0]
    return (f"Most in sync: {top['matches']} of {top['of']}" if len(result.best) == 1
            else f"{len(result.best)} pairs on {top['matches']} each")


def facts(result: Result) -> list[tuple[str, str]]:
    """Up to two labelled facts for the last card."""
    told = []
    if len(result.pairs) > 1 and result.answered:
        told.append(("All agreed", f"{result.unanimous} of {result.answered}"))
    if result.lone_wolf:
        told.append(("Lone wolf", result.lone_wolf))
    return told


# ---- play again or leave ----------------------------------------------------------


def goodbye(recap: bool = True) -> str:
    texted = "The recap's in your texts. " if recap else ""
    return f"That's a wrap! {texted}Thanks for playing, I'm heading out."
