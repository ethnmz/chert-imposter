"""How the host says each line: a stage direction for the voice model.

ElevenLabs' v4 models act on a direction in square brackets at the start of a
line, "[excited] Hey everyone!", and don't read it out. The script stays plain
text (`game.script`); the direction is added only on the way to the voice, in
`VoiceCall.say`.

Every direction asks for energy (CHE-44). "Hushed", "suspenseful", "teasing" and
"mischievous" made this voice quieter, lower and flatter, close to a murmur, which
the Dec 27 playtest heard as seductive. Suspense comes from the drum roll instead.

No direction depends on who the Impostor is before the reveal.
"""
import re

DEFAULT = "playful, upbeat, sarcastic"

# The first pattern found in the line wins.
DIRECTIONS = [(re.compile(pattern), direction) for pattern, direction in (
    (r"The Impostor was\.\.\.$", "dramatic, loud, like a game show host"),
    (r"^[^.!?]{1,32}!$", "shouting, thrilled"),  # the name, on its own, in the reveal
    (r"[Ww]ins!", "thrilled, fast-paced"),
    (r"^Hey everyone", "excited, fast-paced"),
    (r"^Great, I've got", "delighted, fast-paced"),
    (r"^(One of you is the Impostor|Here's how Impostor works)", "excited, playful"),
    (r"(^Sorry|^I couldn't|^I can't|^I didn't catch|having trouble hearing)", "friendly, light"),
    (r"(Go!$|seconds left\.$|^Time's up)", "excited, fast-paced"),
    (r"^(All the votes are in|Clues are in|That was the last round|Time to find)",
     "dramatic, energetic"),
    (r"your clue\?$", "upbeat, quick"),
    (r"who's the Impostor\?$", "accusing, amused"),
    (r"\?$", "laughing, incredulous"),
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
