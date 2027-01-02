"""Read which of the two someone picked, from a text or from speech (CHE-63).

With the prompt 1 Pizza, 2 Tacos, all of these mean Tacos:

    2    #2    two    the second one    tacos    TACOS!!    def tacos    taco

Plain code, no model. Anything unclear, or that names both, is None, so the host can ask
again.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from game.machine import name_key
from game.this_or_that.machine import Prompt

_NUMBERS = {"1": 0, "one": 0, "first": 0, "2": 1, "two": 1, "second": 1}
_SMALL = {"the", "and", "for", "with", "you", "your", "are", "its", "all", "out",
          "one", "two", "first", "second", "a", "an", "of", "to", "in", "on", "is", "it",
          "or", "at", "be", "yes"}
_CLOSE = 0.8  # how alike a misspelled or misheard word has to be, 0 to 1


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.casefold().replace("’", "'"))


def _stem(word: str) -> str:
    """"tacos" and "taco" are the same answer."""
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _own_words(prompt: Prompt) -> list[set[str]]:
    """For each option, the words that name it and not the other one."""
    said = [{_stem(w) for w in words(option) if w not in _SMALL} for option in prompt.options]
    return [said[0] - said[1], said[1] - said[0]]


def _matches(word: str, own: set[str]) -> bool:
    word = _stem(word)
    return word in own or (len(word) >= 5 and any(
        len(name) >= 5 and SequenceMatcher(None, word, name).ratio() >= _CLOSE for name in own))


def read_choice(text: str | None, prompt: Prompt) -> str | None:
    """The option `text` picks, or None if it isn't clear."""
    if not text:
        return None
    key = name_key(text)
    for option in prompt.options:  # the whole option, as written: "Hot dog is not"
        if name_key(option) == key:
            return option
    said = words(text)
    # A number word that is part of an option ("Cereal first") names it, not a position.
    # A digit is always a position: it's what the card asks for.
    in_options = {w for option in prompt.options for w in words(option)}
    numbers = [w for w in said if w in _NUMBERS and (w.isdigit() or w not in in_options)]
    picked: set[int] = {_NUMBERS[w] for w in numbers if w not in ("one", "two")}
    if not picked and len(said) <= 3:  # "one" on its own, not "one of my favourites"
        picked = {_NUMBERS[w] for w in numbers if w in ("one", "two")}
    own = _own_words(prompt)
    picked |= {index for index in (0, 1)
               if any(_matches(w, own[index]) for w in said if not w.isdigit())}
    if len(picked) != 1:
        return None
    return prompt.options[picked.pop()]


# Words before "one" that make it part of a phrase and not a pick: "the second one".
_NOT_A_ONE = {"the", "first", "second", "that", "this", "another", "which", "no", "every", "each"}


def read_picks(text: str | None, prompt: Prompt) -> list[str]:
    """Every pick in `text`, in the order said: "tacos pizza tacos" is three people.

    The words of one name ("ice cream") are one pick; the same word again is the next one.
    """
    said = words(text or "")
    own = _own_words(prompt)
    in_options = {w for option in prompt.options for w in words(option)}
    picks: list[int] = []
    used: set[str] = set()  # words of the pick being said
    for i, word in enumerate(said):
        index = next((n for n in (0, 1) if _matches(word, own[n])), None)
        if index is None and word in _NUMBERS and (word.isdigit() or word not in in_options):
            if not (word == "one" and i and said[i - 1] in _NOT_A_ONE):
                picks.append(_NUMBERS[word])
                used = set()
            continue
        if index is None:
            if word not in _SMALL:
                used = set()
            continue
        stem = _stem(word)
        if not used or picks[-1] != index or stem in used:
            picks.append(index)
            used = set()
        used.add(stem)
    return [prompt.options[n] for n in picks]
