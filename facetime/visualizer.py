"""The host's FaceTime video tile: a mascot that looks about and talks with the host.

On a FaceTime Video call the host would otherwise show the line's default
picture until the winner card. `start` publishes one camera track for the whole
call and moves the mascot with the host's own outgoing audio. The winner card
(`facetime.camera.show_winner`) is shown on the same track, then the mascot returns.
What she looks like is in `facetime.mascot` and `facetime.mascots`; this module says when
she does what.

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
from functools import lru_cache

import numpy as np
from livekit import rtc
from livekit.agents.voice import io
from PIL import Image, ImageColor, ImageDraw, ImageOps

from facetime.look import ACCENT, INK, PANEL, RAYS, font as type_at
from facetime.mascot import AWAY, FACES, ICONS, LOOKS, Look, Mascot, draw as draw_mascot, lids, \
    look_for, scenery
from facetime.mascots import MELLOW, Character
from facetime.motion import Glide, dice, ease, mix, ramp
from facetime.pages import Page, draw_page
from game.kmk.celebs import photo

log = logging.getLogger("facetime.visualizer")

WIDTH, HEIGHT = 960, 540  # same as the winner card, which shares this track
FPS = 30
CHUNK_SECONDS = 0.02
FLOOR_DB, CEILING_DB = -50.0, -8.0
PUBLISH_SECONDS = 2.0  # longest the tile may hold up the greeting
UNPUBLISH_SECONDS = 1.0
GIVE_UP_FRAMES = FPS * 5  # failed frames in a row before the tile stops trying
FALL = 0.9  # how much of the voice level survives each 1/30 s once the voice drops
LONGEST_STEP = 0.1  # after a stall the mascot moves on by at most this many seconds

RADIUS = 150
MIDDLE = (WIDTH / 2, HEIGHT / 2)
DRIFT = ((3.0, 0.9), (2.0, 1.7))  # she hangs almost still: (pixels, speed), added together
GAZE = 7.5  # how quickly her eyes glide to a new spot, and the ball turns
CHANGE = 15.0  # how quickly she shrinks into an icon, and swells back
MOVE = 9.0  # how quickly she goes to the corner and back
ICON_SECONDS = 1.1  # how long she stays an icon before she is herself again
HELLO_SECONDS = 1.2  # at the start of the call she is herself this long before any icon
GLAD_SECONDS = 1.0  # how long she looks at the dots when someone joins
PARTY_SECONDS = 3.0  # how long she dances in front of the rays when someone wins
DANCE_LEAN, DANCE_LIFT, DANCE_PACE = 13.0, 20.0, 5.2  # degrees, pixels, how fast
RAY_COUNT, RAY_TURN = 12, 0.45  # how many rays, and how fast they turn
SMALL = 0.36  # her size once tucked into the corner beside a name card
CORNER = (WIDTH / 2 + 172, HEIGHT - 86)  # where she tucks to: bottom right of the square
CORNER_ROOM = 154  # height of the strip along the bottom that the tucked mascot needs
TUCK_SECONDS = 0.35  # the name card fading in or out
SWAP_SECONDS = 0.25  # one name turning into the next; the winner card fading in
MARK_SECONDS = 0.35  # the dots and the countdown fading in or out
HALO = 190  # radius of the countdown she wears
LAUGH_LIFT, LAUGH_PACE = 5.0, 11.0  # laughing, she bobs this many pixels, this fast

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


def backdrop(who: Character = MELLOW) -> Image.Image:
    """`who`'s own background, to draw on. No text: FaceTime crops and shrinks the tile,
    and the mascot reads at any size."""
    return _backdrop(who).copy()


@lru_cache(maxsize=8)
def _backdrop(who: Character) -> Image.Image:
    """Its colour, a little lighter in the middle, with its pattern. Made once."""
    behind = who.backdrop
    ys, xs = np.mgrid[0:HEIGHT, 0:WIDTH]
    distance = np.hypot((xs - WIDTH / 2) / (WIDTH / 2), (ys - HEIGHT / 2) / (HEIGHT / 2))
    glow = np.clip(1.0 - distance / 1.25, 0.0, 1.0)[..., None] ** 2
    edge, centre = (np.array(ImageColor.getrgb(c)) for c in (behind.edge, behind.centre))
    image = Image.fromarray((edge + (centre - edge) * glow).astype(np.uint8), "RGB")
    return scenery(image, who, *MIDDLE, RADIUS)


@dataclass(frozen=True)
class Scene:
    """What the tile shows, for one moment of the game."""
    icon: str | None = None  # what she turns into for a moment: a name in ICONS
    hold: bool = False  # stay that icon for as long as the scene lasts
    face: str = "plain"  # her expression: a name in FACES
    name: str | None = None  # whose turn it is: shown on a card, the mascot tucked in a corner
    label: str = ""  # small line above the name: what they are asked for
    clues: tuple[tuple[str, str], ...] = ()  # the round's (player, clue) pairs, on one card
    title: str = ""  # a line beside the photos
    photos: tuple[tuple[int, str], ...] = ()  # (number, celebrity): one fills the card, three share it
    dots: tuple[int, int] | None = None  # (done, of): a row of dots along the bottom
    left: float | None = None  # part of the time still left, 1 to 0: a ring round the mascot
    seconds: int | None = None  # the seconds left, shown with that ring
    shake: bool = False  # suspense: her eyes are restless
    hop: bool = False  # someone won: she dances, with rays turning behind her
    hush: bool = False  # a sound effect is playing: the mascot isn't talking, so she keeps still
    page: Page | None = None  # text that fills the tile, with no mascot: nothing else is shown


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


def _plain(text: str) -> str:
    """`text` without emoji, which the tile's typeface doesn't have."""
    kept = "".join(c for c in text if ord(c) < 0x2190 or 0x2E80 <= ord(c) < 0xE000)
    return " ".join(kept.split()) or "..."


def clue_board(clues) -> Image.Image:
    """A round's clues, one short line each, as a picture the size of the square."""
    card = Image.new("RGBA", (HEIGHT, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card)
    row = min(82, 324 // max(1, len(clues)))
    middle, half = 216, (row * len(clues) + 20) / 2
    draw.rounded_rectangle((36, middle - half, HEIGHT - 36, middle + half), 40, fill=PANEL + (255,))
    for index, (name, clue) in enumerate(clues):
        y = middle - half + 10 + row * (index + 0.5)
        text, font = _fit(draw, _plain(name), round(row * 0.44), 126, 18)
        draw.text((60, y), text, font=font, fill=ACCENT, anchor="lm")
        text, font = _fit(draw, _plain(clue), round(row * 0.62), 280, 22)
        draw.text((200, y), text, font=font, fill=INK, anchor="lm")
    return card


def _two_lines(draw, text: str, size: int, width: int, smallest: int = 22):
    """The font and lines for a name: on two lines if one would make it much smaller."""
    words = text.split()
    splits = [[text]] + [[" ".join(words[:i]), " ".join(words[i:])] for i in range(1, len(words))]
    best = {}
    for lines in splits:
        longest = max(lines, key=lambda line: draw.textlength(line, font=type_at(size)))
        best[tuple(lines)] = _fit(draw, longest, size, width, smallest)[1]
    one = best[text,]
    if one.size >= size * 0.8 or len(best) == 1:
        return one, [_fit(draw, text, one.size, width, smallest)[0]]
    lines = max(list(best)[1:], key=lambda key: best[key].size)
    return best[lines], [_fit(draw, line, best[lines].size, width, smallest)[0] for line in lines]


def _photo(card, box, number: int, name: str, corner: int = 30) -> None:
    """A celebrity's photo, filling `box`, with the number to text in its corner."""
    left, top, right, bottom = box
    draw, size = ImageDraw.Draw(card), (right - left, bottom - top)
    draw.rounded_rectangle(box, corner, fill=PANEL + (255,))
    if path := photo(name):
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), corner, fill=255)
        with Image.open(path) as picture:
            card.paste(ImageOps.fit(picture.convert("RGB"), size, Image.LANCZOS,
                                    centering=(0.5, 0.38)), (left, top), mask)
    draw.ellipse((left + 10, top + 10, left + 62, top + 62), fill=ACCENT)
    draw.text((left + 36, top + 36), str(number), font=type_at(36), fill=PANEL, anchor="mm")


def photo_board(photos, title: str = "") -> Image.Image:
    """The celebrities of a round, as a picture the size of the square. One of them gets all
    of it. Three get a corner each, and the mascot has the fourth, under the `title`."""
    card = Image.new("RGBA", (HEIGHT, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card)
    if len(photos) == 1:
        number, name = photos[0]
        _photo(card, (36, 30, HEIGHT - 36, 392), number, name, 44)
        draw.rounded_rectangle((36, 402, 374, 510), 36, fill=PANEL + (255,))
        font, lines = _two_lines(draw, name, 60, 300, 26)
        size = min(font.size, 46) if len(lines) > 1 else font.size
        for index, line in enumerate(lines):
            draw.text((205, 456 + (index - (len(lines) - 1) / 2) * size), line,
                      font=type_at(size), fill=INK, anchor="mm")
        return card
    side, strip = 228, 58
    for index, (number, name) in enumerate(photos[:3]):
        x, y = 36 + index % 2 * (side + 12), 30 + index // 2 * (side + 14)
        _photo(card, (x, y, x + side, y + side), number, name)
        font, lines = _two_lines(draw, name, 32, side - 24)
        high = strip if len(lines) > 1 else 42
        draw.rounded_rectangle((x, y + side - high, x + side, y + side), 22, fill=PANEL + (255,))
        for row, line in enumerate(lines):
            size = min(font.size, 27) if len(lines) > 1 else font.size
            draw.text((x + side / 2, y + side - high / 2 + (row - (len(lines) - 1) / 2) * size),
                      line, font=type_at(size), fill=INK, anchor="mm")
    if title:
        font, lines = _two_lines(draw, _plain(title), 40, 210)
        for row, line in enumerate(lines):
            draw.text((390, 322 + (row - (len(lines) - 1) / 2) * font.size * 1.1), line, font=font,
                      fill=INK, anchor="mm")
    return card


def _eye(half_wide: float, half_tall: float, arch: float) -> list[tuple[float, float]]:
    """An eye's outline round (0, 0): tall and rounded, or bent into a smile."""
    points = []
    for step in range(36):
        turn = step * math.pi / 18
        cos, sin = math.cos(turn), math.sin(turn)
        across = math.copysign(abs(cos) ** 0.72, cos)
        points.append((half_wide * across,
                       half_tall * math.copysign(abs(sin) ** 0.72, sin)
                       - arch * (14 * (1 - across * across) - 1)))
    return points


def _mix(a: float, b: float, share: float) -> float:
    return a + (b - a) * share


class Painter:
    """Draws the tile. The name cards are made once."""

    def __init__(self):
        # Only the middle square is redrawn: FaceTime cuts the sides off in a
        # group call, so nothing is ever drawn outside it.
        self._left = (WIDTH - HEIGHT) // 2
        self._cards: dict[tuple, Image.Image] = {}
        ys, xs = np.mgrid[0:HEIGHT, 0:WIDTH]
        across, down = xs + 0.5 - MIDDLE[0], ys + 0.5 - MIDDLE[1]
        self._far = np.hypot(across, down).astype(np.float32)
        # Which way each pixel lies from the middle, in 4096ths of a turn.
        self._way = (np.arctan2(down, across) / (2 * math.pi) * 4096).astype(np.int32) & 4095

    def _card(self, name, label: str) -> Image.Image:
        """The card for a name or, given a round's (player, clue) pairs, for its clues.
        Given (number, celebrity) pairs, for their photos, with `label` beside them."""
        if (name, label) not in self._cards:
            if len(self._cards) > 32:
                self._cards.clear()
            if isinstance(name, str):
                drawn = name_card(name, label)
            else:
                drawn = photo_board(name, label) if isinstance(name[0][0], int) else clue_board(name)
            self._cards[name, label] = drawn
        return self._cards[name, label]

    def picture(self, mascot: Mascot, *, scene: Scene | None = None,
                card: tuple[str, str] | None = None, tuck: float = 0.0,
                base: Image.Image | None = None, marks: float = 1.0, halo: float = 0.0,
                old_card: tuple[str, str] | None = None, swap: float = 1.0) -> bytes:
        """RGBA bytes of the tile with `mascot` on it.

        `card`, a (name, label) or (clues, title) pair, shows as `tuck` goes from 0 to 1, coming
        from `old_card` as `swap` does. `scene` gives the dots and the countdown,
        faded by `marks`; `halo` from 0 to 1 puts the countdown round the
        mascot. `base` replaces the background (the winner card).
        """
        scene = scene or Scene()
        tucked = ease(tuck)
        image = (base or _backdrop(mascot.who)).copy()
        if card and tucked > 0.0:
            panel = self._card(*card)
            if old_card and swap < 1.0:
                panel = Image.blend(self._card(*old_card), panel, ease(swap))
            see = panel.getchannel("A").point(lambda value: int(value * tucked * 0.94))
            image.paste(panel, (self._left, round(-24 * (1.0 - tucked))), see)
        if mascot.party > 0.0 and tucked < 1.0:  # gone once a card is up: it would be hard to read
            self._rays(image, mascot.moment, mascot.party, 1.0 - tucked,
                       mascot.who.backdrop.light)
        if scene.dots and marks > 0.0:
            self._dots(image, scene.dots, marks * (1.0 - tucked), mascot.who)
        if mascot.size > 0.01:
            if halo > 0.0 and scene.left is not None:
                self._countdown(image, mascot, scene, halo)
            picture, corner = draw_mascot(mascot, RADIUS)
            image.paste(picture, corner, picture)
            if halo > 0.0 and scene.left is not None:
                self._badge(image, mascot, scene, halo)
        return image.convert("RGBA").tobytes()

    def _overlay(self, image, box, drawing, see: float = 1.0) -> None:
        """`drawing` done at three times the size over `box` of the tile, then laid on it."""
        left, top, right, bottom = (int(value) for value in box)
        layer = Image.new("RGBA", ((right - left) * 3, (bottom - top) * 3), (0, 0, 0, 0))
        drawing(ImageDraw.Draw(layer), lambda x, y: ((x - left) * 3, (y - top) * 3))
        layer = layer.reduce(3)
        mask = layer if see >= 1.0 else layer.getchannel("A").point(lambda v: int(v * see))
        image.paste(layer, (left, top), mask)

    def _rays(self, image, moment: float, grown: float, see: float, light: str) -> None:
        """Rays behind her, turning slowly, that shoot out as `grown` goes from 0 to 1.
        They fill the whole tile, as the background does."""
        turns = np.arange(4096) / 4096 - moment * RAY_TURN / (2 * math.pi)
        apart = np.abs((turns * RAY_COUNT) % 1.0 - 0.5) / RAY_COUNT * 360  # degrees off a ray's middle
        which = np.floor(turns * RAY_COUNT) % 2
        tip = np.clip(grown * (math.hypot(*MIDDLE) + 1) - self._far, 0.0, 1.0) if grown < 1.0 else None
        for index, (colour, strength) in enumerate(zip((RAYS[0], light), (1.0, 0.9))):
            edge = np.clip((7.5 - apart) / 0.3 + 0.5, 0.0, 1.0) * (which == index)
            mask = (edge * 255 * strength * see).astype(np.uint8)[self._way]
            if tip is not None:
                mask = (mask * tip).astype(np.uint8)
            image.paste(ImageColor.getrgb(colour), (0, 0), Image.fromarray(mask))

    def _dots(self, image, dots, see: float, who: Character) -> None:
        """One dot per player; each swells and fills as they come in."""
        done, total = dots[0], max(1, min(8, dots[1]))
        idle, full = (ImageColor.getrgb(colour) for colour in
                      (who.backdrop.idle or who.backdrop.light, who.body))

        def drawing(draw, at):
            for index in range(total):
                fill = min(1.0, max(0.0, done - index))
                x, y = at(MIDDLE[0] + (index - (total - 1) / 2) * 40, HEIGHT - 26)
                reach = 3 * (11 + 3 * fill)
                colour = tuple(round(mix(a, b, fill)) for a, b in zip(idle, full))
                draw.ellipse((x - reach, y - reach, x + reach, y + reach), fill=colour)
        half = total * 20 + 8
        self._overlay(image, (MIDDLE[0] - half, HEIGHT - 50, MIDDLE[0] + half, HEIGHT), drawing,
                      see)

    def _countdown(self, image, mascot: Mascot, scene: Scene, halo: float) -> None:
        """The countdown she wears: a ring that draws itself round her, then runs down."""
        radius, thick = HALO * mascot.size, 12 * mascot.size
        left = min(1.0, max(0.0, scene.left)) * ease(halo)

        def drawing(draw, at):
            x, y = at(mascot.x, mascot.y)
            box = [x - 3 * radius, y - 3 * radius, x + 3 * radius, y + 3 * radius]
            draw.arc(box, 0, 360, fill=ImageColor.getrgb(mascot.who.backdrop.edge) + (200,),
                     width=round(3 * thick))
            if left > 0.0:
                colour = self._time_colour(scene)
                draw.arc(box, -90, -90 + 360 * left, fill=colour, width=round(3 * thick))
                for turn in (0.0, left):  # round ends
                    angle = 2 * math.pi * turn - math.pi / 2
                    cx = x + (3 * radius - 1.5 * thick) * math.cos(angle)
                    cy = y + (3 * radius - 1.5 * thick) * math.sin(angle)
                    end = 1.5 * thick
                    draw.ellipse((cx - end, cy - end, cx + end, cy + end), fill=colour)
        reach = math.ceil(radius) + 4
        self._overlay(image, (max(self._left, mascot.x - reach), max(0, mascot.y - reach),
                              min(self._left + HEIGHT, mascot.x + reach),
                              min(HEIGHT, mascot.y + reach)), drawing, ease(halo))

    @staticmethod
    def _time_colour(scene: Scene):
        late = scene.seconds is not None and scene.seconds <= 5
        return ImageColor.getrgb(ACCENT if late else INK) + (255,)

    def _badge(self, image, mascot: Mascot, scene: Scene, halo: float) -> None:
        """The seconds left, on a badge at her side."""
        if scene.seconds is None:
            return
        away, size = HALO * mascot.size * 0.7, 40 * mascot.size * ease(halo)
        cx, cy = mascot.x + away, mascot.y + away

        def drawing(draw, at):
            x, y = at(cx, cy)
            reach = 3 * size
            draw.ellipse((x - reach, y - reach, x + reach, y + reach), fill=PANEL + (255,))
            draw.text((x, y), str(scene.seconds), fill=self._time_colour(scene), anchor="mm",
                      font=type_at(max(8, round(3 * 1.15 * size))))
        if size > 2:
            self._overlay(image, (cx - size - 2, cy - size - 2, cx + size + 2, cy + size + 2),
                          drawing)


class Stage:
    """The host's one video track. Draws the mascot, or a card while `hold` runs."""

    def __init__(self, room, meter: Meter, clock=time.monotonic, who: Character = MELLOW):
        self.who = who  # may be changed while she is on screen
        _backdrop(who)  # ready before the first frame
        self._room = room
        self._meter = meter
        self._clock = clock
        self._last: float | None = None  # when the last frame was drawn
        self._age = 0.0  # seconds she has been on screen
        self._level = 0.0  # the voice now, fading once it stops
        self._voice = Glide(0.0, 24.0)  # the same, smoothed
        self._mood = None  # says what the game calls for now: see `follow`
        self._scene = Scene()
        # Where she is.
        self._x, self._y = Glide(MIDDLE[0], MOVE), Glide(MIDDLE[1], MOVE)
        self._size = Glide(0.0, CHANGE * 0.7)  # 0 not there yet: she grows in at the start
        # Where she looks.
        self._look = {name: Glide(getattr(FACES["plain"][0], name), GAZE) for name in LOOKS}
        self._turn = Glide(AWAY, GAZE)  # 0 facing us; she comes round as she appears
        self._hidden = False  # turned away to be an icon
        self._seen: tuple | None = None  # the look she is on
        self._blinked = -9.0  # when she last blinked
        self._glad = -9.0  # when someone last joined
        # What she is turning into.
        self._icon: str | None = None  # the icon she is, or is turning to or from
        self._asked: str | None = None  # the icon the game calls for
        self._stay = 0.0  # seconds she will still be that icon
        self._core = [Glide(0.0, CHANGE), Glide(0.0, CHANGE), Glide(1.0, CHANGE)]
        self._shape = Glide(0.0, CHANGE)  # how far her outline has changed
        self._rest = Glide(0.0, CHANGE)  # how much of the rest of the icon is out
        # The celebration.
        self._won = False
        self._party_at = -99.0
        self._party = 0.0
        self._laugh = 0.0  # how much she is bobbing with laughter
        # What goes with her.
        self._card: tuple[str, str] | None = None  # the name card up, or going away
        self._old_card: tuple[str, str] | None = None  # the one it replaced
        self._swap = 1.0  # 0 to 1: from the old name to this one
        self._tuck = 0.0  # 0 in the middle, 1 small in the corner
        self._tucking = False
        self._dots: tuple[int, int] | None = None  # the dots up, or fading
        self._filled = Glide(0.0, 9.0)  # how many of them are full
        self._marks = 0.0  # how visible the dots are
        self._time: tuple[float, int | None] | None = None  # the countdown up, or fading
        self._halo = 0.0  # how visible it is round her
        self._backdrop: Image.Image | None = None  # the winner card, while it shows
        self._backdrop_scene = Scene()
        self._behind: Image.Image | None = None  # the winner card, also while it fades
        self._fade = 0.0
        self._painter = Painter()
        self._page: Page | None = None  # the page of text up now
        self._page_image: Image.Image | None = None
        self._page_from: Image.Image | None = None  # what it fades in from
        self._page_fade = 0.0
        self._page_frame: rtc.VideoFrame | None = None  # once it has faded in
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
        """Move the mascot on by the time that has passed and draw it."""
        moment = self._clock()
        dt = moment - self._last if self._last is not None else 0.0
        self._last = moment
        dt = min(LONGEST_STEP, dt) if dt > 0 else 1.0 / FPS
        self._age += dt
        self._level = max(self._meter.level(), self._level * FALL ** (dt * 30))
        self._direct(dt)
        if self._scene.page is not None:
            return self._read(self._scene.page, dt)
        self._page = self._page_image = self._page_frame = None
        if self._scene.hush:
            self._level = 0.0
        voice = min(1.0, max(0.0, self._voice.step(self._level, dt)))

        self._tuck_in(dt)
        drift = [sum(far * math.sin(moment * speed + late) for far, speed in DRIFT)
                 for late in (0.0, 1.3)]
        size = self._size.step(SMALL if self._tucking else 1.0, dt)
        x = self._x.step(CORNER[0] if self._tucking else MIDDLE[0], dt) + drift[0] * size
        y = self._y.step(CORNER[1] if self._tucking else MIDDLE[1], dt) + drift[1] * size
        self._laugh = ramp(self._laugh, 1.0 if self._scene.face == "laughing" else 0.0, dt, 0.3)
        y -= LAUGH_LIFT * size * ease(self._laugh) * (0.5 - 0.5 * math.cos(moment * LAUGH_PACE))
        look = self._glance(moment, dt)
        self._celebrate(moment, dt)
        dance = math.sin(moment * DANCE_PACE) * ease(self._party)
        y -= DANCE_LIFT * size * abs(dance)
        mascot = Mascot(
            x=x, y=y, size=max(0.0, size), look=look, open=lids(moment - self._blinked),
            turn=self._turn.value, tumble=DANCE_LEAN * dance, icon=self._icon,
            grown=self._shape.value, core=tuple(part.value for part in self._core),
            rest=min(1.0, max(0.0, self._rest.value)),
            party=ease(self._party),
            seconds=self._time[1] if self._time and self._icon == "ring" else None,
            voice=voice, moment=moment, who=self.who)

        filled = self._filled.step(self._dots[0] if self._dots else 0.0, dt)
        left, seconds = self._time or (None, None)
        shown = replace(self._scene, dots=(filled, self._dots[1]) if self._dots else None,
                        left=left, seconds=seconds)
        base = self._behind
        if base is not None and self._fade < 1.0:
            base = Image.blend(_backdrop(self.who), base, ease(self._fade))
        data = self._painter.picture(mascot, scene=shown, card=self._card, tuck=self._tuck,
                                     base=base, marks=ease(self._marks), halo=self._halo,
                                     old_card=self._old_card, swap=self._swap)
        return rtc.VideoFrame(WIDTH, HEIGHT, rtc.VideoBufferType.RGBA, data)

    def become(self, who: Character, mood) -> None:
        """Another game's mascot, background and scenes, in the middle of a call."""
        _backdrop(who)  # ready before it is needed
        self.who = who
        self.follow(mood)

    def _read(self, page: Page, dt: float) -> rtc.VideoFrame:
        """A page of text on the background. Drawn once: it may be up for minutes."""
        if page != self._page:
            self._page_from = self._page_image or _backdrop(self.who)
            self._page, self._page_image = page, draw_page(backdrop(self.who), page)
            self._page_fade, self._page_frame = 0.0, None
        if self._page_frame is not None:
            return self._page_frame
        self._page_fade = ramp(self._page_fade, 1.0, dt, SWAP_SECONDS)
        if page.shares:  # the bars grow
            image = draw_page(backdrop(self.who), page, ease(self._page_fade))
        else:
            image = Image.blend(self._page_from, self._page_image, ease(self._page_fade))
        frame = rtc.VideoFrame(WIDTH, HEIGHT, rtc.VideoBufferType.RGBA,
                               image.convert("RGBA").tobytes())
        if self._page_fade >= 1.0:
            self._page_frame = frame
        return frame

    def follow(self, mood) -> None:
        """`mood()` is asked every frame what the tile should show: a Scene,
        the name of an icon (see ICONS), or None for the plain mascot."""
        self._mood = mood

    def _direct(self, dt: float) -> None:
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
        self._scene = scene
        self._reshape(scene.icon if scene.icon in ICONS else None, dt)
        self._mark(scene, dt)
        self._deal(scene, dt)

    # -- the mascot ----------------------------------------------------------------

    def _glance(self, moment: float, dt: float) -> Look:
        """Her eyes: they glide from look to look, and she blinks as they set off."""
        scene = self._scene
        if moment - self._glad < GLAD_SECONDS:  # someone is in: she looks at their dot
            seen, look = "glad", Look(0, 15, 0, tall=0.4, wide=0.27, smile=0.05, broad=0.16,
                                lower=0.1)
        elif self._tucking and (scene.face == "listening" or scene.clues or scene.photos):  # up at the card
            seen, look = "card", Look(-20, -15, 5, tall=0.41, wide=0.25, broad=0.14)
        else:
            face = "laughing" if scene.hop and self._party > 0.0 else scene.face
            slot, look = look_for(face, moment * (1.35 if scene.shake else 1.0))
            seen = (face, slot)
        if seen != self._seen:
            self._seen, self._blinked = seen, moment
        elif moment - self._blinked > 2.4 + 1.6 * dice(math.floor(moment / 2), 8.0):
            self._blinked = moment
        return Look(**{name: glide.step(getattr(look, name), dt)
                       for name, glide in self._look.items()})

    def _tuck_in(self, dt: float) -> None:
        """She rolls to the corner when a card comes up, and rolls back after it."""
        tucking = self._card_up()
        if tucking != self._tucking:
            self._tucking = tucking
            if abs(self._turn.value) < 90:
                self._turn.jump(self._turn.value + (-360 if tucking else 360))

    def _card_up(self) -> bool:
        return bool(self._scene.name or self._scene.clues or self._scene.photos) or self._backdrop is not None

    def _reshape(self, wanted: str | None, dt: float) -> None:
        """Turn into an icon for a moment when the game first calls for it, then
        back into herself, however long the game stays where it is."""
        if wanted != self._asked:
            self._asked, self._stay = wanted, ICON_SECONDS
        if self._stay <= 0.0 or self._age < HELLO_SECONDS:
            wanted = None
        if wanted != self._icon and self._rest.value < 0.06 \
                and (self._shape.value < 0.02 or wanted and not ICONS[self._icon].shape):
            self._icon = wanted
        be = wanted is not None and wanted == self._icon
        icon = ICONS.get(wanted)
        for part, target in zip(self._core, icon.core if icon else (0.0, 0.0, 1.0)):
            part.step(target, dt)
        self._shape.step(1.0 if be else 0.0, dt)
        # The rest comes out once she is small enough to be a part of it.
        small = be and (self._shape.value > 0.6 if icon.shape
                        else self._core[2].value < icon.core[2] + 0.35)
        self._rest.step(1.0 if small else 0.0, dt)
        if wanted is not None:  # her face goes out of sight round one side...
            self._hidden = True
            self._turn.step(-180.0 if wanted == "ring" else -AWAY, dt,
                            GAZE if wanted == "ring" else CHANGE)
            if be and self._rest.value > 0.95 and not self._scene.hold:
                self._stay -= dt
        else:
            if self._hidden and self._turn.value < -90.0:  # ... and comes back round the other
                self._turn.jump(self._turn.value + 360.0 if self._icon == "ring" else 150.0)
            self._hidden = False
            self._turn.step(0.0, dt)

    def _celebrate(self, moment: float, dt: float) -> None:
        """Someone won: she dances from side to side in front of the rays."""
        won = self._scene.hop
        if won and not self._won and moment - self._party_at > PARTY_SECONDS:
            self._party_at = moment
        self._won = won
        since = moment - self._party_at if won else 99.0
        self._party = ramp(self._party, 1.0 if since < PARTY_SECONDS else 0.0, dt, 0.6)

    # -- what goes with her ----------------------------------------------------------

    def _mark(self, scene: Scene, dt: float) -> None:
        """The dots and the countdown: they stay for as long as they are true."""
        if scene.dots:
            if self._dots and self._marks > 0.0 and scene.dots[0] > self._dots[0]:
                self._glad = self._clock()  # someone is in
            elif not self._dots:
                self._filled.jump(scene.dots[0])
            self._dots = scene.dots
        self._marks = ramp(self._marks, 1.0 if scene.dots else 0.0, dt, MARK_SECONDS)
        if self._marks == 0.0:
            self._dots = None
        if scene.left is not None:
            self._time = (scene.left, scene.seconds)
        worn = scene.left is not None and self._stay <= 0.0
        self._halo = ramp(self._halo, 1.0 if worn else 0.0, dt, MARK_SECONDS)
        if scene.left is None and self._halo == 0.0 and self._icon != "ring":
            self._time = None

    def _deal(self, scene: Scene, dt: float) -> None:
        """The name card, with the mascot in the corner beside it, and the winner card."""
        self._swap = min(1.0, self._swap + dt / SWAP_SECONDS)
        if self._card_up():
            # A new name takes over in place; the mascot stays tucked between turns.
            card = ((scene.name, scene.label) if scene.name
                    else (scene.clues or scene.photos, scene.title)
                    if scene.clues or scene.photos else None)
            if card != self._card:
                self._old_card, self._card, self._swap = self._card, card, 0.0
                self._blinked = self._clock()
            self._tuck = ramp(self._tuck, 1.0, dt, TUCK_SECONDS)
        else:
            self._tuck = ramp(self._tuck, 0.0, dt, TUCK_SECONDS)
            if self._tuck == 0.0:
                self._card = self._old_card = None
        if self._backdrop is not None:
            self._behind = self._backdrop
        self._fade = ramp(self._fade, 1.0 if self._backdrop is not None else 0.0, dt,
                          SWAP_SECONDS)
        if self._fade == 0.0:
            self._behind = None

    async def _run(self) -> None:
        failures = 0
        due = time.monotonic()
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
            # Frames go out on a steady beat, whatever each one took to draw. One
            # that is late is not made up for: that would look like a skip.
            due = max(due + 1 / FPS, time.monotonic() - 1 / FPS)
            await asyncio.sleep(max(0.004, due - time.monotonic()))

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


async def start(room, voice_session, who: Character = MELLOW, mood=None) -> Stage | None:
    """Publish the host's tile, with `who` on it, and tap the voice session's audio for it.

    `mood` is what to show from the first frame, if it isn't the mascot: see `Stage.follow`.
    Call after `voice_session.start`. Returns None, with a warning logged, if
    anything fails: the game goes on with the line's default picture.
    """
    stage = None
    try:
        meter = Meter()
        stage = Stage(room, meter, who=who)
        stage.follow(mood)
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
