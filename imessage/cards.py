"""The picture cards players get in iMessage instead of blocks of text (CHE-76).

Every game that texts its players uses these, so they all look alike:

    prompt_card("Your secret word", "Mint", chip="Candy", foot="Have to go? ...")
    choice_card("Who's the Impostor?", [(1, "Ben"), (2, "Cy")], foot="Reply with ...")
    photo_card("Kiss, marry, kill?", [(1, "Cher", path), ...], foot="Reply ...")
    result_card("The group wins!", "Cy was the Impostor", facts=[...], scores={...})

Each returns a small JPEG. Send it with `ChertMessenger.send_card`, always with a
tidy text that says the same thing: the player gets that if the picture can't be
sent. `who` is the mascot on the call (`facetime.mascots.pick`): the card has her on it,
her background behind it and its colours inside. See docs/TEXTING.md. Colours, typeface
and mascots are the video tile's.
"""
import io
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageOps

from facetime.look import ACCENT, INK, PANEL, SCORE, SOFT, font
from facetime.mascot import FACES, Mascot, draw as draw_mascot, scenery
from facetime.mascots import MELLOW, Character
from facetime.motion import mix

WIDTH = 1200  # drawn at this width...
SENT_WIDTH = 900  # ...and sent at this one: sharp on a phone, and about 50 KB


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


# ---- the cards -----------------------------------------------------------------


def prompt_card(label: str, text: str, *, chip: str = "", foot: str = "",
                face: str = "wink", who: Character = MELLOW) -> bytes:
    """One thing to read: a secret word, a question. `text` is never cut short."""
    image = _stage(who, 900)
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
        draw.rounded_rectangle((WIDTH / 2 - half, 690, WIDTH / 2 + half, 770), 40, fill=who.backdrop.edge)
        draw.text((WIDTH / 2, 730), chip, font=font(size), fill=SOFT, anchor="mm")
    if foot:
        _line(draw, WIDTH / 2, 850, foot, 40, 1040, SOFT)
    return _jpeg(image)


def choice_card(title: str, options: list[tuple[int, str]], *, foot: str = "",
                face: str = "suspicious", who: Character = MELLOW) -> bytes:
    """A question with numbered answers, two to a row."""
    rows = math.ceil(len(options) / 2)
    image = _stage(who, 480 + 180 * rows + (90 if foot else 40))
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


def photo_card(title: str, options: list[tuple[int, str, Path | None]], *, foot: str = "",
               face: str = "smug", who: Character = MELLOW) -> bytes:
    """A question with three numbered answers, each a person: (number, name, their photo)."""
    image = _stage(who, 1130)
    draw = ImageDraw.Draw(image)
    _mascot(image, 200, 145, face, who)
    _line(draw, WIDTH / 2, 405, title, 92, 1040, INK)
    for index, (number, name, photo) in enumerate(options):
        x = 60 + index * 370
        draw.rounded_rectangle((x, 480, x + 340, 1020), 50, fill=PANEL)
        _photo(image, (x, 480, x + 340, 905), photo, 50, who)
        draw.ellipse((x + 18, 498, x + 102, 582), fill=ACCENT)
        draw.text((x + 60, 540), str(number), font=font(54), fill=PANEL, anchor="mm")
        _name(draw, x + 170, 962, name, 52, 310)
    if foot:
        _line(draw, WIDTH / 2, 1078, foot, 40, 1040, SOFT)
    return _jpeg(image)


def photo_result_card(title: str, subtitle: str, note: str,
                      rows: list[list[tuple[str, Path | None, list[tuple[str, str]]]]], *,
                      face: str = "laughing", party: bool = True,
                      who: Character = MELLOW) -> bytes:
    """How it ended, then a row of three people for each round: (name, their photo, what
    players did with them: [("Kiss", "Ana, Ben")])."""
    top = 720 if note else 660
    tall = [300 + 46 * max(len(told) for _, _, told in row) for row in rows]
    image = _stage(who, top + sum(tall) + 70, rays=party)
    draw = ImageDraw.Draw(image)
    _mascot(image, 240, 165, face, who)
    draw.rounded_rectangle((60, 440, WIDTH - 60, image.height - 50), 70, fill=PANEL)
    _line(draw, WIDTH / 2, 525, title, 96, 980, INK)
    _line(draw, WIDTH / 2, 610, subtitle, 54, 980, ACCENT)
    if note:
        _line(draw, WIDTH / 2, 672, note, 40, 980, SOFT)
    y = top
    for row, height in zip(rows, tall):
        for index, (name, photo, told) in enumerate(row):
            middle = 253 + index * 347
            _photo(image, (middle - 100, y, middle + 100, y + 200), photo, 100, who)
            _line(draw, middle, y + 232, name, 38, 325, INK)
            for line, (action, names) in enumerate(told):
                text, at = f"{action}  {names}", y + 280 + 46 * line
                size = _size(draw, drawable(text), 34, 325)
                left = middle - draw.textlength(drawable(text), font=font(size)) / 2
                draw.text((left, at), action, font=font(size), fill=ACCENT, anchor="lm")
                draw.text((left + draw.textlength(f"{action} ", font=font(size)), at),
                          drawable(names), font=font(size), fill=SOFT, anchor="lm")
        y += height
    return _jpeg(image)


def result_card(title: str, subtitle: str, *, facts: list[tuple[str, str]] = (),
                scores: dict[str, int] | None = None, scores_label: str = "Scores",
                face: str = "laughing", party: bool = True,
                who: Character = MELLOW) -> bytes:
    """How it ended: a headline, up to two labelled facts, and the scoreboard."""
    rows = ranked(scores or {})
    top = 680 + (190 if facts else 0)
    height = top + (70 + 100 * len(rows) if rows else 0) + 90
    image = _stage(who, height, rays=party)
    draw = ImageDraw.Draw(image)
    _mascot(image, 240, 165, face, who)
    draw.rounded_rectangle((60, 440, WIDTH - 60, height - 60), 70, fill=PANEL)
    _line(draw, WIDTH / 2, 525, title, 96, 980, INK)
    _line(draw, WIDTH / 2, 610, subtitle, 54, 980, ACCENT)
    for index, (label, value) in enumerate(facts[:2]):
        x, wide = (110 + 510 * index, 470) if len(facts) > 1 else (110, 980)
        draw.rounded_rectangle((x, 670, x + wide, 830), 40, fill=who.backdrop.edge)
        _line(draw, x + wide / 2, 712, label.upper(), 32, wide - 50, SOFT if index == 0 else ACCENT)
        _line(draw, x + wide / 2, 774, value, 66, wide - 50, INK)
    if rows:
        _line(draw, WIDTH / 2, top + 10, scores_label.upper(), 34, 980, SOFT)
    for index, (place, name, points) in enumerate(rows):
        y = top + 90 + 100 * index
        if place == 1 and points:
            draw.rounded_rectangle((110, y - 46, WIDTH - 110, y + 46), 46, fill=_leader(who))
        draw.text((170, y), str(place), font=font(48), fill=who.backdrop.idle or who.backdrop.light, anchor="mm")
        _line(draw, 235, y, name, 56, 640, INK, "lm")
        draw.text((WIDTH - 165, y), str(points), font=font(60), fill=SCORE, anchor="rm")
    return _jpeg(image)


# ---- drawing -------------------------------------------------------------------


def _stage(who: Character, height: int, rays: bool = False) -> Image.Image:
    """`who`'s background from the tile, with rays behind her for a win."""
    behind = who.backdrop
    ys, xs = np.mgrid[0:height, 0:WIDTH]
    across, down = xs - WIDTH / 2, ys - (250 if rays else height / 2)
    far = np.hypot(across / (WIDTH / 2), down / (height / 2))
    glow = np.clip(1 - far / 1.25, 0, 1)[..., None] ** 2
    edge, centre = (np.array(ImageColor.getrgb(colour)) for colour in (behind.edge, behind.centre))
    image = Image.fromarray((edge + (centre - edge) * glow).astype(np.uint8))
    if behind.pattern:
        # As high as the tile (3.6) on most cards. A tall one shows more of a pattern that goes on
        # further than that, and a larger one of a picture that doesn't.
        reach = max(y for patch in behind.pattern for _, y in patch.points)
        radius = max(min(height, 1130) / 3.6, height / 2 / reach)
        image = scenery(image, who, WIDTH / 2, height / 2, radius)
    if rays:
        turns = (np.arctan2(down, across) / (2 * math.pi) + 0.02) * 16
        apart = np.abs(turns % 1 - 0.5) / 16 * 360  # degrees from the middle of a ray
        for index, (colour, strength) in enumerate(((ACCENT, 1.0), (behind.light, 0.7))):
            edge = np.clip((7.5 - apart) / 0.15 + 0.5, 0, 1) * (np.floor(turns) % 2 == index)
            mask = Image.fromarray((edge * 255 * strength).astype(np.uint8))
            image.paste(ImageColor.getrgb(colour), (0, 0), mask)
    return image


def _leader(who: Character) -> tuple[int, ...]:
    """The row of whoever is in front: the panel, with some of her background in it."""
    return tuple(round(mix(a, b, 0.25)) for a, b in zip(PANEL, ImageColor.getrgb(who.backdrop.centre)))


def _mascot(image, y: float, radius: float, face: str, who: Character) -> None:
    picture, corner = draw_mascot(Mascot(WIDTH / 2, y, look=FACES[face][0], who=who), radius)
    image.paste(picture, corner, picture)


def _photo(image, box, path: Path | None, corner: int, who: Character) -> None:
    """A photo filling `box`. Without one, a plain shape."""
    left, top, right, bottom = box
    size = (right - left, bottom - top)
    if path is None:
        ImageDraw.Draw(image).rounded_rectangle(box, corner, fill=who.backdrop.edge)
        return
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), corner, fill=255)
    with Image.open(path) as picture:
        image.paste(ImageOps.fit(picture.convert("RGB"), size, Image.LANCZOS,
                                 centering=(0.5, 0.38)), (left, top), mask)


def _name(draw, x, y, text: str, size: int, width: float) -> None:
    """A person's name in the middle of (x, y): on two lines if one would make it small."""
    text = drawable(text)
    words, fits = text.split(), _size(draw, text, size, width)
    lines = [text]
    if len(words) > 1 and fits < size * 0.8:
        lines = list(min(((" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))),
                         key=lambda pair: max(draw.textlength(p, font=font(size)) for p in pair)))
        fits = min(_size(draw, line, round(size * 0.85), width) for line in lines)
    for index, line in enumerate(lines):
        draw.text((x, y + (index - (len(lines) - 1) / 2) * fits * 1.05), line, font=font(fits),
                  fill=INK, anchor="mm")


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
