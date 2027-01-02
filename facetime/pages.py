"""A page of text that fills the host's tile, with no mascot on it (CHE-74).

    Scene(page=Page("Would you rather", ("Fight one goose", "Fight one bear"), 'Say "next"'))

`facetime.visualizer` shows it. Everything is inside the middle square, because FaceTime
cuts the sides off in a group call.
"""
from dataclasses import dataclass

from PIL import Image, ImageDraw

from facetime.look import ACCENT, CENTRE, INK, PANEL, SOFT, font as type_at

EDGE = 30  # from the side of the square to a panel
LARGEST, SMALLEST = 50, 26
MOST, LESS = CENTRE, "#2a3a78"  # the bar of the option most people pick, and of the other


@dataclass(frozen=True)
class Page:
    title: str
    options: tuple[str, ...] = ()  # none, or two with an "or" between them
    foot: str = ""
    rows: tuple[tuple[str, str, str], ...] = ()  # a list instead: (number, name, a note)
    shares: tuple[int, ...] = ()  # the percentage of each option, as a bar behind it


def wrapped(draw, text: str, size: int, width: int) -> list[str]:
    lines = [""]
    for word in text.split():
        longer = f"{lines[-1]} {word}".strip()
        if lines[-1] and draw.textlength(longer, font=type_at(size)) > width:
            lines.append(word)
        else:
            lines[-1] = longer
    return lines


def evened(draw, text: str, size: int, width: int) -> list[str]:
    """`text` on as few lines as fit, all about as long: no word left alone at the end."""
    lines = wrapped(draw, text, size, width)
    for narrower in range(width - 10, width // 3, -10):
        tighter = wrapped(draw, text, size, narrower)
        if len(tighter) > len(lines):
            break
        lines = tighter
    return lines


def fitted(draw, text: str, width: int, height: int, largest: int = LARGEST):
    """(size, lines): the largest type in which all of `text` fits. Never cut short."""
    for size in range(largest, SMALLEST - 1, -2):
        lines = wrapped(draw, text, size, width)
        if len(lines) * size * 1.15 <= height and all(
                draw.textlength(line, font=type_at(size)) <= width for line in lines):
            return size, lines
    return SMALLEST, wrapped(draw, text, SMALLEST, width)


def draw_page(image: Image.Image, page: Page, grown: float = 1.0) -> Image.Image:
    """`page` on `image`, the tile's background. `grown`: how far the bars have come, 0 to 1."""
    draw = ImageDraw.Draw(image)
    middle, side = image.width / 2, image.height
    width = side - 2 * EDGE

    def write(text, y, box, largest, colour):
        size = fitted(draw, text, *box, largest)[0]
        lines = evened(draw, text, size, box[0])
        for index, line in enumerate(lines):
            draw.text((middle, y + (index - (len(lines) - 1) / 2) * size * 1.15), line,
                      font=type_at(size), fill=colour, anchor="mm")

    if page.rows:
        _draw_rows(draw, page.rows, middle - width / 2, width)
        write(page.title, 50, (width, 60), 40, ACCENT)
    elif not page.options:
        write(page.title, side / 2, (width, 300), 84, INK)
    else:
        write(page.title, 50, (width, 60), 50, ACCENT)
        room = (width - 50, 84 if page.shares else 128)
        size = min(fitted(draw, option, *room)[0] for option in page.options)  # both alike
        for index, (option, top) in enumerate(zip(page.options, (92, 290))):
            box = (round(middle - width / 2), top, round(middle + width / 2), top + 176)
            draw.rounded_rectangle(box, 40, fill=PANEL)
            if not page.shares:
                write(option, top + 88, room, size, INK)
                continue
            share, most = page.shares[index], page.shares[index] == max(page.shares)
            _bar(image, box, share / 100 * grown, MOST if most else LESS)
            # Clear of the "or": below it in the second panel, above it in the first.
            words, number = (top + 54, top + 124) if index == 0 else (top + 66, top + 138)
            write(option, words, room, size, INK)
            draw.text((middle, number), f"{round(share * grown)}%", font=type_at(54),
                      fill=ACCENT if most else SOFT, anchor="mm")
        draw.ellipse((middle - 32, 247, middle + 32, 311), fill=ACCENT)
        draw.text((middle, 278), "or", font=type_at(34), fill=PANEL, anchor="mm")
    if page.foot:
        write(page.foot, 503, (width, 40), 32, SOFT)
    return image


def _bar(image, box, share: float, colour: str) -> None:
    """The part of a panel, from its left, that `share` of people take up."""
    left, top, right, bottom = box
    size = right - left, bottom - top
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0], size[1]), 40, fill=255)
    mask.paste(0, (round(size[0] * share), 0, *size))
    image.paste(Image.new("RGB", size, colour), (left, top), mask)


def _draw_rows(draw, rows, left: float, width: int, top: int = 92, bottom: int = 466) -> None:
    """One panel a row: its number in a circle, its name, and the note below it."""
    gap = 12
    tall = min(116, (bottom - top - gap * (len(rows) - 1)) / len(rows))
    y = (top + bottom - tall * len(rows) - gap * (len(rows) - 1)) / 2
    room = int(width - tall - 24)
    largest = round(tall * (0.4 if any(note for _, _, note in rows) else 0.55))
    size = min(fitted(draw, name, room, tall * 0.7, largest)[0] for _, name, _ in rows)
    for number, name, note in rows:
        draw.rounded_rectangle((left, y, left + width, y + tall), tall * 0.3, fill=PANEL)
        centre, radius = (left + tall / 2, y + tall / 2), tall * 0.3
        draw.ellipse((centre[0] - radius, centre[1] - radius, centre[0] + radius,
                      centre[1] + radius), fill=ACCENT)
        draw.text(centre, number, font=type_at(round(tall * 0.38)), fill=PANEL, anchor="mm")
        draw.text((left + tall, y + tall * (0.35 if note else 0.5)), name, font=type_at(size), fill=INK, anchor="lm")
        if note:
            draw.text((left + tall, y + tall * 0.73), note, font=type_at(round(tall * 0.24)),
                      fill=SOFT, anchor="lm")
        y += tall + gap
