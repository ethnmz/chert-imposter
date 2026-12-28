"""How the host says each line: a stage direction for the voice model.

ElevenLabs' v4 models act on a direction in square brackets at the start of a
line, "[excited] Hey everyone!", and don't read it out. The script stays plain
text (`game.script`); the direction is added only on the way to the voice, in
`VoiceCall.say`. No direction depends on who the Impostor is before the reveal.
"""
import re

DEFAULT = "playful, upbeat"

# The first pattern found in the line wins.
DIRECTIONS = [(re.compile(pattern), direction) for pattern, direction in (
    (r"The Impostor was\.\.\.$", "suspenseful, hushed"),
    (r"^[^.!?]{1,32}!$", "shouting, thrilled"),  # the name, on its own, in the reveal
    (r"[Ww]ins!", "thrilled, fast-paced"),
    (r"^Hey everyone", "excited, fast-paced"),
    (r"^Great, I've got", "delighted, fast-paced"),
    (r"^(One of you is the Impostor|Here's how Impostor works)", "mischievous, playful"),
    (r"(^Sorry|^I couldn't|^I can't|^I didn't catch|having trouble hearing)", "friendly, light"),
    (r"(Go!$|seconds left\.$|^Time's up)", "excited, fast-paced"),
    (r"^(All the votes are in|Clues are in|That was the last round|Time to find)", "suspenseful"),
    (r"who's the Impostor\?$", "teasing, suspicious"),
    (r"\?$", "teasing, curious"),
    (r"^Scores:", "cheerful, fast-paced"),
    (r"^That's a wrap", "cheerful, fast-paced"),
)]


def takes_directions(model: str) -> bool:
    return model.startswith("eleven_v4")


def direct(text: str) -> str:
    """`text` with its direction in front. Brackets already in it (a texted clue
    read back, say) are dropped, so a player can't direct the host."""
    text = re.sub(r"[\[\]]", "", text).strip()
    if not text:
        return text
    direction = next((d for pattern, d in DIRECTIONS if pattern.search(text)), DEFAULT)
    return f"[{direction}] {text}"
