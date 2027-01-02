"""Hears "next", "play again", "go back" and "we're done" in what a group says or texts (CHE-74).

The group talks the whole time and the host hears all of it, so a command has to be a whole
sentence. "Okay, next one." moves on; "the guy next to me" doesn't.
"""

from __future__ import annotations

import re

from game.menu.choices import wants_menu
from game.would_you_rather.machine import Phase

_FILLER = re.compile(r"\b(okay|ok|alright|all right|um+|uh+|so|now|please|guys|everyone|haha)\b")
_LEAD = r"(?:let'?s |let us |can we |we can )?"
_NEXT = re.compile(
    rf"(?:{_LEAD}(?:go |do |see |hear |move on )?(?:to |on to |onto )?(?:the )?)?"
    r"next(?: (?:one|card|question|dilemma))?|"
    rf"{_LEAD}(?:move on|skip(?: (?:it|this|this one))?)")
_AGAIN = re.compile(rf"{_LEAD}(?:play |go )?again|(?:{_LEAD}(?:play |do )?)?(?:another|one more)"
                    r"(?: (?:one|game|round))?")
_DONE = re.compile(r"(?:i think )?(?:we're|we are|were) (?:all )?(?:done|finished)|"
                   r"(?:let'?s )?(?:end|stop|quit) the game")
_PACKS = re.compile(r"(?:go )?back to the packs|(?:let'?s |can we )?(?:pick |choose |try |change |play )?"
                    r"(?:(?:a )?(?:different|new)|another) pack|(?:let'?s )?change (?:the )?packs?")
# Too easy to say by accident in the middle of a discussion, so only as the answer to
# "Play again?", or in a text.
_YES = re.compile(r"yes|yeah|yep|yup|sure")
_STOP = re.compile(r"done|stop|no|nope|nah|no thanks|no thank you|we're good|bye")


def read_command(text: str | None, phase: Phase, *, typed: bool = False) -> str | None:
    """"next", "again", "back" (to the packs), "done", or None. The last command in `text` counts."""
    found = None
    for sentence in re.split(r"[.!?;,\n]+", (text or "").replace("\u2019", "'").casefold()):
        said = " ".join(re.findall(r"[a-z0-9']+", _FILLER.sub(" ", sentence)))
        said = re.sub(r"\b(\w+)(?: \1\b)+", r"\1", said)  # "next next next"
        asked = phase is Phase.AGAIN
        if _DONE.fullmatch(said) or (asked or typed) and _STOP.fullmatch(said):
            found = "done"
        elif _PACKS.fullmatch(said) or wants_menu(sentence):
            found = "back"
        elif asked and (_AGAIN.fullmatch(said) or _YES.fullmatch(said)):
            found = "again"
        elif not asked and _NEXT.fullmatch(said):
            found = "next"
    return found
