"""What the host says in Kiss, Marry, Kill, in order (CHE-59).

Every line has a plain-code version here, so a game runs end to end with no AI.
Claude is used for one optional thing, `roasts`: a jab at a pick, ending in a
question. Each draft is checked in code and replaced by a ready-made line if it is
off. The picks, and who thinks alike, always come from code.

The roasts go at the pick, never at the player, and never at how a real person looks.
Nothing here is flirty or graphic: it is a game about bad taste, not about anyone's body.
"""

from __future__ import annotations

import logging
import zlib
from typing import TYPE_CHECKING

from game.kmk.machine import ACTIONS, KissMarryKill, Result, Trio, same_picks
from game.kmk.packs import pack_line
from game.kmk.picks import words
from game.machine import name_key
from game.script import MAX_QUESTION_WORDS, MODEL, _join, _Questions

if TYPE_CHECKING:
    import anthropic

log = logging.getLogger(__name__)

ROASTS_PER_ROUND = 2

# ---- start and join ---------------------------------------------------------

RULES = ("Three names. You kiss one, marry one and kill one. Text me your picks in secret, "
         "then defend them out loud.")
RULES_BY_VOICE = "Three names. You kiss one, marry one and kill one. Then you defend it."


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
    return f"Game {number}. New names."


def too_few_to_play() -> str:
    return "We need at least two players. Find a friend and call me back!"


# ---- a round ------------------------------------------------------------------


def round_start(number: int, total: int, trio: Trio) -> str:
    """The pack. `options` follows at once."""
    opener = "Last round" if number == total and total > 1 else f"Round {number}"
    return f"{opener}: {trio.pack}. {pack_line(trio.pack)}".strip()


def options(trio: Trio) -> str:
    return f"Kiss, marry, kill: {_join([in_line(o) for o in trio.options], 'or')}?"


def how_to_answer(number: int, by_text: bool = True) -> str:
    """The first round explains the numbers. Later ones only say go."""
    if not by_text:
        return "I'll ask each of you. No stealing answers."
    if number == 1:
        return ("Text me three numbers: who you'd kiss, then marry, then kill. "
                "Like 2, 1, 3. Names work too. Go!")
    return "Text me your picks. Go!"


def waiting_for_picks(names: list[str]) -> str:
    return f"Still waiting on {_join(names)}. Kiss, marry, kill, in that order."


def ask_picks(name: str, late: bool = False) -> str:
    """Out loud: in a rehearsal, or (`late`) for someone whose text never came."""
    if late:
        return f"{name}, I didn't get your text. Just tell me: who do you kiss, marry and kill?"
    return f"{name}, who do you kiss, who do you marry, and who do you kill?"


def ask_rest(name: str, trio: Trio, so_far: dict[str, str]) -> str:
    """They only said part of it."""
    if not so_far:
        return (f"Sorry {name}, say it like this: kiss {in_line(trio.options[0])}, "
                f"marry {in_line(trio.options[1])}.")
    missing = [action for action in ACTIONS if action not in so_far]
    return f"Got it, {_picks(so_far)}. {name}, who do you {missing[0]}?"


def no_picks(names: list[str]) -> str:
    return f"Nothing from {_join(names)}. Too scared to answer. Noted."


def nobody_picked() -> str:
    return "Not one answer. Incredible commitment to staying out of trouble. Moving on."


def picks_in() -> str:
    return "Okay, I've got your picks. Let's hear them."


# ---- the picks, out loud ------------------------------------------------------


def in_line(option: str) -> str:
    """The option inside a sentence: "The gym bro" is "the gym bro". The Rock keeps his."""
    return f"the {option[4:]}" if option.startswith("The ") and option[4:5].islower() else option


def _picks(picks: dict[str, str]) -> str:
    return _join([f"{action} {in_line(picks[action])}" for action in ACTIONS if action in picks])


def groups(picks: dict[str, dict[str, str]]) -> list[tuple[list[str], dict[str, str]]]:
    """Players with the very same picks are read out together."""
    grouped: list[tuple[list[str], dict[str, str]]] = []
    for player, chosen in picks.items():
        match = next((names for names, same in grouped if same == chosen), None)
        if match is None:
            grouped.append(([player], chosen))
        else:
            match.append(player)
    return grouped


def read_out(names: list[str], picks: dict[str, str]) -> str:
    return f"{_join(names)} would {_picks(picks)}."


def verdict(picks: dict[str, dict[str, str]], number: int = 1) -> str:
    """One line on how the group did, always true. "" with fewer than two players' picks."""
    if len(picks) < 2:
        return ""
    chosen = list(picks.values())
    everyone = "You both" if len(picks) == 2 else "All of you"
    if all(same == chosen[0] for same in chosen):
        return ("Word for word the same. That's not taste, that's a cult.",
                "Identical. Did you rehearse this?",
                "The same answer again. I have nothing to work with.")[(number - 1) % 3]
    shared = {action: chosen[0][action] for action in ACTIONS
              if all(c[action] == chosen[0][action] for c in chosen)}
    if "kill" in shared:
        return f"{everyone} killed {in_line(shared['kill'])}. No hesitation. Cold."
    if "marry" in shared:
        return f"{everyone} want to marry {in_line(shared['marry'])}. That's going to be a crowded wedding."
    if "kiss" in shared:
        return f"{everyone} would kiss {in_line(shared['kiss'])}. At least you agree on something."
    if not any(same_picks(a, b) for i, a in enumerate(chosen) for b in chosen[i + 1:]):
        return "Not one match. How are you even friends?"
    return ""


# ---- defend it ----------------------------------------------------------------

# Each works for a person, a thing or a place. A game repeats none of them.
LINES = {
    "kill": (
        "{player}, you killed {option}. On what charges?",
        "{player}, {option} had plans this weekend. Why did it have to end like this?",
        "{player}, out of all three, {option} had to go. What's your defense?",
        "{player}, you picked {option} to kill way too fast. What happened between you two?",
        "{player}, imagine {option}'s group chat right now. How do you explain yourself?",
        "{player}, killing {option} is a choice. Who hurt you?",
        "{player}, I'm reading the charges, and it says {option}. Guilty, or not guilty, and why?",
    ),
    "marry": (
        "{player}, you're marrying {option}. Read me your vows. One sentence. Go. What are they?",
        "{player}, forever is a long time with {option}. Have you thought about this at all?",
        "{player}, picture telling your family about {option}. What do you say first?",
        "{player}, {option} leaves dishes in the sink for forty years. Still yes?",
        "{player}, you chose {option} for life. What's the plan when the honeymoon ends?",
        "{player}, I give you and {option} six weeks. Why am I wrong?",
        "{player}, marrying {option}. Was this love, or were you just out of options?",
    ),
    "kiss": (
        "{player}, {option} is good enough to kiss, but not to marry. What's the problem?",
        "{player}, you'd kiss {option} and then just leave. Is that who you are?",
        "{player}, {option} is waiting for a call back. What do you tell them?",
        "{player}, so {option} gets a kiss and no ring. How do you sleep at night?",
        "{player}, one kiss, and then you never speak to {option} again. Why not more?",
        "{player}, {option} thought you two had something real. What went wrong?",
        "{player}, explain {option} to the group. Slowly. What were you thinking?",
    ),
}
COMEBACKS = (
    "Terrible answer. Said with so much confidence, though.",
    "I've heard enough. The court is not convinced.",
    "Okay. I'm writing that down, and I'm telling everyone.",
    "That made it worse. Well done.",
    "Sure. We'll let your friends decide how to feel about that.",
)


def variety(deck: list[Trio]) -> int:
    """Where a game starts in the ready-made lines. From its prompts, so it changes from
    game to game, but a restarted host gets the same number."""
    return zlib.crc32("/".join(name_key(o) for trio in deck for o in trio.options).encode())


def comeback(number: int, start: int = 0) -> str:
    return COMEBACKS[(start + number - 1) % len(COMEBACKS)]


def roast_targets(game: KissMarryKill, limit: int = ROASTS_PER_ROUND) -> list[dict]:
    """Who defends which pick this round: [{"player", "action", "option"}], in plain code.

    Whoever has defended least goes first, so it evens out over a game. Then whoever
    agreed least with the rest. Each is asked about a pick nobody else made, if they
    have one, and two players are never asked about the same kind of pick.
    """
    if not game.history:
        return []
    picks = {p: chosen for p, chosen in game.history[-1]["picks"].items() if p in game.players}
    asked = [d["player"] for d in game.defenses if d["round"] < game.round]

    def order(player: str) -> tuple[int, int]:
        return (asked.count(player), sum(same_picks(picks[player], other)
                                         for name, other in picks.items() if name != player))

    start = variety(game.deck) + game.round
    targets: list[dict] = []
    for player in sorted(picks, key=order)[:limit]:
        turned = [ACTIONS[(start + i) % 3] for i in range(3)]
        free = [a for a in turned if a not in [t["action"] for t in targets]]
        alone = [a for a in free if not any(
            other[a] == picks[player][a] for name, other in picks.items() if name != player)]
        action = (alone or free)[0]
        targets.append({"player": player, "action": action, "option": picks[player][action]})
    return targets


def ready_made(target: dict, number: int, start: int = 0) -> str:
    lines = LINES[target["action"]]
    line = lines[(start + number) % len(lines)]
    return line.format(player=target["player"], option=in_line(target["option"]))


def roasts(game: KissMarryKill, client: anthropic.Anthropic | None = None) -> list[dict]:
    """[{"player", "question"}]: who defends their picks this round, and what they're asked.

    With a client, Claude writes the questions. Any that fails the checks is replaced.
    """
    targets = roast_targets(game)
    start = variety(game.deck)
    questions = [ready_made(target, game.round, start) for target in targets]
    if client is not None and targets:
        for i, draft in enumerate(_draft(client, game, targets)[:len(targets)]):
            if _usable(draft, targets[i]):
                questions[i] = draft
    return [{"player": t["player"], "question": q} for t, q in zip(targets, questions, strict=True)]


def _usable(draft: str, target: dict) -> bool:
    """About the right player and the right pick, short, and a question."""
    said = set(words(draft))
    return (bool(draft) and len(draft.split()) <= MAX_QUESTION_WORDS and draft.endswith("?")
            and name_key(target["player"]) in name_key(draft)
            and bool(said & {w for w in words(target["option"]) if len(w) > 2}))


def _draft(client: anthropic.Anthropic, game: KissMarryKill, targets: list[dict]) -> list[str]:
    import anthropic  # only needed when a client is used

    done = game.history[-1]
    answers = "\n".join(f"- {player}: {_picks(picks)}" for player, picks in done["picks"].items())
    asks = "\n".join(f"{i + 1}. {t['player']}, about the choice to {t['action']} {t['option']}"
                     for i, t in enumerate(targets))
    prompt = (
        "You're the host of Kiss, Marry, Kill, a party game on a group FaceTime call with friends: "
        "quick, dry and merciless about bad taste. This round's options were "
        f"{_join(done['options'])}. The answers:\n{answers}\n\n"
        "For each of these, write one line: a sharp, funny jab at that one choice, then a short "
        "question that makes the player defend it.\n"
        "- Start with the player's name, say the option's name, and end with the question. "
        "20 words at most, easy to say out loud.\n"
        "- Be specific to that choice. No generic jokes.\n"
        "- Roast the choice, never the player: nothing about looks, family, identity, background "
        "or who they are attracted to.\n"
        "- Options can be real people. Never mention their body, looks, relationships, health or "
        "scandals, and never claim anything about them as a fact. Joke about what they're famous "
        "for.\n"
        "- \"Kill\" is only a game word. Nothing violent or graphic. Nothing flirty or suggestive.\n"
        "- Go equally hard on everyone.\n\n"
        f"In this order:\n{asks}"
    )
    try:
        response = client.messages.parse(
            model=MODEL,
            max_tokens=2048,
            output_config={"effort": "low"},  # written live, while the picks are read out
            messages=[{"role": "user", "content": prompt}],
            output_format=_Questions,
        )
    except anthropic.APIError as error:
        log.warning("The roasts failed: %s", error)
        return []
    if response.stop_reason != "end_turn" or response.parsed_output is None:
        return []
    return [q.strip() for q in response.parsed_output.questions]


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
        return "That's the game. So, how alike do you two think? You agreed on..."
    return "That's the game. The two of you who think most alike are..."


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
    if "marry" in result.favorites:
        lines.append(f"Most married: {in_line(result.favorites['marry'])}.")
    if "kill" in result.favorites:
        lines.append(f"Most killed: {in_line(result.favorites['kill'])}.")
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
    return ("Think most alike" if len(result.best) == 1
            else f"{len(result.best)} pairs on {top['matches']} each")


# ---- play again or leave ----------------------------------------------------------


def goodbye(recap: bool = True) -> str:
    texted = "The recap's in your texts. " if recap else ""
    return f"That's a wrap! {texted}Thanks for playing, I'm heading out."
