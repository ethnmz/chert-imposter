import asyncio
import math
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from livekit import rtc
from livekit.agents.voice import io

from facetime import camera, visualizer
from facetime.visualizer import HEIGHT, WIDTH, LevelTap, Meter, Stage

RATE = 24000


def audio(amplitude, seconds=0.1, rate=RATE, channels=1):
    count = int(rate * seconds)
    wave = (amplitude * np.sin(np.arange(count) * 2 * np.pi * 220 / rate)).astype(np.int16)
    data = np.repeat(wave, channels).tobytes()
    return rtc.AudioFrame(data=data, sample_rate=rate, num_channels=channels,
                          samples_per_channel=count)


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class Sink(io.AudioOutput):
    """The bottom of the chain: records what reaches it."""

    def __init__(self):
        super().__init__(label="Sink", capabilities=io.AudioOutputCapabilities(pause=True))
        self.frames, self.flushed, self.cleared = [], 0, 0

    async def capture_frame(self, frame):
        await super().capture_frame(frame)
        self.frames.append(frame)

    def flush(self):
        super().flush()
        self.flushed += 1

    def clear_buffer(self):
        self.cleared += 1


def room():
    participant = AsyncMock()
    participant.publish_track.return_value = NS(sid="tile")
    return NS(local_participant=participant, isconnected=lambda: True)


def test_loudness_is_zero_for_silence_and_rises_with_volume():
    quiet = visualizer.loudness(np.full(480, 300, dtype=np.int16))
    loud = visualizer.loudness(np.full(480, 12000, dtype=np.int16))
    assert visualizer.loudness(np.zeros(480, dtype=np.int16)) == 0.0
    assert visualizer.loudness(np.array([], dtype=np.int16)) == 0.0
    assert 0.0 < quiet < loud <= 1.0
    assert visualizer.loudness(np.full(480, 32767, dtype=np.int16)) == 1.0


def test_meter_reports_audio_when_it_plays_not_when_it_arrives():
    clock = Clock()
    meter = Meter(clock)
    meter.push(audio(12000, seconds=0.2))  # arrives all at once, plays over 0.2 s
    meter.push(audio(0, seconds=0.2))      # then 0.2 s of silence
    assert meter.level() > 0.5             # the first chunk is playing now
    clock.now += 0.1
    assert meter.level() > 0.5             # still inside the loud part
    clock.now += 0.2
    meter.level()                          # drain the last loud chunks
    clock.now += 0.05
    assert meter.level() == 0.0            # now inside the silence
    clock.now += 5
    meter.level()
    assert meter.level() == 0.0            # nothing left


def test_meter_handles_stereo_and_other_sample_rates():
    clock = Clock()
    meter = Meter(clock)
    meter.push(audio(12000, seconds=0.1, rate=48000, channels=2))
    clock.now += 0.09
    assert meter.level() > 0.5
    clock.now += 0.02
    assert meter.level() == 0.0  # 0.1 s of audio lasts 0.1 s whatever its format


def test_meter_clear_forgets_audio_that_will_never_play():
    clock = Clock()
    meter = Meter(clock)
    meter.push(audio(12000, seconds=1.0))
    meter.clear()
    clock.now += 0.5
    assert meter.level() == 0.0


@pytest.mark.asyncio
async def test_the_tap_passes_every_frame_flush_and_clear_to_the_real_output():
    sink, meter = Sink(), Meter()
    tap = LevelTap(sink, meter)
    frame = audio(12000)
    await tap.capture_frame(frame)
    tap.flush()
    tap.clear_buffer()
    inner = tap.next_in_chain.next_in_chain  # the chain wraps a bare sink in a proxy
    assert inner is sink and sink.frames == [frame]
    assert sink.flushed == 1 and sink.cleared == 1
    assert tap.captured_playout_segments == 1
    assert meter.level() == 0.0  # clear_buffer dropped what was queued


@pytest.mark.asyncio
async def test_the_tap_still_plays_audio_when_measuring_fails():
    sink = Sink()
    meter = MagicMock()
    meter.push.side_effect = ValueError("bad frame")
    frame = audio(12000)
    await LevelTap(sink, meter).capture_frame(frame)
    assert sink.frames == [frame]


def moments(seconds=12.0, step=0.01):
    return [index * step for index in range(int(seconds / step))]


def test_the_mascot_floats_around_whether_or_not_the_host_talks():
    for energy in (0.0, 1.0):
        poses = [visualizer.pose(moment, energy, energy) for moment in moments(60.0, 0.05)]
        xs, ys = [pose.x for pose in poses], [pose.y for pose in poses]
        assert max(xs) - min(xs) > 100 and max(ys) - min(ys) > 80


def test_the_mascot_moves_smoothly_from_frame_to_frame():
    step = 1 / visualizer.FPS
    for index in range(60 * visualizer.FPS):
        a, b = visualizer.pose(index * step, 1.0, 1.0), visualizer.pose((index + 1) * step, 1.0, 1.0)
        assert math.hypot(b.x - a.x, b.y - a.y) < 4  # floating, never jumping


def test_the_mascot_wobbles_only_while_the_host_talks_and_keeps_its_size():
    quiet = [visualizer.pose(moment, 0.0, 0.0) for moment in moments()]
    loud = [visualizer.pose(moment, 1.0, 1.0) for moment in moments()]
    spread = lambda poses: max(p.tall for p in poses) - min(p.tall for p in poses)
    assert spread(loud) > 2 * spread(quiet)
    assert all(pose.mouth == 0.0 for pose in quiet) and all(pose.mouth == 1.0 for pose in loud)
    for pose in loud:  # flatter means wider: it never grows or shrinks
        assert pose.wide * pose.tall == pytest.approx(visualizer.RADIUS ** 2)


@pytest.mark.parametrize("energy", [0.0, 0.5, 1.0])
def test_the_mascot_never_leaves_the_square_facetime_shows(energy):
    side = (WIDTH - HEIGHT) // 2
    for moment in moments(60.0, 0.05):
        pose = visualizer.pose(moment, energy, energy)
        assert side <= pose.x - pose.wide and pose.x + pose.wide <= WIDTH - side
        assert 0 <= pose.y - pose.tall and pose.y + pose.tall <= HEIGHT


def test_the_mascot_blinks_now_and_then_and_looks_around_only_when_quiet():
    quiet = [visualizer.pose(moment, 0.0, 0.0) for moment in moments()]
    shut = [pose for pose in quiet if pose.eyes < 0.2]
    assert shut and len(shut) < len(quiet) / 10
    assert all(0.0 <= pose.eyes <= 1.0 for pose in quiet)
    assert max(abs(pose.look[0]) for pose in quiet) > 10
    assert all(visualizer.pose(moment, 1.0, 1.0).look == (0.0, 0.0) for moment in moments(2.0))


def test_the_mascot_is_the_same_for_the_same_moment_and_voice():
    assert visualizer.pose(3.21, 0.4, 0.7) == visualizer.pose(3.21, 0.4, 0.7)


def test_the_voice_level_is_kept_between_nothing_and_full():
    assert visualizer.pose(1.0, 0.5, 4.0).mouth == 1.0
    assert visualizer.pose(1.0, 0.5, -1.0).mouth == 0.0


def test_a_frame_is_the_size_of_the_winner_card_and_changes_with_the_voice():
    clock = Clock()
    meter = Meter(clock)
    stage = Stage(room(), meter, clock)
    quiet = stage.frame()
    meter.push(audio(20000, seconds=0.1))
    loud = stage.frame()
    assert (quiet.width, quiet.height) == (WIDTH, HEIGHT) == (960, 540)
    assert len(bytes(loud.data)) == WIDTH * HEIGHT * 4
    assert bytes(quiet.data) != bytes(loud.data)


@pytest.mark.asyncio
async def test_the_stage_publishes_one_camera_track_and_cleans_up(monkeypatch):
    source = MagicMock()
    source.aclose = AsyncMock()
    monkeypatch.setattr(visualizer.rtc, "VideoSource", MagicMock(return_value=source))
    monkeypatch.setattr(visualizer.rtc.LocalVideoTrack, "create_video_track", MagicMock())
    place = room()
    stage = Stage(place, Meter())
    await stage.open()
    assert visualizer.stage_of(place) is stage
    await asyncio.sleep(0.2)
    assert source.capture_frame.call_count >= 1
    options = place.local_participant.publish_track.await_args.args[1]
    assert options.source == rtc.TrackSource.SOURCE_CAMERA

    await stage.aclose()
    await stage.aclose()  # closing twice is safe
    assert visualizer.stage_of(place) is None
    place.local_participant.unpublish_track.assert_awaited_once_with("tile")
    source.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_the_winner_card_is_shown_on_the_stage_then_the_bars_come_back(monkeypatch):
    source = MagicMock()
    source.aclose = AsyncMock()
    monkeypatch.setattr(visualizer.rtc, "VideoSource", MagicMock(return_value=source))
    monkeypatch.setattr(visualizer.rtc.LocalVideoTrack, "create_video_track", MagicMock())
    monkeypatch.setattr(camera, "WINNER_SECONDS", 0.25)
    monkeypatch.setattr(camera, "card", lambda result: "the card")
    place = room()
    stage = Stage(place, Meter())
    await stage.open()
    try:
        await camera.show_winner(place, NS())
        shown = [call.args[0] for call in source.capture_frame.call_args_list]
        assert "the card" in shown
        assert place.local_participant.publish_track.await_count == 1  # no second track
        await asyncio.sleep(0.2)
        assert source.capture_frame.call_args.args[0] != "the card"
    finally:
        await stage.aclose()


@pytest.mark.asyncio
async def test_start_taps_the_voice_output(monkeypatch):
    source = MagicMock()
    source.aclose = AsyncMock()
    monkeypatch.setattr(visualizer.rtc, "VideoSource", MagicMock(return_value=source))
    monkeypatch.setattr(visualizer.rtc.LocalVideoTrack, "create_video_track", MagicMock())
    sink = Sink()
    session = NS(output=NS(audio=sink))
    stage = await visualizer.start(room(), session)
    try:
        assert isinstance(session.output.audio, LevelTap)
        frame = audio(12000)
        await session.output.audio.capture_frame(frame)
        assert sink.frames == [frame]
    finally:
        await stage.aclose()


@pytest.mark.asyncio
async def test_start_never_raises_when_the_tile_cannot_be_published(monkeypatch):
    source = MagicMock()
    source.aclose = AsyncMock()
    monkeypatch.setattr(visualizer.rtc, "VideoSource", MagicMock(return_value=source))
    monkeypatch.setattr(visualizer.rtc.LocalVideoTrack, "create_video_track", MagicMock())
    place = room()
    place.local_participant.publish_track.side_effect = RuntimeError("no video allowed")
    sink = Sink()
    session = NS(output=NS(audio=sink))
    assert await visualizer.start(place, session) is None
    assert session.output.audio is sink  # the voice path is left alone
    assert visualizer.stage_of(place) is None
    source.aclose.assert_awaited_once()


async def never(*args):
    await asyncio.Event().wait()


def patched_video(monkeypatch):
    source = MagicMock()
    source.aclose = AsyncMock()
    monkeypatch.setattr(visualizer.rtc, "VideoSource", MagicMock(return_value=source))
    monkeypatch.setattr(visualizer.rtc.LocalVideoTrack, "create_video_track", MagicMock())
    return source


@pytest.mark.asyncio
async def test_closing_after_the_room_disconnected_does_not_wait_on_an_unpublish(monkeypatch):
    source = patched_video(monkeypatch)
    place = room()
    stage = Stage(place, Meter())
    await stage.open()
    place.isconnected = lambda: False  # job shutdown: the room is gone first
    place.local_participant.unpublish_track.side_effect = never
    await asyncio.wait_for(stage.aclose(), 1)
    place.local_participant.unpublish_track.assert_not_awaited()
    source.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_stuck_unpublish_is_given_up_on(monkeypatch):
    source = patched_video(monkeypatch)
    monkeypatch.setattr(visualizer, "UNPUBLISH_SECONDS", 0.05)
    place = room()
    stage = Stage(place, Meter())
    await stage.open()
    place.local_participant.unpublish_track.side_effect = never
    await asyncio.wait_for(stage.aclose(), 1)
    source.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_publish_that_stalls_cannot_hold_up_the_greeting(monkeypatch):
    source = patched_video(monkeypatch)
    monkeypatch.setattr(visualizer, "PUBLISH_SECONDS", 0.05)
    place = room()
    place.local_participant.publish_track.side_effect = never
    sink = Sink()
    session = NS(output=NS(audio=sink))
    assert await asyncio.wait_for(visualizer.start(place, session), 1) is None
    assert session.output.audio is sink and visualizer.stage_of(place) is None
    source.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_tile_that_keeps_failing_steps_aside_for_the_winner_card(monkeypatch):
    source = patched_video(monkeypatch)
    source.capture_frame.side_effect = RuntimeError("source is gone")
    monkeypatch.setattr(visualizer, "GIVE_UP_FRAMES", 2)
    place = room()
    stage = Stage(place, Meter())
    await stage.open()
    for _ in range(400):
        if visualizer.stage_of(place) is None:
            break
        await asyncio.sleep(0.05)
    assert visualizer.stage_of(place) is None  # show_winner now publishes its own track
    await stage.aclose()


def tile(painter, moment=1.0, icon=None, morph=0.0):
    from PIL import Image
    data = painter.picture(visualizer.pose(moment, 0.0, 0.0), icon, morph)
    return Image.frombytes("RGBA", (WIDTH, HEIGHT), data).convert("RGB")


def test_the_mascot_is_orange():
    pose = visualizer.pose(1.0, 0.0, 0.0)
    red, green, blue = tile(visualizer.Painter()).getpixel((round(pose.x), round(pose.y + 20)))
    assert red > 230 and 90 < green < 160 and blue < 60


def test_the_mascot_turns_into_a_question_mark_and_stays_inside_the_square():
    from PIL import ImageChops
    painter = visualizer.Painter()
    side = (WIDTH - HEIGHT) // 2
    round_self, half, icon = (tile(painter, icon="question", morph=m) for m in (0.0, 0.5, 1.0))
    assert round_self.tobytes() == tile(painter).tobytes()
    assert len({round_self.tobytes(), half.tobytes(), icon.tobytes()}) == 3
    pose = visualizer.pose(1.0, 0.0, 0.0)
    # The middle of the round body is orange; a question mark is hollow in its hook.
    assert round_self.getpixel((round(pose.x), round(pose.y - 78)))[0] > 230
    assert icon.getpixel((round(pose.x), round(pose.y - 78)))[0] < 60
    for moment in (0.0, 2.6, 7.9):
        box = ImageChops.difference(tile(painter, moment, "question", 1.0),
                                    visualizer.backdrop()).getbbox()
        assert box and box[0] >= side and box[2] <= WIDTH - side and box[1] >= 0


def test_an_icon_the_painter_does_not_know_leaves_the_mascot_round():
    painter = visualizer.Painter()
    assert tile(painter, icon="spaceship", morph=1.0).tobytes() == tile(painter).tobytes()


def test_the_stage_changes_shape_while_the_game_calls_for_an_icon_and_changes_back():
    clock = Clock()
    stage = Stage(room(), Meter(clock), clock)
    wanted = ["question"]
    stage.follow(lambda: wanted[0])
    frames = int(visualizer.FPS * visualizer.MORPH_SECONDS)
    stage.frame()
    assert 0.0 < stage._morph < 1.0 and stage._icon == "question"
    for _ in range(frames):
        stage.frame()
    assert stage._morph == 1.0
    wanted[0] = None
    for _ in range(frames + 1):
        stage.frame()
    assert stage._morph == 0.0


@pytest.mark.parametrize("mood", [lambda: "spaceship", lambda: 1 / 0])
def test_a_wrong_or_failing_mood_leaves_the_mascot_round(mood):
    clock = Clock()
    stage = Stage(room(), Meter(clock), clock)
    stage.follow(mood)
    plain = Stage(room(), Meter(clock), clock)
    assert bytes(stage.frame().data) == bytes(plain.frame().data)
    assert stage._morph == 0.0
