"""The picture cards players get in iMessage instead of blocks of text (CHE-76).

Every game that texts its players uses these, so they all look alike:

    prompt_card("Your secret word", "Mint", chip="Candy", foot="Have to go? ...")
    choice_card("Who's the Impostor?", [(1, "Ben"), (2, "Cy")], foot="Reply with ...")
    result_card("The group wins!", "Cy was the Impostor", facts=[...], scores={...})

Each returns a small JPEG. Send it with `ChertMessenger.send_card`, always with a
tidy text that says the same thing: the player gets that if the picture can't be
sent. `who` is the game's own mascot (`facetime.mascots.pick`). See docs/TEXTING.md.
Colours, typeface and mascots are the video tile's.
"""
import io
import math

import numpy as np
from PIL import Image, ImageColor, ImageDraw

from facetime.look import ACCENT, CENTRE, EDGE, IDLE, INK, PANEL, SCORE, SOFT, font
from facetime.mascot import FACES, Mascot, draw as draw_mascot
from facetime.mascots import MELLOW, Character

WIDTH = 1200  # drawn at this width...
SENT_WIDTH = 900  # ...and sent at this one: sharp on a phone, and about 50 KB
RAYS = ((ACCENT, 1.0), ("#6f97f8", 0.7))  # behind the mascot when someone wins
LEADER = (30, 50, 120)  # the row of whoever is in front


class CannotDraw(ValueError):
    """The card's typeface doesn't have these letters. Send the text instead."""


def ranked(scores: dict[str, int]) -> list[tuple[int, str, int]]:
    """(place, name, points), best first. Players level on points share a place."""
    order = sorted(scores.items(), key=lambda item: (-item[1], "".join(item[0].split()).casefold()))
    return [(1 + sum(points > p for points in scores.values()), name, p) for name, p in order]


def drawable(text: str) -> str:
    """`text` without emoji. CannotDraw if what is left can't be written in full."""
    kept = " ".join("".join(
        c for c in text if not (0x2190 <= ord(c) < 0x2E80 or 0xFE00 <= ord(c) < 0xFE10
                                or ord(c) == 0x200D or ord(c) >= 0x1F000)).split())
    if not kept or any(ord(c) >= 0x250 and not 0x2010 <= ord(c) <= 0x2026 for c in kept):
        raise CannotDraw("Some letters are not in the card's typeface.")
    return kept


# ---- the three cards -----------------------------------------------------------


def prompt_card(label: str, text: str, *, chip: str = "", foot: str = "",
                face: str = "wink", who: Character = MELLOW) -> bytes:
    """One thing to read: a secret word, a question. `text` is never cut short."""
    image = _stage(900)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((70, 300, WIDTH - 70, 800), 70, fill=PANEL)
    _mascot(image, 215, 150, face, who)
    _line(draw, WIDTH / 2, 425, label.upper(), 50, 940, ACCENT)
    lines = _wrapped(draw, drawable(text), 190, 940)
    size = min(_size(draw, line, 190 if len(lines) == 1 else 100, 940) for line in lines)
    for index, line in enumerate(lines):
        y = 565 + (index - (len(lines) - 1) / 2) * size * 1.05
        draw.text((WIDTH / 2, y), line, font=font(size), fill=INK, anchor="mm")
    if chip:
        chip = drawable(chip)
        size = _size(draw, chip, 46, 860)
        half = draw.textlength(chip, font=font(size)) / 2 + 44
        draw.rounded_rectangle((WIDTH / 2 - half, 690, WIDTH / 2 + half, 770), 40, fill=EDGE)
        draw.text((WIDTH / 2, 730), chip, font=font(size), fill=SOFT, anchor="mm")
    if foot:
        _line(draw, WIDTH / 2, 850, foot, 40, 1040, SOFT)
    return _jpeg(image)


def choice_card(title: str, options: list[tuple[int, str]], *, foot: str = "",
                face: str = "suspicious", who: Character = MELLOW) -> bytes:
    """A question with numbered answers, two to a row."""
    rows = math.ceil(len(options) / 2)
    image = _stage(480 + 180 * rows + (90 if foot else 40))
    draw = ImageDraw.Draw(image)
    _mascot(image, 200, 145, face, who)
    _line(draw, WIDTH / 2, 405, title, 92, 1040, INK)
    for index, (number, name) in enumerate(options):
        x, y = 70 + index % 2 * 545, 490 + index // 2 * 180
        draw.rounded_rectangle((x, y, x + 515, y + 150), 60, fill=PANEL)
        draw.ellipse((x + 28, y + 30, x + 118, y + 120), fill=ACCENT)
        draw.text((x + 73, y + 75), str(number), font=font(58), fill=PANEL, anchor="mm")
        _line(draw, x + 150, y + 75, name, 66, 335, INK, "lm")
    if foot:
        _line(draw, WIDTH / 2, image.height - 55, foot, 40, 1040, SOFT)
    return _jpeg(image)


def result_card(title: str, subtitle: str, *, facts: list[tuple[str, str]] = (),
                scores: dict[str, int] | None = None, scores_label: str = "Scores",
                face: str = "laughing", party: bool = True,
                who: Character = MELLOW) -> bytes:
    """How it ended: a headline, up to two labelled facts, and the scoreboard."""
    rows = ranked(scores or {})
    top = 680 + (190 if facts else 0)
    height = top + (70 + 100 * len(rows) if rows else 0) + 90
    image = _stage(height, rays=party)
    draw = ImageDraw.Draw(image)
    _mascot(image, 240, 165, face, who)
    draw.rounded_rectangle((60, 440, WIDTH - 60, height - 60), 70, fill=PANEL)
    _line(draw, WIDTH / 2, 525, title, 96, 980, INK)
    _line(draw, WIDTH / 2, 610, subtitle, 54, 980, ACCENT)
    for index, (label, value) in enumerate(facts[:2]):
        x, wide = (110 + 510 * index, 470) if len(facts) > 1 else (110, 980)
        draw.rounded_rectangle((x, 670, x + wide, 830), 40, fill=EDGE)
        _line(draw, x + wide / 2, 712, label.upper(), 32, wide - 50, SOFT if index == 0 else ACCENT)
        _line(draw, x + wide / 2, 774, value, 66, wide - 50, INK)
    if rows:
        _line(draw, WIDTH / 2, top + 10, scores_label.upper(), 34, 980, SOFT)
    for index, (place, name, points) in enumerate(rows):
        y = top + 90 + 100 * index
        if place == 1 and points:
            draw.rounded_rectangle((110, y - 46, WIDTH - 110, y + 46), 46, fill=LEADER)
        draw.text((170, y), str(place), font=font(48), fill=IDLE, anchor="mm")
        _line(draw, 235, y, name, 56, 640, INK, "lm")
        draw.text((WIDTH - 165, y), str(points), font=font(60), fill=SCORE, anchor="rm")
    return _jpeg(image)


# ---- drawing -------------------------------------------------------------------


def _stage(height: int, rays: bool = False) -> Image.Image:
    """The tile's blue background, with rays behind the mascot for a win."""
    ys, xs = np.mgrid[0:height, 0:WIDTH]
    across, down = xs - WIDTH / 2, ys - (250 if rays else height / 2)
    far = np.hypot(across / (WIDTH / 2), down / (height / 2))
    glow = np.clip(1 - far / 1.25, 0, 1)[..., None] ** 2
    edge, centre = np.array(ImageColor.getrgb(EDGE)), np.array(ImageColor.getrgb(CENTRE))
    image = Image.fromarray((edge + (centre - edge) * glow).astype(np.uint8))
    if rays:
        turns = (np.arctan2(down, across) / (2 * math.pi) + 0.02) * 16
        apart = np.abs(turns % 1 - 0.5) / 16 * 360  # degrees from the middle of a ray
        for index, (colour, strength) in enumerate(RAYS):
            edge = np.clip((7.5 - apart) / 0.15 + 0.5, 0, 1) * (np.floor(turns) % 2 == index)
            mask = Image.fromarray((edge * 255 * strength).astype(np.uint8))
            image.paste(ImageColor.getrgb(colour), (0, 0), mask)
    return image


def _mascot(image, y: float, radius: float, face: str, who: Character) -> None:
    picture, corner = draw_mascot(Mascot(WIDTH / 2, y, look=FACES[face][0], who=who), radius)
    image.paste(picture, corner, picture)


def _size(draw, text: str, size: int, width: float) -> int:
    """The largest type up to `size` in which `text` fits `width`."""
    while size > 16 and draw.textlength(text, font=font(size)) > width:
        size -= 2
    return size


def _line(draw, x, y, text: str, size: int, width: float, colour, anchor: str = "mm") -> None:
    text = drawable(text)
    draw.text((x, y), text, font=font(_size(draw, text, size, width)), fill=colour, anchor=anchor)


def _wrapped(draw, text: str, size: int, width: float) -> list[str]:
    """One line, or the two most even ones if that would make the type small."""
    words = text.split()
    if len(words) < 2 or _size(draw, text, size, width) >= 110:
        return [text]
    splits = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    return list(min(splits, key=lambda pair: max(draw.textlength(p, font=font(size)) for p in pair)))


def _jpeg(image: Image.Image) -> bytes:
    small = image.resize((SENT_WIDTH, round(image.height * SENT_WIDTH / WIDTH)), Image.LANCZOS)
    out = io.BytesIO()
    small.save(out, "JPEG", quality=88)
    return out.getvalue()
