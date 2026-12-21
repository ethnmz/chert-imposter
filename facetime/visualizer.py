"""The host's FaceTime video tile: bars that move with the host's voice.

On a FaceTime Video call the host would otherwise show the line's default
picture until the winner card. `start` publishes one camera track for the whole
call and draws the host's own outgoing audio on it. The winner card
(`facetime.camera.show_winner`) is shown on the same track, then the bars return.

The picture is decoration. Nothing here may break the call: `start` returns
None instead of raising, and the audio tap passes every frame on untouched
even if measuring it fails.
"""
import asyncio
import logging
import math
import time
from collections import deque

import numpy as np
from livekit import rtc
from livekit.agents.voice import io
from PIL import Image, ImageColor, ImageDraw, ImageFilter

log = logging.getLogger("facetime.visualizer")

WIDTH, HEIGHT = 960, 540  # same as the winner card, which shares this track
FPS = 12
BARS = 31  # odd: the newest level is the middle bar, older ones move outwards
CHUNK_SECONDS = 0.02
FLOOR_DB, CEILING_DB = -50.0, -8.0
PUBLISH_SECONDS = 2.0  # longest the tile may hold up the greeting
UNPUBLISH_SECONDS = 1.0
GIVE_UP_FRAMES = FPS * 5  # failed frames in a row before the tile stops trying
FALL = 0.82  # how much of a bar's height survives each frame once the voice drops
EDGE, CENTRE = "#05060d", "#141a33"  # background: near-black, lighter in the middle
BAR_COLOURS = ("#4cc9f0", "#7b8cff", "#c77dff")  # left, middle, right
GLOW_SCALE, GLOW_BLUR, GLOW_STRENGTH = 6, 5, 0.55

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


def heights(history, moment: float) -> list[float]:
    """Bar heights from 0 to 1, left to right. The newest level is in the
    middle. A slow ripple keeps the tile alive while the host is quiet."""
    middle = BARS // 2
    bars = []
    for index in range(BARS):
        distance = abs(index - middle)
        level = history[distance] if distance < len(history) else 0.0
        ripple = 0.05 + 0.025 * math.sin(moment * 2.0 + index * 0.55)
        taper = 1.0 - 0.45 * distance / middle  # outer bars are shorter
        bars.append(min(1.0, max(ripple, level * taper)))
    return bars


def _gradient(left: str, middle: str, right: str) -> Image.Image:
    """A full-size picture fading left to right through three colours."""
    stops = [np.array(ImageColor.getrgb(c), dtype=np.float64) for c in (left, middle, right)]
    across = np.linspace(0.0, 2.0, WIDTH)
    row = np.where(across[:, None] < 1.0,
                   stops[0] + (stops[1] - stops[0]) * across[:, None],
                   stops[1] + (stops[2] - stops[1]) * (across[:, None] - 1.0))
    pixels = np.broadcast_to(row.astype(np.uint8), (HEIGHT, WIDTH, 3))
    return Image.fromarray(np.ascontiguousarray(pixels), "RGB")


def backdrop() -> Image.Image:
    """Near-black, a little lighter in the middle. No text: FaceTime crops and
    shrinks the tile, and the bars read at any size."""
    ys, xs = np.mgrid[0:HEIGHT, 0:WIDTH]
    distance = np.hypot((xs - WIDTH / 2) / (WIDTH / 2), (ys - HEIGHT / 2) / (HEIGHT / 2))
    glow = np.clip(1.0 - distance / 1.25, 0.0, 1.0)[..., None] ** 2
    edge, centre = np.array(ImageColor.getrgb(EDGE)), np.array(ImageColor.getrgb(CENTRE))
    return Image.fromarray((edge + (centre - edge) * glow).astype(np.uint8), "RGB")


class Painter:
    """Draws the tile. The parts that never change are made once."""

    def __init__(self):
        self._base = backdrop()
        self._colour = _gradient(*BAR_COLOURS)
        self._small = (WIDTH // GLOW_SCALE, HEIGHT // GLOW_SCALE)

    def picture(self, bars: list[float]) -> bytes:
        """RGBA bytes of the tile: one glowing pill per height, tallest in the middle."""
        shape = Image.new("L", (WIDTH, HEIGHT), 0)
        draw = ImageDraw.Draw(shape)
        # Inside the middle square: FaceTime cuts the sides off in a group call.
        left, right, centre, tallest = 234, 726, HEIGHT // 2, 340
        slot = (right - left) / len(bars)
        width = slot * 0.46
        for index, height in enumerate(bars):
            x = left + slot * index + (slot - width) / 2
            half = max(width / 2, tallest * height / 2)
            draw.rounded_rectangle((x, centre - half, x + width, centre + half), width / 2,
                                   fill=255)
        # The glow is the same shape, blurred small (cheap) and blown back up.
        glow = (shape.resize(self._small, Image.BILINEAR)
                .filter(ImageFilter.GaussianBlur(GLOW_BLUR))
                .resize((WIDTH, HEIGHT), Image.BILINEAR)
                .point(lambda value: int(value * GLOW_STRENGTH)))
        image = self._base.copy()
        image.paste(self._colour, mask=glow)
        image.paste(self._colour, mask=shape)
        return image.convert("RGBA").tobytes()


class Stage:
    """The host's one video track. Draws the bars, or a card while `hold` runs."""

    def __init__(self, room, meter: Meter, clock=time.monotonic):
        self._room = room
        self._meter = meter
        self._clock = clock
        self._history: deque[float] = deque([0.0] * (BARS // 2 + 1), maxlen=BARS // 2 + 1)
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
        """Advance the bars by one frame and draw them."""
        level = max(self._meter.level(), self._history[0] * FALL)
        self._history.appendleft(level)
        data = self._painter.picture(heights(self._history, self._clock()))
        return rtc.VideoFrame(WIDTH, HEIGHT, rtc.VideoBufferType.RGBA, data)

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

    async def hold(self, frame: rtc.VideoFrame, seconds: float) -> None:
        """Show `frame` (the winner card) for `seconds`, then go back to the bars."""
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
