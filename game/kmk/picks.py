"""Read who someone would kiss, marry and kill, from a text or from speech (CHE-61).

All of these mean the same, with the options 1 Shrek, 2 Batman, 3 Dracula:

    2 1 3                       numbers, in the order kiss, marry, kill
    Batman, Shrek, Dracula      names, in the same order
    kiss 2 marry 1 kill 3       any order, once the actions are named
    I'd kill Dracula and marry Shrek      the one left over is filled in
    Batman kiss, Shrek marry    the option can come first

Plain code, no model. Anything unclear is left out, so the host can ask again.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from difflib import SequenceMatcher

from game.kmk.machine import ACTIONS

_ACTIONS = {word: action for action, words in {
    "kiss": ("kiss", "kissing", "kissed", "smooch", "k1ss"),
    "marry": ("marry", "marrying", "married", "mary", "merry", "wed", "wife", "husband"),
    "kill": ("kill", "killing", "killed", "murder", "murdering"),
}.items() for word in words}
_NUMBERS = {"one": 1, "two": 2, "three": 3}
_SMALL = {"the", "and", "for", "who", "with", "your", "that", "you", "from"}
_CLOSE = 0.8  # how alike a misspelled or misheard name has to be, 0 to 1


def words(text: str) -> list[str]:
    """Lowercase words with no accents or punctuation: "Beyoncé's" is "beyonce"."""
    plain = unicodedata.normalize("NFKD", text.replace("\u2019", "'"))
    plain = "".join(c for c in plain if not unicodedata.combining(c)).casefold()
    return [re.sub(r"'s?$", "", w).replace("'", "") for w in re.findall(r"[a-z0-9']+", plain)
            if w.strip("'")]


def _names(options: Sequence[str]) -> dict[str, int]:
    """Words that mean just one of the options: "rock" for The Rock. -> its index"""
    found: dict[str, set[int]] = {}
    for index, option in enumerate(options):
        for word in words(option):
            found.setdefault(word, set()).add(index)
    return {word: next(iter(where)) for word, where in found.items()
            if len(where) == 1 and len(word) > 2 and word not in _SMALL and word not in _ACTIONS}


def _named(word: str, names: dict[str, int]) -> int | None:
    """The option this word names, allowing for a typo in a longer word."""
    if word in names:
        return names[word]
    if len(word) < 5:
        return None
    close = {index for name, index in names.items()
             if len(name) >= 5 and SequenceMatcher(None, word, name).ratio() >= _CLOSE}
    return close.pop() if len(close) == 1 else None


def _items(text: str, options: Sequence[str]) -> list[str | int]:
    """The actions (as strings) and options (as indexes) in the text, in order."""
    names, said = _names(options), words(text)
    spelled = not any(_named(word, names) is not None for word in said
                      if word not in _ACTIONS)  # "marry" is nearly "Harry"
    items: list[str | int] = []
    for word in said:
        if re.fullmatch(r"[123]{3}", word):  # "213"
            items += [int(digit) - 1 for digit in word]
            continue
        if word in _ACTIONS:
            item: str | int | None = _ACTIONS[word]
        elif word in ("1", "2", "3"):
            item = int(word) - 1
        elif spelled and word in _NUMBERS:  # "one" is also just a word
            item = _NUMBERS[word] - 1
        else:
            item = _named(word, names)
        if item is not None and (not items or items[-1] != item):  # "Taylor Swift": once
            items.append(item)
    return items


def read_picks(text: str | None, options: Sequence[str],
               so_far: dict[str, str] | None = None) -> dict[str, str]:
    """What is clear from `text`: {"kiss": option, ...}, maybe not all three.

    `so_far` is what the same player already said this round, when the host asks
    again for the rest. Two that are known settle the third. An option given two
    jobs, or a job given two options, leaves both out.
    """
    items = _items(text or "", options)
    actions = [item for item in items if isinstance(item, str)]
    chosen = [item for item in items if isinstance(item, int)]
    so_far = dict(so_far or {})
    said: list[tuple[str, int]] = []
    if not actions:
        if len(chosen) == 3 and len(set(chosen)) == 3:
            said = list(zip(ACTIONS, chosen))
        elif so_far and not {options[index] for index in chosen} & set(so_far.values()):
            # "Who do you marry?" "Shrek."
            said = list(zip([a for a in ACTIONS if a not in so_far], chosen))
    else:
        first, second = (str, int) if isinstance(items[0], str) else (int, str)
        for one, other in zip(items, items[1:]):
            if isinstance(one, first) and isinstance(other, second):
                said.append((one, other) if first is str else (other, one))

    picks = {**so_far}
    fresh: dict[str, str] = {}
    for action, index in said:
        option = options[index]
        if fresh.get(action, option) != option:
            return so_far  # "marry Shrek, no, marry Batman": ask again
        fresh[action] = option
    picks = {a: o for a, o in picks.items() if a not in fresh and o not in fresh.values()} | fresh
    if len(set(picks.values())) != len(picks):
        return so_far
    if len(picks) == 2:
        action = next(a for a in ACTIONS if a not in picks)
        picks[action] = next(o for o in options if o not in picks.values())
    return {action: picks[action] for action in ACTIONS if action in picks}
