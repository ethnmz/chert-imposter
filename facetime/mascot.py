"""The mascot: a body with a simple face, and what it turns into.

This is what every mascot shares. The bodies are in `facetime.mascots`, one file
for each game's; without another, she is Mellow, the marshmallow.

She is a short, fat cylinder with a flat top, softly shaded, that hardly moves. All
her life is in her face: two eyes, a smile and a little blush that sit on her as if painted on a ball
inside her, so when she looks about they glide round it and thin out towards the
edge. At rest she looks straight at us. She blinks as she looks somewhere new.

To become an icon she does not melt. She turns her face away and shrinks into one
small part of it (the dot of a question mark), and the rest grows out from behind
that dot. Then she swells back and her face comes round from the far side.

Lengths here are in body radii (half her width is a little less than one), angles
in degrees; x is to the right, y down.
"""
import math
from dataclasses import dataclass, fields, replace
from functools import lru_cache

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter

from facetime.look import FACE, FOLD, INK, LID, RIBBONS, font as type_at
from facetime.mascots import MELLOW, Character
from facetime.motion import dice, ease, mix

SHARP = 3  # drawn this many times larger, then shrunk, for smooth edges
APART, EYES, MOUTH = 0.27, 0.02, 0.32  # half the gap between her eyes; how low each sits
CHEEKS = 0.28
LIP = 0.03  # half the thickness of the line of her mouth
BLINK_CLOSE, BLINK_SHUT, BLINK_OPEN = 0.08, 0.07, 0.15  # seconds
SWAY_PACE = 1.6  # how fast what is behind her rocks
AWAY = 165.0  # how far she turns for her face to be out of sight


# ---- where she looks, and how --------------------------------------------------

@dataclass(frozen=True)
class Look:
    """Which way she faces, and the shape of her eyes and mouth."""
    yaw: float = 0.0  # to the right
    pitch: float = 0.0  # down
    roll: float = 0.0  # clockwise
    tall: float = 0.34  # each eye's height and width
    wide: float = 0.215
    left: float = 1.0  # how open each eye is
    right: float = 1.0
    lean: float = 0.0  # the eyes tipped towards each other at the top
    arch: float = 0.0  # 1: both eyes bent into smiles
    smile: float = 0.1  # up at the corners or, below 0, down
    broad: float = 0.17  # half the mouth's width
    upper: float = 0.0  # how far the lips part, above and below the middle
    lower: float = 0.0


LOOKS = [field.name for field in fields(Look)]

REST_LOOK = Look()  # straight at us: how she is when nothing is going on
KEEN = Look(tall=0.41, wide=0.25, smile=0.08, broad=0.14)
WARY = Look(smile=0.0, broad=0.1, wide=0.24)
GLAD = Look(arch=1.0, smile=0.05, broad=0.18, lower=0.13)
SMUG = Look(wide=0.24, smile=0.07, broad=0.15)
LAUGH = replace(GLAD, broad=0.2, upper=0.02, lower=0.21)
WINK = Look(tall=0.36, wide=0.24, smile=0.1, broad=0.17)
FLAT = Look(wide=0.25, left=0.42, right=0.42, smile=-0.02, broad=0.12)
MUSING = Look(tall=0.38, wide=0.23, smile=0.02, broad=0.08)
NERVOUS = Look(tall=0.4, wide=0.27, smile=-0.03, broad=0.11, lean=9)
GASP = Look(tall=0.36, wide=0.3, smile=0.0, broad=0.055, upper=0.06, lower=0.07)

# What she does with each expression: she goes from one of these looks to another.
FACES = {
    "plain": (REST_LOOK, replace(REST_LOOK, yaw=-19, pitch=-2, roll=-3), REST_LOOK,
              replace(REST_LOOK, yaw=19, pitch=-2, roll=3), REST_LOOK,
              replace(REST_LOOK, pitch=-9, tall=0.38), REST_LOOK),
    "listening": (replace(KEEN, yaw=-6, pitch=-4, roll=3), replace(KEEN, yaw=6, pitch=-3, roll=-4)),
    "suspicious": (replace(WARY, yaw=-21, pitch=2, roll=4, left=0.5, right=0.85),
                   replace(WARY, yaw=21, pitch=2, roll=-4, left=0.85, right=0.5),
                   replace(WARY, pitch=5, left=0.45, right=0.45)),
    "happy": (GLAD, replace(GLAD, yaw=-9, pitch=-3, roll=6), replace(GLAD, yaw=9, pitch=-3, roll=-6)),
    "sad": (Look(-6, 9, -4, tall=0.31, lean=16, smile=-0.06, broad=0.13),
            Look(6, 10, 4, tall=0.28, lean=16, smile=-0.06, broad=0.13)),
    "surprised": (GASP, replace(GASP, yaw=-6, pitch=-3, roll=-4)),
    # Roasting someone: one eyebrow up, as it were.
    "smug": (replace(SMUG, yaw=-10, roll=5, left=0.55), replace(SMUG, yaw=10, roll=-5, right=0.55)),
    "laughing": (replace(LAUGH, pitch=-6, roll=-6), replace(LAUGH, pitch=2, roll=6)),
    "wink": (replace(WINK, yaw=4, pitch=3, roll=5, right=0.0),
             replace(WINK, yaw=-3, pitch=2, roll=7, right=0.0)),
    "unimpressed": (replace(FLAT, roll=5), replace(FLAT, yaw=-14, pitch=4, roll=5)),
    "thinking": (replace(MUSING, yaw=17, pitch=-15, roll=4), replace(MUSING, yaw=-15, pitch=-14, roll=-4)),
    "nervous": (replace(NERVOUS, yaw=-13), replace(NERVOUS, yaw=13), replace(NERVOUS, pitch=5)),
}
REST = {"plain": 1.9, "happy": 1.5, "suspicious": 1.3, "laughing": 1.3}  # seconds on each look; others 2.2


def look_for(face: str, moment: float) -> tuple[int, Look]:
    """The look for `face` at `moment` seconds, and a number that changes
    whenever she looks somewhere new."""
    looks = FACES.get(face, FACES["plain"])
    beat = REST.get(face, 2.2)
    slot = math.floor(moment / beat)
    # Uneven: now and then she keeps the look she has for another beat.
    while slot % len(looks) and dice(slot, 3.0) < 0.25:
        slot -= 1
    return slot, looks[slot % len(looks)]


def lids(since: float) -> float:
    """How open the eyes are this many seconds into a blink: 1 open, 0 shut."""
    if since < 0:
        return 1.0
    if since < BLINK_CLOSE:
        return 1.0 - ease(since / BLINK_CLOSE)
    return ease((since - BLINK_CLOSE - BLINK_SHUT) / BLINK_OPEN)


# ---- painted on her ---------------------------------------------------------------

class Ball:
    """Puts what is painted on the front of the ball where it is seen once the
    ball has turned."""

    def __init__(self, yaw: float, pitch: float, roll: float):
        self._turns = [(math.cos(math.radians(angle)), math.sin(math.radians(angle)))
                       for angle in (roll, pitch, yaw)]

    def spot(self, x: float, y: float) -> tuple[float, float, float]:
        """Where (x, y) on the front is now: across, down, and towards us."""
        z = math.sqrt(max(0.0, 1.0 - x * x - y * y))
        (rc, rs), (pc, ps), (yc, ys) = self._turns
        x, y = x * rc - y * rs, x * rs + y * rc
        y, z = y * pc + z * ps, z * pc - y * ps
        x, z = x * yc + z * ys, z * yc - x * ys
        return x, y, z

    def outline(self, points) -> list[tuple[float, float]] | None:
        """A painted shape as it is seen, cut off at the ball's edge. None if it
        is round the back."""
        spots = [self.spot(x, y) for x, y in points]
        if all(z <= 0.0 for _, _, z in spots):
            return None
        seen = []
        for x, y, z in spots:
            if z < 0.0:  # just over the edge: hold it at the edge
                far = math.hypot(x, y) or 1.0
                x, y = x / far, y / far
            seen.append((x, y))
        return seen


@lru_cache(maxsize=None)
def _unit_pill() -> tuple[tuple[float, float, float], ...]:
    """A pill's outline: (across, round the end, which end)."""
    return tuple((math.cos(math.radians(a)), math.sin(math.radians(a)), 1.0 if a < 180 else -1.0)
                 for a in range(0, 360, 12))


def eye(tall: float, wide: float, open_: float, arch: float, lean: float):
    """One eye's outline round (0, 0). Shut, it is a thin line; arched, a smile."""
    wide, thick = mix(wide, 0.36, arch), mix(max(0.055, tall * open_), 0.095, arch)
    wide += 0.05 * max(0.0, 1.0 - open_ * 2.0) * (1.0 - arch)
    end = min(wide, thick) / 2
    cos, sin = math.cos(math.radians(-lean)), math.sin(math.radians(-lean))
    points = []
    for across, along, _ in _unit_pill():
        x = across * end + math.copysign(wide / 2 - end, across)
        y = along * end + math.copysign(thick / 2 - end, along)
        points.append((x * cos - y * sin, x * sin + y * cos))
    return _smile(wide, arch, thick) if arch > 0.5 else points


def _smile(wide, arch, thick):
    """An eye shut in a smile: a bow, thick in the middle, round at the ends."""
    steps = [index / 8 for index in range(-8, 9)]
    top, under = [], []
    for step in steps:
        x = step * wide / 2
        y = -arch * 0.15 * (1.0 - step * step) + 0.05 * arch
        half = thick / 2 * math.sqrt(max(0.0, 1.0 - max(0.0, abs(step) - 0.7) ** 2 / 0.09))
        top.append((x, y - half))
        under.append((x, y + half))
    return top + under[::-1]


# ---- the outlines she can take -------------------------------------------

STEPS = 360
SIDE, TOP, OVAL = 0.9, 0.66, 0.23  # her half width, where her sides end, how round her ends are


@lru_cache(maxsize=None)
def outline(shape: str, who: Character = MELLOW) -> tuple[float, ...]:
    """How far the edge is from the middle, all the way round, for herself, or for
    something she turns into whole: a square with round corners."""
    if shape == "herself" and who.edge:
        return _reaches(who.edge)
    half_wide, half_tall, corner = {"herself": (0, 0, 0), "phone": (0.62, 1.02, 0.24),
                                    "envelope": (1.08, 0.74, 0.2)}[shape]

    def inside(x, y):
        if shape == "herself":
            if abs(y) <= TOP:  # her sides bulge a little
                return abs(x) < SIDE + 0.045 * math.cos(math.pi * y / (2 * TOP))
            return (x / SIDE) ** 2 + ((abs(y) - TOP) / OVAL) ** 2 < 1.0
        return abs(x) < half_wide and abs(y) < half_tall and math.hypot(
            max(abs(x) - half_wide + corner, 0.0), max(abs(y) - half_tall + corner, 0.0)) < corner

    reach = []
    for step in range(STEPS):
        angle = 2 * math.pi * step / STEPS
        near, far = 0.0, 2.0
        for _ in range(24):  # home in on the edge
            middle = (near + far) / 2
            if inside(middle * math.cos(angle), middle * math.sin(angle)):
                near = middle
            else:
                far = middle
        reach.append(near)
    return tuple(reach)


def _reaches(edge) -> tuple[float, ...]:
    """The same, for an outline given as points round the middle."""
    reach = []
    for step in range(STEPS):
        angle = 2 * math.pi * step / STEPS
        cos, sin, far = math.cos(angle), math.sin(angle), 0.0
        for (ax, ay), (bx, by) in zip(edge, edge[1:] + edge[:1]):
            # Each end's distance to the side of the ray, and along it.
            a, b = ay * cos - ax * sin, by * cos - bx * sin
            if a != b and min(a, b) <= 0.0 <= max(a, b):
                along = mix(ax * cos + ay * sin, bx * cos + by * sin, a / (a - b))
                far = max(far, along)
        reach.append(far)
    return tuple(reach)


GRAIN = 300  # her shading is made at this many pixels to a radius, once
SPAN = 1.1  # and reaches this far from her middle
WIDER = 1.25  # what sticks out of her reaches this far


def _filled(points, span: float) -> Image.Image:
    side = round(2 * span * GRAIN)
    mask = Image.new("L", (side, side), 0)
    ImageDraw.Draw(mask).polygon([(x * GRAIN + side / 2, y * GRAIN + side / 2)
                                  for x, y in points], fill=255)
    return mask


def _soft(mask, reach):
    return mask.filter(ImageFilter.GaussianBlur(reach * GRAIN))


def _moved(mask, x, y):
    return ImageChops.offset(mask, round(x * GRAIN), round(y * GRAIN))


def _shadow(mask):
    """Down the right of a shape, and underneath."""
    return ImageChops.multiply(mask, ImageChops.invert(_soft(_moved(mask, -0.05, -0.16), 0.10)))


def _coat(picture, colour: str, mask, strength: float = 1.0) -> None:
    coat = Image.new("RGBA", picture.size, ImageColor.getrgb(colour) + (0,))
    coat.putalpha(mask.point(lambda value: int(value * strength)))
    picture.alpha_composite(coat)


@lru_cache(maxsize=None)
def shading(shrink: int = 1, who: Character = MELLOW) -> Image.Image:
    """What goes over her plain body: her marks, and shade down her right and
    underneath. A marshmallow has a pale flat top, and a soft fold where it meets
    her side."""
    if shrink > 1:
        return shading(who=who).reduce(shrink)
    round_ = [2 * math.pi * step / STEPS for step in range(STEPS)]
    body = _filled([(far * math.cos(a), far * math.sin(a))
                    for a, far in zip(round_, outline("herself", who))], SPAN)
    picture = Image.new("RGBA", body.size, ImageColor.getrgb(who.shade) + (0,))
    for mark in who.marks:
        _coat(picture, mark.colour, ImageChops.multiply(body, _soft(_filled(mark.points, SPAN), 0.006)))
    _coat(picture, who.shade, _shadow(body), 0.85)
    if who.edge is None:
        lid = ImageChops.multiply(body, _filled([(0.885 * math.cos(a), -0.665 + 0.2 * math.sin(a))
                                                 for a in round_], SPAN))
        fold = ImageChops.multiply(body, ImageChops.multiply(_soft(_moved(lid, 0, 0.035), 0.022),
                                                             ImageChops.invert(lid)))
        _coat(picture, FOLD, fold, 0.6)
        _coat(picture, LID, _soft(lid, 0.01))
    return picture


@lru_cache(maxsize=None)
def limbs(who: Character, front: bool, shrink: int = 1) -> Image.Image:
    """What sticks out from behind her or, with `front`, sits on top of her."""
    if shrink > 1:
        return limbs(who, front).reduce(shrink)
    side = round(2 * WIDER * GRAIN)
    picture = Image.new("RGBA", (side, side), ImageColor.getrgb(who.body) + (0,))
    for patch in who.front if front else who.behind:
        mask = _soft(_filled(patch.points, WIDER), 0.004)
        _coat(picture, patch.colour, mask)
        dark = "#%02x%02x%02x" % tuple(round(part * 0.72) for part in ImageColor.getrgb(patch.colour))
        # A small shape gets a small shadow, or it would be all shadow.
        near = ImageChops.invert(_soft(_moved(mask, -0.02, -0.04), 0.03))
        _coat(picture, dark, ImageChops.multiply(mask, near), 0.6)
    return picture


# ---- drawing -----------------------------------------------------------------------

def _rgb(colour, see: float = 1.0):
    return ImageColor.getrgb(colour) + (round(255 * min(1.0, max(0.0, see))),)


class Pen:
    """Draws in ball radii round the middle of a picture."""

    def __init__(self, reach: float, unit: float, who: Character = MELLOW):
        """`reach`: how far from the middle there is room, in radii; `unit`: one
        radius in pixels of the finished picture."""
        self.who = who
        self.half = max(2, math.ceil(reach * unit) + 2)
        self.unit = unit
        self.layer = Image.new("RGBA", (2 * self.half * SHARP,) * 2,
                               ImageColor.getrgb(self.who.body) + (0,))
        self.draw = ImageDraw.Draw(self.layer)
        self._shift = (0.0, 0.0)
        self._under: Image.Image | None = None  # finished, with the rest still to go on top

    def nudge(self, x: float, y: float) -> None:
        """Off by a part of a pixel, so slow drifting is smooth."""
        self._shift = (x, y)

    def at(self, x, y):
        return ((x * self.unit + self.half + self._shift[0]) * SHARP,
                (y * self.unit + self.half + self._shift[1]) * SHARP)

    def shape(self, points, fill) -> None:
        if points and len(points) > 2:
            self.draw.polygon([self.at(x, y) for x, y in points], fill=fill)

    def dot(self, x, y, radius, fill) -> None:
        (px, py), r = self.at(x, y), radius * self.unit * SHARP
        if r > 0.3:
            self.draw.ellipse((px - r, py - r, px + r, py + r), fill=fill)

    def stroke(self, points, thick, fill) -> None:
        width = thick * self.unit * SHARP
        if len(points) > 1 and width >= 1:
            self.draw.line([self.at(x, y) for x, y in points], fill=fill, width=round(width),
                           joint="curve")
        for x, y in (points[0], points[-1]) if points else ():
            self.dot(x, y, thick / 2, fill)

    def text(self, text: str, size: float, squash: float, x: float, y: float, fill) -> None:
        """Written on the ball: `squash` is how narrow it looks from here."""
        font = type_at(max(8, round(size * self.unit * SHARP)))
        left, top, right, bottom = font.getbbox(text, anchor="mm")
        tile = Image.new("RGBA", (math.ceil(right - left) + 8, math.ceil(bottom - top) + 8),
                         fill[:3] + (0,))
        ImageDraw.Draw(tile).text((4 - left, 4 - top), text, font=font, fill=fill, anchor="mm")
        tile = tile.resize((max(1, round(tile.width * squash)), tile.height), Image.BILINEAR)
        px, py = self.at(x, y)
        spot = (round(px - tile.width / 2), round(py - tile.height / 2))
        self.layer.paste(tile, spot, tile)

    def shade(self, cx: float, cy: float, size: float, turn: float, see: float) -> None:
        """Lay her shading over what is drawn so far, and carry on on top of it."""
        self._lay(lambda shrink: shading(shrink, self.who), cx, cy, size, turn, see, inside=True)

    def limbs(self, front: bool, cx: float, cy: float, size: float, turn: float,
              see: float) -> None:
        """Lay what sticks out of her over what is drawn so far, if anything does."""
        if self.who.front if front else self.who.behind:
            self._lay(lambda shrink: limbs(self.who, front, shrink), cx, cy, size, turn, see)

    def _lay(self, made, cx, cy, size, turn, see, inside=False) -> None:
        done = self.finish()
        shrink = 4 if size * self.unit < GRAIN / 4 else 1
        coat = made(shrink)
        scale = GRAIN / shrink / (size * self.unit)  # its pixels to one of ours
        cos, sin = math.cos(turn) * scale, math.sin(turn) * scale
        mx = cx * self.unit + self.half + self._shift[0]
        my = cy * self.unit + self.half + self._shift[1]
        middle = coat.width / 2
        coat = coat.transform(done.size, Image.AFFINE,
                              (cos, sin, middle - cos * mx - sin * my,
                               -sin, cos, middle + sin * mx - cos * my), Image.BILINEAR)
        alpha = coat.getchannel("A")
        if inside:
            alpha = ImageChops.multiply(alpha, done.getchannel("A"))
        coat.putalpha(alpha.point(lambda value: int(value * see)) if see < 1.0 else alpha)
        done.alpha_composite(coat)
        self._under = done
        self.layer = Image.new("RGBA", self.layer.size, ImageColor.getrgb(self.who.body) + (0,))
        self.draw = ImageDraw.Draw(self.layer)

    def finish(self) -> Image.Image:
        if self._under is not None:
            self._under.alpha_composite(self.layer.reduce(SHARP))
            return self._under
        return self.layer.reduce(SHARP)


def _part(points, start: float, end: float):
    """The stretch of a path from `start` to `end`, each 0 to 1 of its length."""
    lengths = [math.dist(a, b) for a, b in zip(points, points[1:])]
    whole, done, piece = sum(lengths), 0.0, []
    begin, stop = start * whole, end * whole
    for (a, b), long in zip(zip(points, points[1:]), lengths):
        if long and done + long > begin and done < stop:
            low, high = max(0.0, (begin - done) / long), min(1.0, (stop - done) / long)
            if not piece:
                piece.append((mix(a[0], b[0], low), mix(a[1], b[1], low)))
            piece.append((mix(a[0], b[0], high), mix(a[1], b[1], high)))
        done += long
    return piece or [points[0]]


def _arc(cx, cy, radius, start, end, steps=28):
    return [(cx + radius * math.cos(math.radians(mix(start, end, i / steps))),
             cy + radius * math.sin(math.radians(mix(start, end, i / steps))))
            for i in range(steps + 1)]


# ---- icons ------------------------------------------------------------------------

@dataclass(frozen=True)
class Icon:
    """`core`: the dot she becomes, as (x, y, radius), or, with `shape`, the
    outline she takes at full size. `rest(pen, grown, moment)` draws everything
    else, `grown` going from 0 to 1. `under`: drawn before the dot."""
    core: tuple[float, float, float]
    rest: object = None
    under: bool = True
    shape: str | None = None


HOOK = [(0, 0.86), (0, 0.18)] + _arc(0.0, -0.36, 0.46, 78, -178)
TICK = [(-0.72, 0.1), (-0.22, 0.6), (0.78, -0.56)]


def _question(pen, grown, moment):
    # The stem leaves the dot behind as the hook unrolls.
    pen.stroke(_part(HOOK, 0.215 * ease(grown * 1.4 - 0.4), max(0.02, grown)), 0.33,
               _rgb(pen.who.body, 0.35 + grown))


def _exclamation(pen, grown, moment):
    top, foot = mix(0.72, -0.92, grown), mix(0.72, 0.3, grown)
    wide, thin = 0.21 * mix(0.5, 1.0, grown), 0.125
    fill = _rgb(pen.who.body, 0.35 + grown)
    pen.shape([(-wide, top), (wide, top), (thin, foot), (-thin, foot)], fill)
    pen.dot(0, top, wide, fill)
    pen.dot(0, foot, thin, fill)


def _tick(pen, grown, moment):
    pen.stroke(_part(TICK, 0.0, max(0.02, grown)), 0.36, _rgb(pen.who.body))


def _two_ways(pen, grown, moment):
    for side in (-1, 1):
        x, open_ = side * 0.98 * grown, 0.46 * grown
        pen.stroke([(x - side * open_ * 0.9, -open_), (x, 0), (x - side * open_ * 0.9, open_)],
                   0.27, _rgb(pen.who.body, 0.35 + grown))


def _again(pen, grown, moment):
    end = mix(50, 320, grown)
    pen.stroke(_arc(0, 0, 0.72, 50, end), 0.29, _rgb(pen.who.body))
    turn, head = math.radians(end), 0.42 * ease(grown * 2 - 0.8)
    x, y = 0.72 * math.cos(turn), 0.72 * math.sin(turn)
    ahead, out = (-math.sin(turn), math.cos(turn)), (math.cos(turn), math.sin(turn))
    if head > 0.02:
        pen.shape([(x + 1.15 * head * ahead[0], y + 1.15 * head * ahead[1]),
                   (x + head * out[0], y + head * out[1]),
                   (x - head * out[0], y - head * out[1])], _rgb(pen.who.body))


def _phone(pen, grown, moment):
    """A screen, with someone typing on it."""
    half_wide, half_tall = 0.46 * grown, 0.7 * grown
    if grown > 0.05:
        (left, top), (right, bottom) = (pen.at(-half_wide, -half_tall - 0.05),
                                        pen.at(half_wide, half_tall - 0.05))
        pen.draw.rounded_rectangle((left, top, right, bottom),
                                   0.12 * grown * pen.unit * SHARP, fill=_rgb(FACE))
        _typing(pen, grown, moment, 0.24, 0.085, -0.05)


def _typing(pen, grown, moment, apart, radius, y):
    """Three dots that rise and light up one after another."""
    for index in range(3):
        beat = max(0.0, math.sin(moment * 6.6 - index * 1.0)) ** 2
        pen.dot((index - 1) * apart * grown, y - 0.09 * beat * grown,
                radius * grown * (1 + 0.15 * beat), _rgb(INK, 0.45 + 0.55 * beat))


def _envelope(pen, grown, moment):
    flap = [(-0.8, -0.44), (0.0, 0.16), (0.8, -0.44)]
    for side in (flap[:2], flap[:0:-1]):  # both edges at once, meeting in the middle
        if grown > 0.05:
            pen.stroke(_part(side, 0.0, grown), 0.13 * min(1.0, grown * 3), _rgb(FACE))


def _bounce(moment: float) -> float:
    """The waiting dot's height: up slowly, down fast, like something thought of."""
    return -0.17 * abs(math.sin(moment * 4.6)) + 0.08


ICONS = {
    "question": Icon((0, 0.86, 0.2), _question),
    "exclamation": Icon((0, 0.76, 0.18), _exclamation),
    "tick": Icon((-0.72, 0.1, 0.18), _tick),
    "two ways": Icon((0, 0, 0.17), _two_ways),
    "again": Icon((0.72 * math.cos(math.radians(50)), 0.72 * math.sin(math.radians(50)), 0.145),
                  _again),
    "phone": Icon((0, 0, 1.0), _phone, under=False, shape="phone"),
    "envelope": Icon((0, 0, 1.0), _envelope, under=False, shape="envelope"),
    "ring": Icon((0, 0, 1.0), shape="herself"),  # she turns round: the seconds are on her back
    "waiting": Icon((0, 0, 0.17)),  # a bouncing dot with ribbons circling it
}


# ---- ribbons ------------------------------------------------------------------------

def ribbons(pen, moment: float, amount: float, reach: float, front: bool, thick: float) -> None:
    """Coloured ribbons circling her. Those behind it are drawn first, then,
    with `front`, the ones that pass before it."""
    if amount <= 0.0:
        return
    for index in range(7):
        tilt, turn = 180 * dice(index, 1.0), 50 + 45 * dice(index, 2.0)
        far = reach * (1.0 + 0.22 * dice(index, 4.0))
        head = moment * (4.4 + 1.6 * dice(index, 5.0)) * (1 if index % 3 else -1) + index * 0.9
        long = (1.5 + 0.9 * dice(index, 6.0)) * amount
        way = -1 if index % 3 else 1
        ct, st = math.cos(math.radians(tilt)), math.sin(math.radians(tilt))
        flat = math.cos(math.radians(turn))
        colours = [ImageColor.getrgb(RIBBONS[(index + step) % len(RIBBONS)]) for step in (0, 1)]
        last = None
        for step in range(21):
            share = step / 20  # from the head to the tail
            angle = head + way * long * share
            x, y, z = far * math.cos(angle), far * math.sin(angle) * flat, math.sin(angle)
            spot = (x * ct - y * st, x * st + y * ct)
            if last and (z > 0) == front:
                colour = tuple(round(mix(a, b, share)) for a, b in zip(*colours)) + (255,)
                pen.stroke([last, spot], thick * (1.0 - share) ** 0.6 * min(1.0, amount * 1.5),
                           colour)
            last = spot


# ---- all of her ----------------------------------------------------------------------

@dataclass(frozen=True)
class Mascot:
    """Everything needed to draw her, for one frame."""
    x: float  # the middle, in pixels of the tile
    y: float
    size: float = 1.0
    look: Look = REST_LOOK
    open: float = 1.0  # the lids: 1 open, 0 shut
    turn: float = 0.0  # turned away: added to the look's yaw
    tumble: float = 0.0  # rolled over: turns all of her
    icon: str | None = None
    grown: float = 0.0  # 0 herself, 1 the icon
    core: tuple[float, float, float] | None = None  # the ball on its way to the icon's
    rest: float | None = None  # how much of the rest of the icon is out
    party: float = 0.0  # the ribbons round her, 0 to 1
    seconds: int | None = None  # written on her back
    voice: float = 0.0  # 0 to 1: how loud she is now
    moment: float = 0.0
    who: Character = MELLOW


def draw(mascot: Mascot, radius: float) -> tuple[Image.Image, tuple[int, int]]:
    """Her picture, and where its top left corner goes on the tile."""
    icon = ICONS.get(mascot.icon)
    grown = min(1.0, max(0.0, mascot.grown)) if icon else 0.0
    unit = radius * mascot.size * (1.0 + 0.02 * mascot.voice * (1.0 - grown))
    rest = ease((grown - 0.2) / 0.8) if mascot.rest is None else mascot.rest
    waiting = rest if mascot.icon == "waiting" else 0.0
    party = max(mascot.party, waiting)
    pen = Pen(1.6 if party > 0.0 else 1.3, unit, mascot.who)
    left, top = math.floor(mascot.x), math.floor(mascot.y)
    pen.nudge(mascot.x - left, mascot.y - top)

    cx, cy, core = icon.core if icon else (0.0, 0.0, 1.0)
    cx, cy, core = mascot.core or (cx * grown, cy * grown, mix(1.0, core, grown))
    if waiting:
        cy += _bounce(mascot.moment) * waiting
    reach = mix(1.28, 0.5, waiting)
    thick = mix(0.095, 0.07, waiting)
    ribbons(pen, mascot.moment, party, reach, False, thick)
    if icon and icon.rest and icon.under and rest > 0.0:
        icon.rest(pen, rest, mascot.moment)

    # Shrinking to a dot she loses her corners; for some icons she takes a new outline.
    square = ease((core - 0.2) / 0.8)
    reaches = [mix(1.0, far, square) for far in outline("herself", mascot.who)]
    if icon and icon.shape:
        reaches = [mix(a, b, grown) for a, b in zip(reaches, outline(icon.shape, mascot.who))]
    spin = math.radians(mascot.tumble)

    def edge(angle):
        """How far away her edge is in this direction."""
        place = (angle - spin) / (2 * math.pi) * STEPS
        low = math.floor(place)
        return mix(reaches[low % STEPS], reaches[(low + 1) % STEPS], place - low)
    round_ = [2 * math.pi * step / STEPS + spin for step in range(STEPS)]
    # What she wears fades as she turns into something else.
    see = square * (1.0 - grown if icon and icon.shape not in (None, "herself") else 1.0)
    if see > 0.01:
        rock = mascot.who.sway * math.sin(mascot.moment * SWAY_PACE) * (1.0 + mascot.voice)
        pen.limbs(False, cx, cy, core, spin + math.radians(rock), see)
    pen.shape([(cx + far * core * math.cos(angle), cy + far * core * math.sin(angle))
               for angle, far in zip(round_, reaches)], _rgb(pen.who.body))
    if see > 0.01:
        pen.shade(cx, cy, core, spin, see)
    _face(pen, mascot, cx, cy, core, edge)
    if see > 0.01:
        pen.limbs(True, cx, cy, core, spin, see)
    if icon and icon.rest and not icon.under and rest > 0.0:
        icon.rest(pen, rest, mascot.moment)
    ribbons(pen, mascot.moment, party, reach, True, thick)
    return pen.finish(), (left - pen.half, top - pen.half)


def _face(pen: Pen, mascot: Mascot, cx: float, cy: float, core: float, edge) -> None:
    look, voice = mascot.look, mascot.voice
    ball = Ball(look.yaw + mascot.turn, look.pitch, look.roll + mascot.tumble)

    right, down, scale = mascot.who.face

    def paint(points, fill):
        seen = ball.outline([(right + x * scale, down + y * scale) for x, y in points])
        if not seen:
            return
        out = []
        for x, y in seen:
            # In the middle the face is as drawn; near the rim it reaches her real edge.
            near_rim = min(1.0, math.hypot(x, y)) ** 4
            far = mix(1.0, edge(math.atan2(y, x)), near_rim) * core
            out.append((cx + x * far, cy + y * far))
        pen.shape(out, fill)

    ink = _rgb(FACE)
    for patch in mascot.who.painted:
        paint(patch.points, _rgb(patch.colour))
    for side in (-1, 1):
        paint([(side * 0.55 + 0.13 * x, CHEEKS + 0.08 * y) for x, y, _ in _unit_pill()],
              _rgb(mascot.who.blush))
    for side, lid in ((-1, look.left), (1, look.right)):
        points = eye(look.tall * (1.0 + 0.06 * voice), look.wide, lid * mascot.open, look.arch,
                     side * look.lean)
        paint([(side * APART + x, EYES + y) for x, y in points], ink)
    for points in mouth(look, voice):
        paint(points, ink)
    if mascot.seconds is not None and core > 0.5:
        turn = math.radians(mascot.turn + 180)
        if math.cos(turn) > 0.05:
            pen.text(str(mascot.seconds), 1.0, math.cos(turn), math.sin(turn) * 0.55, 0.16, ink)


def mouth(look: Look, voice: float):
    """The pieces of her mouth: a round-ended line that opens as she talks."""
    talk = ease((voice - 0.05) / 0.3)
    broad, smile = mix(look.broad, 0.13, talk), mix(look.smile, 0.03, talk)
    upper = mix(look.upper, 0.01 + 0.02 * voice, talk)
    lower = mix(look.lower, 0.03 + 0.12 * voice, talk)
    top, under = [], []
    for step in range(15):
        across = -math.cos(math.pi * step / 14)
        gap = math.sqrt(max(0.0, 1.0 - across * across))
        y = MOUTH + smile * (0.6 - across * across)
        top.append((broad * across, y - upper * gap))
        under.append((broad * across, y + lower * gap))
    ring = top + under[::-1]
    yield ring
    dot = [(LIP * x, LIP * y) for x, y, _ in _unit_pill()[::3]]
    for (ax, ay), (bx, by) in zip(ring, ring[1:]):
        for share in (0.0, 0.5):
            x, y = mix(ax, bx, share), mix(ay, by, share)
            yield [(x + dx, y + dy) for dx, dy in dot]
