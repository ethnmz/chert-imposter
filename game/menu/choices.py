"""Hears which game a group wants, in what they say or text (CHE-77).

They talk it over in front of the host, so a pick has to be a whole sentence: "Let's play
Impostor." counts, "Impostor was so good last time" doesn't. So does "go back", which
returns to the menu from a game.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from game.menu.machine import Listing

_NUMBERS = ({"1": 0, "one": 0, "first": 0, "2": 1, "two": 1, "second": 1, "3": 2, "three": 2,
             "third": 2, "4": 3, "four": 3, "fourth": 3, "5": 4, "five": 4, "fifth": 4})
_FILLER = re.compile(r"\b(?:okay|ok|alright|all right|um+|uh+|so|now|please|guys|everyone|haha|"
                     r"yeah|yes|no|oh|maybe|hey|then)\b")
_LEAD = (r"(?:(?:let's|let us|can we|could we|we should|we could|should we|i want to|i wanna|"
         r"we want to|we wanna|i'd like to|we'd like to|i say|i vote|we vote|how about|"
         r"what about|i want|we want|we'll|i'll) )?"
         r"(?:(?:play|do|try|go with|go for|pick|choose|start|have|for) )?")
_THE = r"(?:the |a )?(?:game of )?(?:(?:(?:game |pack )?(?:number|option)|game|pack) )?"
_PICK = re.compile(rf"{_LEAD}{_THE}(?P<first>game\d+|WORD)(?: (?:one|game|pack|again|instead|first))?"
                   .replace("WORD", "|".join(_NUMBERS))
                   + r"(?: (?:or|and) (?:the )?(?P<second>game\d+))?")
_DONE = re.compile(r"(?:i think )?(?:we're|we are|were) (?:all )?(?:done|finished|good)|"
                   r"(?:that's it|that's all)(?: for (?:today|tonight))?|(?:good)?bye|done|"
                   r"nothing")
_BACK = re.compile(r"(?:(?:let's|can we|could we) )?(?:please )?(?:go )?back(?: to)?(?: the)?(?: main)? menu|"
                   r"(?:(?:let's|can we|could we) )?go back|(?:the )?(?:main )?menu|(?:that's the )?wrong game|"
                   r"(?:(?:let's|can we|could we) )?(?:play |pick |choose )?a different game")


def _sentences(text: str | None) -> list[str]:
    plain = (text or "").replace("\u2019", "'").casefold()
    return [" ".join(re.findall(r"[a-z0-9']+", _FILLER.sub(" ", part)))
            for part in re.split(r"[.!?;,\n]+", plain)]


def read_choice(text: str | None, games: Sequence[Listing]) -> tuple[Listing, ...] | str | None:
    """The games asked for, in the order of the menu: one, or several if they disagree.
    "done" if they have had enough. None for anything else.

    A number is the one beside the game in `games`, as shown."""
    plain = (text or "").replace("\u2019", "'").casefold()
    for index, game in enumerate(games):  # before the commas in a name split it up
        plain = re.sub(rf"\b(?:{game.heard})\b", f" game{index} ", plain)
    found, done = set(), False
    for sentence in _sentences(plain):
        sentence = re.sub(r"\b(\w+)(?: \1\b)+", r"\1", sentence)  # "Impostor Impostor"
        if _DONE.fullmatch(sentence):
            done = True
        elif said := _PICK.fullmatch(sentence):
            for name in filter(None, said.group("first", "second")):
                number = int(name[4:]) if name.startswith("game") else _NUMBERS[name]
                if number < len(games):
                    found.add(number)
    if found:
        return tuple(games[number] for number in sorted(found))
    return "done" if done else None


def wants_menu(text: str | None) -> bool:
    """True for "go back", "back to the menu" or "wrong game", on its own."""
    return any(_BACK.fullmatch(sentence) for sentence in _sentences(text))
