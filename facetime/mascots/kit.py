"""What a mascot is made of, and the few shapes that make drawing one easy.

A mascot is only a body: colours and outlines. Her face, blinking, talking, icons,
countdown and party come from `facetime.mascot`, the same for all of them.

Lengths are in body radii, x to the right and y down, (0, 0) her middle. Keep
everything within REACH of the middle, or the countdown ring cuts through it.
"""
import math
from dataclasses import dataclass

from facetime.look import BLUSH, CENTRE, EDGE, IDLE, RAYS

REACH = 1.17
JESSICA = "cgSgspJ2msm6clMCkdW9"  # Mellow's voice, and anyone's without their own

Points = tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class Patch:
    """One flat shape in one colour. The shading is added for you."""
    colour: str
    points: Points


@dataclass(frozen=True, eq=False)
class Backdrop:
    """What is behind a mascot on the tile and on the cards her game texts. Names, scores and
    the winner are written on it in white and yellow, so keep it deep, and its pattern faint."""
    edge: str  # the colour at the edges
    centre: str  # a little lighter, in the middle
    light: str  # lighter still: every second ray when someone wins
    pattern: tuple[Patch, ...] = ()  # same lengths as the mascot; the tile is 6.4 by 3.6
    idle: str | None = None  # a dot for someone who isn't in yet; None is `light`


SKY = Backdrop(EDGE, CENTRE, RAYS[1], idle=IDLE)


@dataclass(frozen=True, eq=False)
class Character:
    """One mascot. Only `name`, `game`, `body`, `shade` and `edge` are needed."""
    name: str  # what she is called
    game: str  # the game she hosts, as `pick` is asked for it
    body: str  # her main colour, and the colour of the icons she turns into
    shade: str  # a darker body colour, for the soft shadow down her right side
    edge: Points | None = None  # her outline; None is the marshmallow's cylinder
    blush: str = BLUSH
    face: tuple[float, float, float] = (0.0, 0.0, 1.0)  # moved right, moved down, size
    marks: tuple[Patch, ...] = ()  # on her body, cut off at its edge
    painted: tuple[Patch, ...] = ()  # goes round with her face, under her eyes (glasses)
    behind: tuple[Patch, ...] = ()  # sticks out from behind her (tail, feelers)
    front: tuple[Patch, ...] = ()  # sits on top of her (hat, leaves)
    sway: float = 0.0  # how far what is behind her rocks, in degrees
    backdrop: Backdrop = SKY
    voice: str = JESSICA  # the ElevenLabs voice she speaks with
    volume: float = 0.0  # decibels added to it, so that all of them are equally loud


def oval(x: float, y: float, wide: float, tall: float | None = None, turn: float = 0.0) -> Points:
    """An oval round (x, y); `wide` and `tall` are half its width and height."""
    tall = wide if tall is None else tall
    cos, sin = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    spots = [(wide * math.cos(a), tall * math.sin(a))
             for a in (2 * math.pi * step / 48 for step in range(48))]
    return tuple((x + a * cos - b * sin, y + a * sin + b * cos) for a, b in spots)


def _curve(before, start, end, after):
    """Eight steps of a smooth curve from `start` to `end`."""
    for step in range(8):
        t = step / 8
        yield tuple(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t
                           + (3 * b - a - 3 * c + d) * t ** 3)
                    for a, b, c, d in zip(before, start, end, after))


def smooth(*points: tuple[float, float]) -> Points:
    """A closed, rounded shape through these points, given in order round it."""
    count = len(points)
    return tuple(spot for i in range(count) for spot in _curve(
        points[i - 1], points[i], points[(i + 1) % count], points[(i + 2) % count]))


def mirrored(*right: tuple[float, float]) -> Points:
    """A rounded shape, the same on both sides, from the points down its right side.
    Points with x = 0 are its top and bottom."""
    return smooth(*right, *((-x, y) for x, y in reversed(right) if x))


def flipped(points: Points) -> Points:
    """The same shape on the other side."""
    return tuple((-x, y) for x, y in points)


def strewn(*parts: Patch, apart: float = 0.9) -> tuple[Patch, ...]:
    """These patches, drawn round (0, 0), repeated all over, each a bit different. They go on
    above and below the tile: a card by text is taller."""
    out = []
    for row in range(-6, 7):
        for column in range(-5, 6):
            x, y = (column + row % 2 / 2) * apart, row * apart * 0.8
            turn = math.radians((column * 37 + row * 53) % 50 - 25)
            size = 0.8 + 0.2 * ((column + 2 * row) % 3)
            cos, sin = math.cos(turn) * size, math.sin(turn) * size
            out += [Patch(part.colour, tuple((x + a * cos - b * sin, y + a * sin + b * cos)
                                             for a, b in part.points)) for part in parts]
    return tuple(out)


def line(thick: float, *points: tuple[float, float], tip: float | None = None) -> Points:
    """A rounded line through these points, `thick` wide, narrowing to `tip` at its end."""
    tip = thick if tip is None else tip
    path = [spot for i in range(len(points) - 1) for spot in _curve(
        points[max(0, i - 1)], points[i], points[i + 1], points[min(len(points) - 1, i + 2)])]
    path.append(points[-1])
    left, right, ends = [], [], []
    for index, (x, y) in enumerate(path):
        (ax, ay), (bx, by) = path[max(0, index - 1)], path[min(len(path) - 1, index + 1)]
        far = math.hypot(bx - ax, by - ay) or 1.0
        half = (thick + (tip - thick) * index / (len(path) - 1)) / 2
        nx, ny = -(by - ay) / far * half, (bx - ax) / far * half
        left.append((x + nx, y + ny))
        right.append((x - nx, y - ny))
        ends.append((math.atan2(ny, nx), half))
    (x, y), (turn, half) = path[-1], ends[-1]
    cap = [(x + half * math.cos(turn - math.pi * s / 8), y + half * math.sin(turn - math.pi * s / 8))
           for s in range(1, 8)]
    (x, y), (turn, half) = path[0], ends[0]
    start = [(x + half * math.cos(turn + math.pi - math.pi * s / 8),
              y + half * math.sin(turn + math.pi - math.pi * s / 8)) for s in range(1, 8)]
    return tuple(left + cap + right[::-1] + start)
