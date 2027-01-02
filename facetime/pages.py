"""A page of text that fills the host's tile, with no mascot on it (CHE-74).

    Scene(page=Page("Would you rather", ("Fight one goose", "Fight one bear"), 'Say "next"'))

`facetime.visualizer` shows it. Everything is inside the middle square, because FaceTime
cuts the sides off in a group call.
"""
from dataclasses import dataclass

from PIL import Image, ImageDraw

from facetime.look import ACCENT, INK, PANEL, SOFT, font as type_at

EDGE = 30  # from the side of the square to a panel
LARGEST, SMALLEST = 50, 26


@dataclass(frozen=True)
class Page:
    title: str
    options: tuple[str, ...] = ()  # none, or two with an "or" between them
    foot: str = ""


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


def draw_page(image: Image.Image, page: Page) -> Image.Image:
    """`page` on `image`, the tile's background."""
    draw = ImageDraw.Draw(image)
    middle, side = image.width / 2, image.height
    width = side - 2 * EDGE

    def write(text, y, box, largest, colour):
        size = fitted(draw, text, *box, largest)[0]
        lines = evened(draw, text, size, box[0])
        for index, line in enumerate(lines):
            draw.text((middle, y + (index - (len(lines) - 1) / 2) * size * 1.15), line,
                      font=type_at(size), fill=colour, anchor="mm")

    if not page.options:
        write(page.title, side / 2, (width, 300), 84, INK)
    else:
        write(page.title, 50, (width, 60), 50, ACCENT)
        room = (width - 50, 128)
        size = min(fitted(draw, option, *room)[0] for option in page.options)  # both alike
        for option, top in zip(page.options, (92, 290)):
            draw.rounded_rectangle((middle - width / 2, top, middle + width / 2, top + 176), 40,
                                   fill=PANEL)
            write(option, top + 88, room, size, INK)
        draw.ellipse((middle - 32, 247, middle + 32, 311), fill=ACCENT)
        draw.text((middle, 278), "or", font=type_at(34), fill=PANEL, anchor="mm")
    if page.foot:
        write(page.foot, 503, (width, 40), 32, SOFT)
    return image
