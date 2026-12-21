"""The host's FaceTime video tile: a round mascot that bounces as the host talks.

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
from dataclasses import dataclass

import numpy as np
from livekit import rtc
from livekit.agents.voice import io
from PIL import Image, ImageColor, ImageDraw

log = logging.getLogger("facetime.visualizer")

WIDTH, HEIGHT = 960, 540  # same as the winner card, which shares this track
FPS = 20
CHUNK_SECONDS = 0.02
FLOOR_DB, CEILING_DB = -50.0, -8.0
PUBLISH_SECONDS = 2.0  # longest the tile may hold up the greeting
UNPUBLISH_SECONDS = 1.0
GIVE_UP_FRAMES = FPS * 5  # failed frames in a row before the tile stops trying
FALL = 0.86  # how much of the voice level survives each frame once the voice drops
FOLLOW = 0.3  # how fast the bounce catches up with the voice, per frame
EDGE, CENTRE = "#05060d", "#141a33"  # background: near-black, lighter in the middle

# The mascot. A stand-in until the real one is drawn: change the look here.
BODY, SHINE, FACE, FLOOR = "#ffcf33", "#ffe27a", "#161a2e", "#232a52"
RADIUS = 150
GROUND = 438  # y of the floor it lands on
HOP, HOPS_PER_SECOND = 96, 2.1  # highest jump in pixels, and how often
SQUASH, STRETCH = 0.16, 0.07  # flattening on landing, lengthening in the air
WANDER, SWAY = 34, 22  # slow drift left and right; extra swing while talking
BLINK_EVERY, BLINK_SECONDS = 3.4, 0.16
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
    lift: float  # 0 on the floor to 1 at the top of the highest jump
    eyes: float  # 0 shut to 1 open
    look: tuple[float, float]  # where the eyes point, in pixels from straight ahead
    mouth: float  # 0 closed (a smile) to 1 wide open


def pose(moment: float, energy: float, level: float) -> Pose:
    """The mascot at `moment` seconds. `energy` (0 to 1) is how hard it bounces
    and follows the voice slowly; `level` (0 to 1) is the voice right now and
    opens the mouth. Quiet, it breathes, drifts, looks around and blinks."""
    arc = math.sin(math.pi * ((moment * HOPS_PER_SECOND) % 1.0))  # 0 on the floor, 1 mid-air
    breath = 0.02 * math.sin(moment * 2.4)
    tall = RADIUS * (1.0 + breath + energy * (STRETCH * arc - SQUASH * (1.0 - arc) ** 3))
    wide = RADIUS * RADIUS / tall  # squashed flat it gets wider: same amount of mascot
    height = HOP * energy * arc
    blink = (moment % BLINK_EVERY) / BLINK_SECONDS
    return Pose(
        x=WIDTH / 2 + WANDER * math.sin(moment * 0.6) + SWAY * energy * math.sin(moment * 2.9),
        y=GROUND - height - tall, wide=wide, tall=tall, lift=height / HOP,
        eyes=abs(1.0 - blink) if blink < 2.0 else 1.0,
        look=(16 * (1 - energy) * math.sin(moment * 0.7),
              7 * (1 - energy) * math.sin(moment * 0.45 + 1.0)),
        mouth=min(1.0, max(0.0, level)))


def backdrop() -> Image.Image:
    """Near-black, a little lighter in the middle. No text: FaceTime crops and
    shrinks the tile, and the mascot reads at any size."""
    ys, xs = np.mgrid[0:HEIGHT, 0:WIDTH]
    distance = np.hypot((xs - WIDTH / 2) / (WIDTH / 2), (ys - HEIGHT / 2) / (HEIGHT / 2))
    glow = np.clip(1.0 - distance / 1.25, 0.0, 1.0)[..., None] ** 2
    edge, centre = np.array(ImageColor.getrgb(EDGE)), np.array(ImageColor.getrgb(CENTRE))
    return Image.fromarray((edge + (centre - edge) * glow).astype(np.uint8), "RGB")


class Painter:
    """Draws the tile. The background never changes, so it is made once."""

    def __init__(self):
        self._base = backdrop()
        # Only the middle square is redrawn: FaceTime cuts the sides off in a
        # group call, so the mascot never leaves it.
        self._left = (WIDTH - HEIGHT) // 2

    def picture(self, pose: Pose) -> bytes:
        """RGBA bytes of the tile with the mascot in `pose`."""
        side = HEIGHT * SHARP
        layer = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)

        def oval(x, y, wide, tall, fill, round_ends=False):
            box = [(x - self._left - wide) * SHARP, (y - tall) * SHARP,
                   (x - self._left + wide) * SHARP, (y + tall) * SHARP]
            if round_ends:
                draw.rounded_rectangle(box, min(wide, tall) * SHARP, fill=fill)
            else:
                draw.ellipse(box, fill=fill)

        across, down = pose.wide / 118, pose.tall / 118  # the face squashes with the body
        size = RADIUS / 118
        near = 1.0 - 0.45 * pose.lift  # the patch of floor shrinks as it jumps
        oval(pose.x, GROUND + 8, RADIUS * 0.95 * near, 16 * near, FLOOR)
        oval(pose.x, pose.y, pose.wide, pose.tall, BODY)
        oval(pose.x - 46 * across, pose.y - 62 * down, 30 * across, 17 * down, SHINE)
        eye_x, eye_y = pose.x + pose.look[0], pose.y - 14 * down + pose.look[1]
        for sign in (-1, 1):
            oval(eye_x + sign * 38 * across, eye_y, 13 * across, max(3.0, 30 * down * pose.eyes),
                 FACE, round_ends=True)
        mouth_y = pose.y + 52 * down + pose.look[1] / 2
        if pose.mouth < 0.08:  # quiet: a small smile
            box = [(eye_x - self._left - 24 * size) * SHARP, (mouth_y - 26 * size) * SHARP,
                   (eye_x - self._left + 24 * size) * SHARP, (mouth_y + 8 * size) * SHARP]
            draw.arc(box, 25, 155, fill=FACE, width=round(7 * size * SHARP))
        else:
            oval(eye_x, mouth_y, 22 * across, (5 + 24 * pose.mouth) * down, FACE, round_ends=True)
        image = self._base.copy()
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
        self._energy = 0.0  # the same, smoothed: drives the bounce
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
        data = self._painter.picture(pose(self._clock(), self._energy, self._level))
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
