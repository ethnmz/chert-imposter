"""Read a spoken or texted answer: its number, or its name (CHE-67).

Plain code. Speech-to-text writes "Two.", "number 2", "the second one", "I think it's
Beyonce" or "Billy Eilish", and all of them count. Anything unclear, like two options in
one breath, is None, and the host asks again rather than mark it wrong.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from difflib import SequenceMatcher

_NUMBERS = {"1": 1, "one": 1, "first": 1, "2": 2, "two": 2, "second": 2, "3": 3, "three": 3,
            "third": 3, "4": 4, "four": 4, "fourth": 4, "last": 4}
_ORDINALS = {"first", "second", "third", "fourth", "last"}
# What speech-to-text can make of a number said on its own.
_SOUNDS_LIKE = {"won": 1, "to": 2, "too": 2, "tree": 3, "free": 3, "for": 4, "fore": 4}
# Said around an answer without being part of one.
_FILLER = set("""a an the i id i'm im is it its it's that thats be my me we us you
    think say said guess guessing going go gonna with pick choose choosing want lets let
    answer option number choice final um uh er hmm hm ah oh okay ok so well like maybe
    probably definitely just please yeah yes sure gotta gotta must has have to lock in""".split())
_PASS = {"pass", "skip", "no idea", "no clue", "idk", "dunno", "i dunno", "i dont know",
         "dont know", "i have no idea", "i have no clue", "not sure", "im not sure",
         "next", "i give up", "i pass", "ill pass", "skip it", "beats me", "not a clue",
         "i really dont know", "i dont know this one"}
# Said all the time without meaning an option: "good question" is not "A good book".
_SMALL_TALK = {"amazing", "big", "game", "good", "great", "light", "long", "love", "time", "who"}
_NOT = {"not", "isnt", "aint", "never", "neither"}
CLOSE, CLEARLY = 0.8, 0.12  # how alike a misspelling must be, and how much more than the next


def plain(text: str) -> list[str]:
    """Lower-case words without accents or punctuation: "Beyoncé's" -> ["beyonces"]."""
    folded = unicodedata.normalize("NFKD", text.replace("\u2019", "'").casefold())
    kept = "".join(c for c in folded if not unicodedata.combining(c)).replace("'", "")
    return re.findall(r"[a-z0-9]+", kept)


def _name(option: str) -> list[str]:
    """An option's words, without a leading "the" or "a"."""
    words = plain(option)
    return words[1:] if len(words) > 1 and words[0] in {"the", "a", "an"} else words


def is_number(option: str) -> bool:
    """An option like "Two" or "4" could be mixed up with the numbers on the card."""
    return " ".join(_name(option)) in _NUMBERS


def is_pass(text: str) -> bool:
    """They don't know, and said so outright."""
    words = [w for w in plain(text) if w not in {"um", "uh", "hmm", "oh", "well", "honestly"}]
    return " ".join(words) in _PASS


def read_answer(text: str, options: Sequence[str]) -> int | None:
    """The number (1 for the first) of the option meant. None if it isn't clear."""
    words = plain(text)
    if not words:
        return None
    said = f" {' '.join(words)} "
    run_together = "".join(words)

    # 1. Whole names. The longest ones first, so a name inside another doesn't count twice.
    named = set()
    for number, option in sorted(enumerate(options, 1), key=lambda item: -len(item[1])):
        name = " ".join(_name(option))
        if f" {name} " in said:
            named.add(number)
            said = said.replace(f" {name} ", " | ")
        elif len(name) > 4 and "".join(_name(option)) == run_together:  # "clown fish"
            named.add(number)
            said = " | "
    rest = [w for w in said.split() if w != "|"]
    if _NOT & set(rest) and " ".join(rest[:3]) not in _PASS and " ".join(rest[:2]) not in _PASS:
        return None  # "not Titanic"
    if named:
        return named.pop() if len(named) == 1 else None

    # 2. A number, if nothing else of note was said.
    if len(words) == 1 and words[0] in _SOUNDS_LIKE:
        return _in(_SOUNDS_LIKE[words[0]], options)
    numbers, other = set(), []
    for before, word in zip(["", *rest], rest):
        if word == "one" and before in _ORDINALS:
            continue  # "the second one"
        if (before, word) in {("a", "second"), ("my", "first")}:
            other.append(word)  # "just a second", "my first guess"
            continue
        if word in _NUMBERS and not (word == "one" and before in {"this", "that", "which"}):
            numbers.add(_NUMBERS[word])
        elif word not in _FILLER:
            other.append(word)
    if numbers and not other:
        return _in(numbers.pop(), options) if len(numbers) == 1 else None

    # 3. Part of a name that only one option has: "Swift".
    hits = set()
    for word in other:
        owners = {n for n, option in enumerate(options, 1) if word in _name(option)}
        if len(owners) == 1 and len(word) > 2 and word not in _SMALL_TALK:
            hits |= owners
    if hits:
        return hits.pop() if len(hits) == 1 else None

    # 4. Spelled differently: "Billy Eilish", "Muffasa".
    heard = "".join(other)
    if len(heard) < 4:
        return None
    alike = sorted(((SequenceMatcher(None, heard, "".join(_name(option))).ratio(), n)
                    for n, option in enumerate(options, 1)), reverse=True)
    best, number = alike[0]
    if best < CLOSE or best - alike[1][0] < CLEARLY:
        return None
    if len(heard) == 4 and heard[0] != "".join(_name(options[number - 1]))[0]:
        return None  # too short to tell: "nice" is not "Ice", nor "turn" "Saturn"
    return number


def _in(number: int, options: Sequence[str]) -> int | None:
    return number if number <= len(options) else None
