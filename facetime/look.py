"""The look of the host's tile: its colours and its one typeface.

Everything drawn on the tile (`facetime.visualizer`) and the winner card
(`facetime.camera`) takes its colours and font from here, so a new look is a
change to this file only.
"""
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

# "Sky": a bright blue stage, an orange mascot, white type.
EDGE, CENTRE = "#1f55e0", "#3f76f5"  # background: deeper at the edges, lighter in the middle
BODY, SHINE, FACE = "#ff7a1a", "#ffa35c", "#0d1a4d"  # the mascot, its highlight, its eyes and mouth
SHADE, BLUSH, TONGUE, GLINT = "#e9650a", "#ff5a4d", "#ff6f86", "#ffffff"  # under its chin; cheeks
SHADOW = "#1a48c4"  # the soft patch under the floating mascot
SPARK = "#fff3b8"  # sparkles when it is pleased
PANEL = (13, 26, 77)  # the name card
USED = "#7577b8"  # the part of the countdown ring that has run out
IDLE = "#7ea3fa"  # a dot for someone who has not joined or replied yet
INK = "#ffffff"  # main type: names, the countdown, the winner
ACCENT = "#ffd166"  # labels, and who the Impostor was
SOFT = "#e3ecff"  # the two words; "vote tied"
SCORE = "#b9ffd9"  # the scores

# Fredoka (SIL Open Font License, see fonts/OFL.txt). It ships with the code so
# the tile looks the same on every machine.
FONT_FILE = Path(__file__).parent / "fonts" / "Fredoka.ttf"
WEIGHT = 600


@lru_cache(maxsize=256)
def font(size: int):
    """The tile's typeface at `size` pixels. Falls back to Pillow's built-in
    font if the file is missing: plain type beats no tile."""
    size = max(1, int(size))
    try:
        face = ImageFont.truetype(str(FONT_FILE), size)
    except OSError:
        return ImageFont.load_default(size)
    try:
        face.set_variation_by_axes([WEIGHT, 100])  # weight, width
    except OSError:
        pass
    return face
