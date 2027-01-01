"""The look of the host's tile: its colours and its one typeface.

Everything drawn on the tile (`facetime.visualizer`) and the winner card
(`facetime.camera`) takes its colours and font from here, so a new look is a
change to this file only.
"""
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

# "Sky": a bright blue stage, a cream mascot, white type.
# Mellow's background, deeper at the edges and lighter in the middle. The other mascots
# have their own, in their files (`facetime.mascots`).
EDGE, CENTRE = "#1f55e0", "#3f76f5"
BODY, FACE, BLUSH = "#fff1dc", "#0d1a4d", "#ffb3a7"  # the mascot, its eyes and mouth, its cheeks
# When someone wins: the rays that turn behind it (every second one is a lighter
# background colour), and the sparkles round it.
RAYS = ("#ffd166", "#6f97f8")
SPARKLES = ("#ffffff", "#ffd166", "#b9ffd9")
LID, SHADE, FOLD = "#fffaf1", "#eccba6", "#e6c39c"  # its flat top, its soft shading, the edge between
PANEL = (13, 26, 77)  # the name card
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
