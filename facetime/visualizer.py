"""The host's FaceTime video tile: a round mascot that floats about and talks with the host.

On a FaceTime Video call the host would otherwise show the line's default
picture until the winner card. `start` publishes one camera track for the whole
call and moves the mascot with the host's own outgoing audio. The winner card
(`facetime.camera.show_winner`) is shown on the same track, then the mascot returns.

The picture is decoration. Nothing here may break the call: `start` returns
None instead of raising, and the audio tap passes every frame on untouched
even if measuring it fails.
"""
import asyncio
import logging
import math
import time
from collections import deque
from dataclasses import dataclass, replace

import numpy as np
from livekit import rtc
from livekit.agents.voice import io
from PIL import Image, ImageColor, ImageDraw, ImageFilter

from facetime.look import (ACCENT, BLUSH, BODY, CENTRE, EDGE, FACE, GLINT, IDLE, INK, PANEL,
                           SHADE, SHADOW, SHINE, SPARK, TONGUE, USED, font as type_at)

log = logging.getLogger("facetime.visualizer")

WIDTH, HEIGHT = 960, 540  # same as the winner card, which shares this track
FPS = 30
CHUNK_SECONDS = 0.02
FLOOR_DB, CEILING_DB = -50.0, -8.0
PUBLISH_SECONDS = 2.0  # longest the tile may hold up the greeting
UNPUBLISH_SECONDS = 1.0
GIVE_UP_FRAMES = FPS * 5  # failed frames in a row before the tile stops trying
FALL = 0.9  # how much of the voice level survives each frame once the voice drops
FOLLOW = 0.2  # how fast the wobble catches up with the voice, per frame

# The mascot. A stand-in until the real one is drawn. Colours are in facetime.look.
RADIUS = 150
MIDDLE = (WIDTH / 2, HEIGHT / 2)
DRIFT = ((58, 0.43), (22, 1.07))  # floating left and right: (pixels, speed), added together
RISE = ((48, 0.31), (18, 0.83))  # floating up and down
WOBBLE = 0.06  # how much it squeezes and stretches while the host talks
BLINK_EVERY, BLINK_SECONDS = 2.8, 0.16  # one blink somewhere in every stretch this long
GLANCE_EVERY, GLANCE_SECONDS = 1.7, 0.12  # how long the eyes rest on a spot; how fast they dart
GLANCES = ((0, 0), (0, 0), (0, 0), (-18, 2), (18, 2), (-13, -8), (13, -8), (0, 9))
SYLLABLE = 0.13  # seconds each mouth shape lasts while talking
# Mouth shapes for talking, as (width, opening): ah, ee, oo, eh, mm.
MOUTHS = ((1.0, 1.0), (1.4, 0.5), (0.68, 0.9), (1.2, 0.78), (0.9, 0.3))
FIDGET_EVERY, FIDGET_SECONDS = 6.5, 1.3  # quiet for a while, it does one small thing
FIDGETS = ("glance", "squish", "wink", "grin")
LEAN = 0.3  # how far the face slides the way the mascot is drifting
MORPH_SECONDS = 0.5  # how long it takes to turn into an icon, or back
SOFT = 12  # how gooey the change of shape is
EDGE_PIXELS = 1.2  # width of the smoothed edge of a changing shape
FACE_GONE = 0.4  # how far into the change the face has shrunk away
LASHES, LASHES_SHUT = (38, 62, 86), (30, 50, 70)  # degrees out from straight up, per lash
LASH = 17  # how long a lash is
SMALL = 0.36  # its size once tucked into the corner beside a name card
CORNER = (WIDTH / 2 + 172, HEIGHT - 86)  # where it tucks to: bottom right of the square
CORNER_ROOM = 154  # height of the strip along the bottom that the tucked mascot needs
TUCK_SECONDS, POP_SECONDS = 0.4, 0.45  # tucking away or back; popping in at the start
SHARP = 2  # the mascot is drawn this many times larger, then shrunk, for smooth edges

_stages: dict[int, "Stage"] = {}


def loudness(samples: np.ndarray) -> float:
    """0 (silence) to 1 (loud) for 16-bit samples, on a decibel scale."""
    if samples.size == 0:
        return 0.0
    rms = math.sqrt(float(np.mean(np.square(samples.astype(np.float64)))))
    if rms < 1.0:
        return 0.0
    db = 20 * math.log10(rms / 32768)
    return min(1.0, max(0.0, (db - FLOOR_DB) / (CEILING_DB - FLOOR_DB)))


class Meter:
    """Loudness of the host's voice at the moment it is heard.

    Speech audio arrives faster than it plays, so each chunk is stamped with
    the time it will play, and `level(now)` returns what is playing now.
    """

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._queue: deque[tuple[float, float]] = deque()
        self._plays_at = 0.0

    def push(self, frame) -> None:
        rate, channels = frame.sample_rate, frame.num_channels
        samples = np.frombuffer(frame.data, dtype=np.int16)
        step = max(1, int(rate * CHUNK_SECONDS)) * channels
        self._plays_at = max(self._plays_at, self._clock())
        for start in range(0, len(samples), step):
            chunk = samples[start:start + step]
            self._queue.append((self._plays_at, loudness(chunk)))
            self._plays_at += len(chunk) / channels / rate

    def clear(self) -> None:
        """The host was cut off: forget audio that will never play."""
        self._queue.clear()
        self._plays_at = 0.0

    def level(self) -> float:
        """The loudest chunk that started playing since the last call."""
        now, loudest = self._clock(), 0.0
        while self._queue and self._queue[0][0] <= now:
            loudest = max(loudest, self._queue.popleft()[1])
        return loudest


class LevelTap(io.AudioOutput):
    """Sits in the voice session's audio output and measures what passes."""

    def __init__(self, next_in_chain: io.AudioOutput, meter: Meter):
        super().__init__(label="LevelTap", next_in_chain=next_in_chain,
                         capabilities=io.AudioOutputCapabilities(pause=True))
        self._meter = meter

    @property
    def sample_rate(self) -> int | None:
        return self.next_in_chain.sample_rate if self.next_in_chain else None

    async def capture_frame(self, frame: rtc.AudioFrame) -> None:
        await self.next_in_chain.capture_frame(frame)
        await super().capture_frame(frame)
        try:
            self._meter.push(frame)
        except Exception:  # the picture must never cost the host its voice
            log.debug("could not measure an audio frame", exc_info=True)

    def flush(self) -> None:
        super().flush()
        self.next_in_chain.flush()

    def clear_buffer(self) -> None:
        self.next_in_chain.clear_buffer()
        self._meter.clear()


@dataclass(frozen=True)
class Pose:
    """Where the mascot is and what its face is doing, for one frame."""
    x: float  # centre
    y: float
    wide: float  # half its width
    tall: float  # half its height
    eyes: float  # 0 shut to 1 open
    look: tuple[float, float]  # where the eyes point, in pixels from straight ahead
    mouth: float  # 0 closed (a smile) to 1 wide open
    shape: tuple[float, float] = (1.0, 1.0)  # the talking mouth: (width, opening), see MOUTHS
    lean: tuple[float, float] = (0.0, 0.0)  # the face slid towards where it is going, in pixels
    pop: float = 0.0  # 0 to 1: eyes widening on a loud word
    wink: float = 0.0  # 0 to 1: the right eye closing in a wink
    grin: float = 0.0  # 0 to 1: the quiet smile growing


def _dice(number: float, salt: float = 0.0) -> float:
    """A fixed, scattered number from 0 to 1 for each whole `number`: the same
    every time, so the mascot's "random" habits can be tested."""
    return (math.sin(number * 12.9898 + salt * 78.233) * 43758.5453) % 1.0


def _bell(amount: float) -> float:
    """0 at both ends, 1 in the middle, smooth."""
    return math.sin(math.pi * min(1.0, max(0.0, amount))) ** 2


def _glance(moment: float) -> tuple[float, float]:
    """Where the eyes rest now: they hold a spot, then dart to the next."""
    slot = math.floor(moment / GLANCE_EVERY)
    here = GLANCES[int(_dice(slot, 1.0) * len(GLANCES))]
    before = GLANCES[int(_dice(slot - 1, 1.0) * len(GLANCES))]
    moved = _ease((moment - slot * GLANCE_EVERY) / GLANCE_SECONDS)
    return (before[0] + (here[0] - before[0]) * moved, before[1] + (here[1] - before[1]) * moved)


def _blink(moment: float) -> float:
    """How open the eyes are. One blink at a different point in each stretch,
    and now and then a second straight after it."""
    slot = math.floor(moment / BLINK_EVERY)
    since = moment - slot * BLINK_EVERY - _dice(slot, 2.0) * (BLINK_EVERY - 4 * BLINK_SECONDS)
    if _dice(slot, 3.0) < 0.3 and since > 2 * BLINK_SECONDS:
        since -= 2.4 * BLINK_SECONDS  # the second of a double blink
    return abs(1.0 - since / BLINK_SECONDS) if 0.0 <= since < 2 * BLINK_SECONDS else 1.0


def _mouth_shape(moment: float) -> tuple[float, float]:
    """The talking mouth's shape now: a new one each syllable, eased between."""
    slot = math.floor(moment / SYLLABLE)
    here = MOUTHS[int(_dice(slot, 4.0) * len(MOUTHS))]
    before = MOUTHS[int(_dice(slot - 1, 4.0) * len(MOUTHS))]
    moved = _ease((moment - slot * SYLLABLE) / (SYLLABLE * 0.6))
    return (before[0] + (here[0] - before[0]) * moved, before[1] + (here[1] - before[1]) * moved)


def fidget(moment: float) -> tuple[str, float]:
    """The small thing the quiet mascot is doing now, and how far into it
    (0 to 1 and back to 0). ("", 0.0) between them."""
    slot = math.floor(moment / FIDGET_EVERY)
    since = moment - slot * FIDGET_EVERY - 2.0
    if not 0.0 <= since < FIDGET_SECONDS:
        return "", 0.0
    # Each one once before any comes round again, in an order that keeps changing.
    turn = slot * 3 + int(_dice(slot // len(FIDGETS), 5.0) * len(FIDGETS))
    return FIDGETS[turn % len(FIDGETS)], since / FIDGET_SECONDS


def pose(moment: float, energy: float, level: float) -> Pose:
    """The mascot at `moment` seconds. It floats slowly around the square all
    the time, breathing, blinking, glancing about and, now and then, fidgeting.
    `energy` (0 to 1) follows the voice slowly and makes it wobble; `level`
    (0 to 1) is the voice right now and works the mouth."""
    quiet = 1.0 - min(1.0, max(0.0, energy))
    doing, through = fidget(moment)
    doing = doing if quiet > 0.95 else ""
    breath = 0.02 * math.sin(moment * 2.4)
    squish = -0.07 * math.sin(4 * math.pi * through) * (1 - through) if doing == "squish" else 0.0
    tall = RADIUS * (1.0 + breath + squish + WOBBLE * energy * math.sin(moment * 11.0))
    wide = RADIUS * RADIUS / tall  # squeezed it gets wider: same amount of mascot
    x = MIDDLE[0] + sum(far * math.sin(moment * speed) for far, speed in DRIFT)
    y = MIDDLE[1] + sum(far * math.sin(moment * speed + 1.3) for far, speed in RISE)
    going = (sum(far * speed * math.cos(moment * speed) for far, speed in DRIFT),
             sum(far * speed * math.cos(moment * speed + 1.3) for far, speed in RISE))
    look = _glance(moment)
    if doing == "glance":  # a slow look left, then right
        look = (22 * math.sin(2 * math.pi * through), 0.0)
    level = min(1.0, max(0.0, level))
    return Pose(
        x=x, y=y, wide=wide, tall=tall,
        eyes=_blink(moment),
        look=(look[0] * quiet, look[1] * quiet),
        mouth=level,
        shape=_mouth_shape(moment),
        lean=(max(-14.0, min(14.0, going[0] * LEAN)), max(-10.0, min(10.0, going[1] * LEAN))),
        pop=min(1.0, max(0.0, (level - 0.7) / 0.3)),
        wink=_bell(through) if doing == "wink" else 0.0,
        grin=_bell(through) if doing == "grin" else 0.0)


def backdrop() -> Image.Image:
    """The stage colour, a little lighter in the middle. No text: FaceTime crops and
    shrinks the tile, and the mascot reads at any size."""
    ys, xs = np.mgrid[0:HEIGHT, 0:WIDTH]
    distance = np.hypot((xs - WIDTH / 2) / (WIDTH / 2), (ys - HEIGHT / 2) / (HEIGHT / 2))
    glow = np.clip(1.0 - distance / 1.25, 0.0, 1.0)[..., None] ** 2
    edge, centre = np.array(ImageColor.getrgb(EDGE)), np.array(ImageColor.getrgb(CENTRE))
    return Image.fromarray((edge + (centre - edge) * glow).astype(np.uint8), "RGB")


@dataclass(frozen=True)
class Scene:
    """What the tile shows besides the floating mascot, for one moment of the game."""
    icon: str | None = None  # the shape the mascot turns into: a name in ICONS
    face: str = "plain"  # its expression: a name in FACES
    name: str | None = None  # whose turn it is: shown on a card, the mascot tucked in a corner
    label: str = ""  # small line above the name: what they are asked for
    dots: tuple[int, int] | None = None  # (done, of): a row of dots under the icon
    left: float | None = None  # with the "ring" icon: part of the time still left, 1 to 0
    seconds: int | None = None  # with the "ring" icon: the number shown inside it
    shake: bool = False  # trembling with suspense
    hop: bool = False  # bobbing up and down, pleased


# Expressions. `eyes` scales both eyes, `left` and `right` one each; `mouth` is
# what the mouth does while the host is quiet (talking always opens it). `brows`
# gives each eyebrow as (inner end, outer end, lift) in pixels, up being minus.
FACES = {
    "plain": {},
    "listening": {"eyes": 1.25},
    "suspicious": {"left": 0.45, "right": 0.8, "mouth": "flat",
                   "brows": {"left": (0, 0, -9), "right": (-3, -11, 5)}},
    "happy": {"arcs": True, "mouth": "grin", "cheeks": True},
    "sad": {"mouth": "frown", "down": 9, "brows": {"left": (-9, 5, 0), "right": (-9, 5, 0)}},
    "surprised": {"eyes": 1.3, "mouth": "o", "brows": {"left": (0, 0, 9), "right": (0, 0, 9)}},
}


def _stroke(draw, points, thick, fill=255):
    """A thick line through `points` with round ends and corners."""
    draw.line(points, fill=fill, width=thick, joint="curve")
    for x, y in points:
        draw.ellipse((x - thick / 2, y - thick / 2, x + thick / 2, y + thick / 2), fill=fill)


def _question_mark(draw: ImageDraw.ImageDraw, x: float, y: float) -> None:
    """A fat, round question mark centred on (x, y), about as tall as the mascot."""
    thick, hook = 62, 78  # stroke width; radius of the hook, to the middle of the stroke
    top = y - 78  # centre of the hook
    draw.arc((x - hook - thick / 2, top - hook - thick / 2, x + hook + thick / 2,
              top + hook + thick / 2), 180, 90, fill=255, width=thick)
    for end_x, end_y in ((x - hook, top), (x, top + hook)):  # round the hook's two ends
        draw.ellipse((end_x - thick / 2, end_y - thick / 2, end_x + thick / 2, end_y + thick / 2),
                     fill=255)
    draw.rounded_rectangle((x - thick / 2, top + hook - thick / 2, x + thick / 2, y + 66),
                           thick / 2, fill=255)
    draw.ellipse((x - 40, y + 92, x + 40, y + 172), fill=255)


def _phone(draw, x, y):
    draw.rounded_rectangle((x - 98, y - 160, x + 98, y + 160), 46, fill=255)
    draw.rounded_rectangle((x - 58, y - 116, x + 58, y + 82), 14, fill=0)  # the screen


def _envelope(draw, x, y):
    draw.rounded_rectangle((x - 168, y - 112, x + 168, y + 112), 34, fill=255)
    _stroke(draw, [(x - 122, y - 66), (x, y + 22), (x + 122, y - 66)], 30, fill=0)  # the flap


RING_RADIUS, RING_THICK = 150, 46


def _ring(draw, x, y):
    draw.ellipse((x - RING_RADIUS, y - RING_RADIUS, x + RING_RADIUS, y + RING_RADIUS),
                 outline=255, width=RING_THICK)


def _tick(draw, x, y):
    _stroke(draw, [(x - 122, y + 14), (x - 38, y + 98), (x + 124, y - 96)], 64)


def _exclamation_mark(draw, x, y):
    draw.rounded_rectangle((x - 38, y - 172, x + 38, y + 58), 38, fill=255)
    draw.ellipse((x - 42, y + 90, x + 42, y + 174), fill=255)


def _two_ways(draw, x, y):
    """Two arrowheads pointing apart: another round, or guess."""
    for side in (-1, 1):
        _stroke(draw, [(x + side * 52, y - 92), (x + side * 142, y), (x + side * 52, y + 92)], 58)


def _again(draw, x, y):
    """A circular arrow: play again."""
    reach, thick = 118, 52
    draw.arc((x - reach - thick / 2, y - reach - thick / 2, x + reach + thick / 2,
              y + reach + thick / 2), 45, 315, fill=255, width=thick)
    start = math.radians(45)
    sx, sy = x + reach * math.cos(start), y + reach * math.sin(start)
    draw.ellipse((sx - thick / 2, sy - thick / 2, sx + thick / 2, sy + thick / 2), fill=255)
    end = math.radians(315)
    ex, ey = x + reach * math.cos(end), y + reach * math.sin(end)
    ahead = (-math.sin(end), math.cos(end))  # the way the arrow is going at its end
    across = (math.cos(end), math.sin(end))
    draw.polygon([(ex + 84 * ahead[0], ey + 84 * ahead[1]),
                  (ex + 66 * across[0] - 8 * ahead[0], ey + 66 * across[1] - 8 * ahead[1]),
                  (ex - 66 * across[0] - 8 * ahead[0], ey - 66 * across[1] - 8 * ahead[1])],
                 fill=255)


# What the mascot can turn into. Each draws itself in white, centred on (x, y).
ICONS = {"question": _question_mark, "phone": _phone, "envelope": _envelope, "ring": _ring,
         "tick": _tick, "exclamation": _exclamation_mark, "two ways": _two_ways,
         "again": _again}


def _field(drawing) -> np.ndarray:
    """A shape as soft-edged numbers from 0 (outside) to 1 (inside). Mixing two
    of these and cutting at one half gives a shape part-way between them."""
    mask = Image.new("L", (HEIGHT, HEIGHT), 0)
    drawing(ImageDraw.Draw(mask), HEIGHT / 2, HEIGHT / 2)
    return np.asarray(mask.filter(ImageFilter.GaussianBlur(SOFT)), dtype=np.float32) / 255.0


def _ease(amount: float) -> float:
    amount = min(1.0, max(0.0, amount))
    return amount * amount * (3.0 - 2.0 * amount)


def _fit(draw, text: str, size: int, width: int, smallest: int):
    """The font, and the text cut short if need be, that fits `width`."""
    while size > smallest and draw.textlength(text, font=type_at(size)) > width:
        size -= 2
    font = type_at(size)
    while len(text) > 1 and draw.textlength(text, font=font) > width:
        text = text[:-2] + "…"
    return text, font


def name_card(name: str, label: str = "") -> Image.Image:
    """The card saying whose turn it is, as a picture the size of the square."""
    card = Image.new("RGBA", (HEIGHT, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card)
    draw.rounded_rectangle((36, 44, HEIGHT - 36, 388), 48, fill=PANEL + (255,))
    middle = 216
    if label:
        text, font = _fit(draw, label.upper(), 40, 400, 24)
        draw.text((HEIGHT / 2, 112), text, font=font, fill=ACCENT, anchor="mm")
        middle = 246
    text, font = _fit(draw, name, 132, 410, 44)
    draw.text((HEIGHT / 2, middle), text, font=font, fill=INK, anchor="mm")
    return card


class Painter:
    """Draws the tile. The background, shapes and name cards are made once."""

    def __init__(self):
        self._base = backdrop()
        # Only the middle square is redrawn: FaceTime cuts the sides off in a
        # group call, so nothing is ever drawn outside it.
        self._left = (WIDTH - HEIGHT) // 2
        self._round = _field(lambda draw, x, y: draw.ellipse(
            (x - RADIUS, y - RADIUS, x + RADIUS, y + RADIUS), fill=255))
        self._icons = {name: _field(drawing) for name, drawing in ICONS.items()}
        self._cards: dict[tuple[str, str], Image.Image] = {}

    def _card(self, name: str, label: str) -> Image.Image:
        if (name, label) not in self._cards:
            if len(self._cards) > 32:
                self._cards.clear()
            self._cards[name, label] = name_card(name, label)
        return self._cards[name, label]

    def picture(self, pose: Pose, icon: str | None = None, morph: float = 0.0, *,
                scene: Scene | None = None, card: tuple[str, str] | None = None,
                tuck: float = 0.0, grow: float = 1.0, base: Image.Image | None = None,
                tilt: float = 0.0, sparkle: float | None = None) -> bytes:
        """RGBA bytes of the tile with the mascot in `pose`.

        `morph` from 0 to 1 turns its body into `icon` (a name in ICONS); an
        unknown icon is ignored. `tuck` from 0 to 1 shrinks it into the corner
        and brings up `card`, a (name, label) pair. `grow` scales it (the pop-in
        at the start). `scene` gives its face, dots and countdown. `base`
        replaces the background (the winner card). `tilt` turns an icon by that
        many degrees. `sparkle`, a time in seconds, puts twinkling stars round it.
        """
        scene = scene or Scene()
        target = self._icons.get(icon)
        morph = min(1.0, max(0.0, morph)) if target is not None else 0.0
        tucked = _ease(tuck)
        scale = max(0.0, grow) * (1.0 + (SMALL - 1.0) * tucked)
        x = pose.x + (CORNER[0] + (pose.x - MIDDLE[0]) * 0.1 - pose.x) * tucked
        y = pose.y + (CORNER[1] + (pose.y - MIDDLE[1]) * 0.1 - pose.y) * tucked
        wide, tall = pose.wide * scale, pose.tall * scale
        image = (base or self._base).copy()
        if card and tucked > 0.0:
            panel = self._card(*card)
            see = panel.getchannel("A").point(lambda value: int(value * tucked * 0.94))
            image.paste(panel, (self._left, round(-24 * (1.0 - tucked))), see)
        if scale <= 0.01:
            return image.convert("RGBA").tobytes()

        side = HEIGHT * SHARP
        layer = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)

        def box(cx, cy, half_wide, half_tall):
            return [(cx - self._left - half_wide) * SHARP, (cy - half_tall) * SHARP,
                    (cx - self._left + half_wide) * SHARP, (cy + half_tall) * SHARP]

        def oval(cx, cy, half_wide, half_tall, fill, round_ends=False):
            if round_ends:
                draw.rounded_rectangle(box(cx, cy, half_wide, half_tall),
                                       min(half_wide, half_tall) * SHARP, fill=fill)
            else:
                draw.ellipse(box(cx, cy, half_wide, half_tall), fill=fill)

        across, down = wide / 118, tall / 118  # the face squashes with the body
        if scene.dots and morph > 0.0 and not tucked:
            done, total = scene.dots
            total = max(1, min(8, total))
            for index in range(total):
                colour = ImageColor.getrgb(BODY if index < done else IDLE)
                oval(MIDDLE[0] + (index - (total - 1) / 2) * 40, HEIGHT - 26, 12, 12,
                     colour + (int(255 * morph),))
        soft = ImageColor.getrgb(SHADOW) + (int(120 * (1.0 - 0.6 * tucked)),)
        oval(x + 6 * scale, y + tall * 1.14, wide * 0.62, tall * 0.085, soft)  # it floats
        if sparkle is not None:
            for index in range(5):  # stars that swell and fade in turn
                turn = (sparkle * 0.8 + index / 5) % 1.0
                reach = _bell(turn) * 15 * scale
                angle = index * 2 * math.pi / 5 + 0.6
                sx, sy = x + math.cos(angle) * wide * 1.42, y + math.sin(angle) * tall * 1.3
                if reach > 1.0:
                    draw.polygon([((px - self._left) * SHARP, py * SHARP) for px, py in (
                        (sx, sy - reach), (sx + reach * 0.28, sy - reach * 0.28), (sx + reach, sy),
                        (sx + reach * 0.28, sy + reach * 0.28), (sx, sy + reach),
                        (sx - reach * 0.28, sy + reach * 0.28), (sx - reach, sy),
                        (sx - reach * 0.28, sy - reach * 0.28))], fill=SPARK)
        if not morph:
            oval(x, y, wide, tall, SHADE)  # a darker rim under the chin
            oval(x, y - tall * 0.045, wide * 0.985, tall * 0.955, BODY)
            oval(x - 46 * across, y - 62 * down, 30 * across, 17 * down, SHINE)
        small = layer.reduce(SHARP)
        image.paste(small, (self._left, 0), small)

        if morph:
            mixed = self._round + (target - self._round) * _ease(morph)
            # Part-way shapes slope gently in places, which would draw a
            # blurred edge: dividing by the slope keeps the edge one width.
            down_slope, across_slope = np.gradient(mixed)
            slope = np.maximum(np.hypot(down_slope, across_slope), 1e-3)
            edge = np.clip((mixed - 0.5) / (slope * EDGE_PIXELS) + 0.5, 0.0, 1.0)
            mask = Image.fromarray((edge * 255).astype(np.uint8), "L")
            if tilt:
                mask = mask.rotate(tilt, Image.BILINEAR)
            size = max(1, round(HEIGHT * scale))
            if size != HEIGHT:
                mask = mask.resize((size, size), Image.BILINEAR)
            # The shapes are made in the middle: move this one to the mascot.
            corner = (round(x - size / 2), round(y - size / 2))
            image.paste(ImageColor.getrgb(BODY), corner + (corner[0] + size, corner[1] + size),
                        mask)

        layer = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        if icon == "ring" and morph >= 1.0 and scene.left is not None:
            # The countdown: the part of the ring already used up goes dark.
            used = 1.0 - min(1.0, max(0.0, scene.left))
            if used > 0.0:
                reach = (RING_RADIUS + 2) * scale
                draw.arc(box(x, y, reach, reach), -90, -90 + 360 * used, fill=USED,
                         width=round((RING_THICK + 4) * scale * SHARP))
            if scene.seconds is not None:
                font = type_at(max(8, round(128 * scale * SHARP)))
                draw.text(((x - self._left) * SHARP, y * SHARP), str(scene.seconds), font=font,
                          fill=INK, anchor="mm")
        look = FACES.get(scene.face, {})
        size = scale * (RADIUS / 118) * max(0.0, 1.0 - morph / FACE_GONE)  # the face shrinks away
        if size > 0.02:
            unit = scale * RADIUS / 118
            across, down = across * size / unit, down * size / unit
            thick = max(1, round(7 * size * SHARP))

            def line(points, width):
                points = [((px - self._left) * SHARP, py * SHARP) for px, py in points]
                draw.line(points, fill=FACE, width=width, joint="curve")
                for px, py in points:
                    draw.ellipse((px - width / 2, py - width / 2, px + width / 2, py + width / 2),
                                 fill=FACE)

            face_x = x + (pose.look[0] + pose.lean[0]) * size
            drop = (pose.look[1] + pose.lean[1] + look.get("down", 0)) * size
            eye_y = y - 14 * down + drop
            for sign, one in ((-1, "left"), (1, "right")):
                centre = face_x + sign * 38 * across
                winking = one == "right" and pose.wink > 0.5
                if look.get("arcs") or winking:  # an eye shut in a smile
                    draw.arc(box(centre, eye_y + 8 * down, 19 * across, 22 * down), 200, 340,
                             fill=FACE, width=max(1, round(9 * size * SHARP)))
                else:
                    wide_open = pose.eyes * look.get("eyes", 1.0) * look.get(one, 1.0)
                    wide_open *= 1.0 + 0.22 * pose.pop
                    if one == "right":
                        wide_open *= 1.0 - pose.wink
                    half = max(3.0 * size, 30 * down * wide_open)
                    oval(centre, eye_y, 13 * across, half, FACE, round_ends=True)
                    if half > 15 * size:  # a point of light: the eye is wet, not painted on
                        oval(centre + 4 * across, eye_y - half * 0.48, 4.6 * size, 4.6 * size,
                             GLINT)
                # Eyelashes: three on the outer side of each eye, following the lid.
                shut = bool(look.get("arcs") or winking)
                lid_wide, lid_tall = (19 * across, 22 * down) if shut else (12.5 * across, half * 0.9)
                lid_y = eye_y + (8 * down if shut else 4 * size)
                for angle in LASHES_SHUT if shut else LASHES:
                    turn = math.radians(-90 + sign * angle)
                    root = (centre + lid_wide * math.cos(turn), lid_y + lid_tall * math.sin(turn))
                    line([root, (root[0] + LASH * size * math.cos(turn),
                                 root[1] + LASH * size * math.sin(turn))],
                         max(1, round(6 * size * SHARP)))
                brow = look.get("brows", {}).get(one)
                if brow:
                    inner, outer, lift = brow
                    top = eye_y - (47 + lift) * down
                    line([(centre - sign * 15 * across, top + inner * down),
                          (centre + sign * 17 * across, top + outer * down)],
                         max(1, round(8 * size * SHARP)))
            # Blush: always there, fuller when she is pleased.
            fuller = 1.15 if look.get("cheeks") else 1.0
            rosy = ImageColor.getrgb(BLUSH) + (150 if look.get("cheeks") else 130,)
            for sign in (-1, 1):
                oval(face_x + sign * 70 * across, y + 28 * down + drop, 18 * across * fuller,
                     10.5 * down * fuller, rosy)
            mouth_y = y + 52 * down + drop / 2
            mouth = look.get("mouth", "smile")
            if pose.mouth >= 0.08:  # talking: a new shape each syllable
                half_wide = 22 * across * pose.shape[0]
                half_tall = (5 + 24 * pose.mouth * pose.shape[1]) * down
                oval(face_x, mouth_y, half_wide, half_tall, FACE, round_ends=True)
                if half_tall > 15 * size:  # open wide: the tongue shows
                    oval(face_x, mouth_y + half_tall * 0.5, half_wide * 0.55, half_tall * 0.36,
                         TONGUE)
                elif pose.shape[0] > 1.2 and half_tall > 8 * size:  # "ee": teeth
                    oval(face_x, mouth_y - half_tall * 0.42, half_wide * 0.72, half_tall * 0.3,
                         GLINT, round_ends=True)
            elif mouth == "flat":
                oval(face_x, mouth_y, 20 * across, 4 * down, FACE, round_ends=True)
            elif mouth == "o":
                oval(face_x, mouth_y, 13 * across, 16 * down, FACE)
            elif mouth == "grin" or pose.grin > 0.55:
                reach = 30 * size * (1.0 if mouth == "grin" else 0.85)
                draw.pieslice(box(face_x, mouth_y - 12 * size, reach, reach), 0, 180, fill=FACE)
                oval(face_x, mouth_y + reach * 0.42, reach * 0.5, reach * 0.24, TONGUE)
            elif mouth == "frown":
                draw.arc(box(face_x, mouth_y + 14 * size, 24 * size, 17 * size), 205, 335,
                         fill=FACE, width=thick)
            else:  # a small smile, wider as it grows into a grin
                broad = 1.0 + 0.5 * pose.grin
                draw.arc(box(face_x, mouth_y - 9 * size, 24 * size * broad, 17 * size * broad),
                         25, 155, fill=FACE, width=thick)
        small = layer.reduce(SHARP)
        image.paste(small, (self._left, 0), small)
        return image.convert("RGBA").tobytes()


class Stage:
    """The host's one video track. Draws the mascot, or a card while `hold` runs."""

    def __init__(self, room, meter: Meter, clock=time.monotonic):
        self._room = room
        self._meter = meter
        self._clock = clock
        self._level = 0.0  # the voice now, fading once it stops
        self._energy = 0.0  # the same, smoothed: drives the wobble
        self._mood = None  # says what the game calls for now: see `follow`
        self._scene = Scene()
        self._icon: str | None = None  # the icon it is, or is turning to or from
        self._morph = 0.0  # 0 the mascot, 1 the icon
        self._card: tuple[str, str] | None = None  # the name card up, or going away
        self._tuck = 0.0  # 0 floating in the middle, 1 small in the corner
        self._grow = 0.0  # 0 not there yet, 1 full size: it pops in at the start
        self._backdrop: Image.Image | None = None  # the winner card, while it shows
        self._backdrop_scene = Scene()
        self._painter = Painter()
        self._held: rtc.VideoFrame | None = None
        self._source: rtc.VideoSource | None = None
        self._publication = None
        self._task: asyncio.Task | None = None

    async def open(self) -> None:
        self._source = rtc.VideoSource(WIDTH, HEIGHT)
        track = rtc.LocalVideoTrack.create_video_track("host", self._source)
        options = rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_CAMERA)
        try:
            self._publication = await self._room.local_participant.publish_track(track, options)
        except BaseException:
            await self._source.aclose()
            self._source = None
            raise
        _stages[id(self._room)] = self
        self._task = asyncio.create_task(self._run())

    def frame(self) -> rtc.VideoFrame:
        """Move the mascot on by one frame and draw it."""
        self._level = max(self._meter.level(), self._level * FALL)
        self._energy += (self._level - self._energy) * FOLLOW
        self._direct()
        scene, moment = self._scene, self._clock()
        now = pose(moment, self._energy, self._level)
        if scene.shake:
            now = replace(now, x=now.x + 5 * math.sin(moment * 43),
                          y=now.y + 3 * math.sin(moment * 37))
        if scene.hop:
            now = replace(now, y=now.y - 22 * abs(math.sin(moment * 6.0)))
        if scene.face == "listening":  # all attention: it stops looking about
            now = replace(now, look=(0.0, 0.0))
        pop = self._grow + 0.35 * math.sin(math.pi * self._grow) * (1 - self._grow)  # overshoots
        # An icon swells as it forms, sways a little, and pulses with the voice.
        pop *= 1.0 + 0.1 * math.sin(math.pi * self._morph) + 0.05 * self._level * self._morph
        tilt = 4.0 * math.sin(moment * 1.7) * self._morph
        data = self._painter.picture(now, self._icon, self._morph, scene=scene, card=self._card,
                                     tuck=self._tuck, grow=pop, base=self._backdrop, tilt=tilt,
                                     sparkle=moment if scene.hop else None)
        return rtc.VideoFrame(WIDTH, HEIGHT, rtc.VideoBufferType.RGBA, data)

    def follow(self, mood) -> None:
        """`mood()` is asked every frame what the tile should show: a Scene,
        the name of an icon (see ICONS), or None for the plain mascot."""
        self._mood = mood

    def _direct(self) -> None:
        """Ask the game what to show and move one step towards it."""
        scene = self._backdrop_scene if self._backdrop is not None else None
        if scene is None:
            try:
                scene = self._mood() if self._mood else None
            except Exception:  # the picture must never trip over the game
                scene = None
        if isinstance(scene, str):
            scene = Scene(icon=scene)
        if not isinstance(scene, Scene):
            scene = Scene()
        wanted = scene.icon if scene.icon in ICONS else None
        self._scene = scene
        self._grow = min(1.0, self._grow + 1.0 / (FPS * POP_SECONDS))
        step = 1.0 / (FPS * MORPH_SECONDS)
        if wanted is not None and (wanted == self._icon or self._morph == 0.0):
            self._icon = wanted
            self._morph = min(1.0, self._morph + step)
        else:  # back to round first, also on the way from one icon to another
            self._morph = max(0.0, self._morph - step)
        step = 1.0 / (FPS * TUCK_SECONDS)
        if scene.name or self._backdrop is not None:
            # A new name swaps in place; the mascot stays tucked between turns.
            self._card = (scene.name, scene.label) if scene.name else None
            self._tuck = min(1.0, self._tuck + step)
        else:
            self._tuck = max(0.0, self._tuck - step)
            if self._tuck == 0.0:
                self._card = None

    async def _run(self) -> None:
        failures = 0
        while True:
            try:
                frame = self._held or self.frame()
                self._source.capture_frame(frame)
                failures = 0
            except asyncio.CancelledError:
                raise
            except Exception:
                failures += 1
                if failures == 1:
                    log.warning("could not draw the host's video tile", exc_info=True)
                if failures > GIVE_UP_FRAMES:
                    log.warning("giving up on the host's video tile")
                    self._retire()
                    return
            await asyncio.sleep(1 / FPS)

    async def hold_card(self, image: Image.Image, seconds: float,
                        scene: Scene | None = None) -> None:
        """Show `image` (the winner card) for `seconds` with the mascot small
        in the corner, wearing `scene`'s face; then go back to the game."""
        self._backdrop, self._backdrop_scene = image, scene or Scene()
        try:
            await asyncio.sleep(seconds)
        finally:
            self._backdrop = None

    async def hold(self, frame: rtc.VideoFrame, seconds: float) -> None:
        """Show `frame` (the winner card) for `seconds`, then go back to the mascot."""
        self._held = frame
        try:
            await asyncio.sleep(seconds)
        finally:
            self._held = None

    async def aclose(self) -> None:
        self._retire()
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        source, self._source = self._source, None
        if source is None:
            return
        publication, self._publication = self._publication, None
        try:
            await source.aclose()
        finally:
            # At job shutdown the room is already disconnected, and an unpublish
            # then never returns: the job would hang until it is killed.
            connected = getattr(self._room, "isconnected", lambda: False)()
            if publication is not None and connected:
                try:
                    await asyncio.wait_for(
                        self._room.local_participant.unpublish_track(publication.sid),
                        UNPUBLISH_SECONDS)
                except Exception:
                    log.debug("could not unpublish the host's video tile", exc_info=True)

    def _retire(self) -> None:
        """Stop being this room's stage, so the winner card publishes its own track."""
        if _stages.get(id(self._room)) is self:
            del _stages[id(self._room)]


def stage_of(room) -> Stage | None:
    """The stage publishing in this room, if `start` set one up."""
    return _stages.get(id(room))


async def start(room, voice_session) -> Stage | None:
    """Publish the host's tile and tap the voice session's audio for it.

    Call after `voice_session.start`. Returns None, with a warning logged, if
    anything fails: the game goes on with the line's default picture.
    """
    stage = None
    try:
        meter = Meter()
        stage = Stage(room, meter)
        # Bounded: the greeting comes after this and has 10 s from bridge_ready.
        await asyncio.wait_for(stage.open(), PUBLISH_SECONDS)
        output = voice_session.output.audio
        if output is None:
            log.warning("no audio output to follow; the host's tile will not move")
        else:
            voice_session.output.audio = LevelTap(output, meter)
        return stage
    except Exception:
        log.warning("could not start the host's video tile", exc_info=True)
        if stage is not None:
            await stage.aclose()
        return None
