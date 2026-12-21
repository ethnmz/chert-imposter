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
async def test_the_winner_card_is_shown_on_the_stage_then_the_mascot_comes_back(monkeypatch):
    import game
    from PIL import Image
    source = MagicMock()
    source.aclose = AsyncMock()
    monkeypatch.setattr(visualizer.rtc, "VideoSource", MagicMock(return_value=source))
    monkeypatch.setattr(visualizer.rtc.LocalVideoTrack, "create_video_track", MagicMock())
    monkeypatch.setattr(camera, "WINNER_SECONDS", 0.25)
    red = Image.new("RGB", (WIDTH, HEIGHT), "#ff0000")
    monkeypatch.setattr(camera, "card_image", lambda result, foot=0: red)
    place = room()
    stage = Stage(place, Meter())
    await stage.open()

    def corner_pixel():
        frame = source.capture_frame.call_args.args[0]
        return Image.frombytes("RGBA", (WIDTH, HEIGHT), bytes(frame.data)).getpixel((5, 5))[:3]
    try:
        await camera.show_winner(place, NS(outcome=game.Outcome.CREW_WINS))
        assert corner_pixel() == (255, 0, 0)  # the card was on screen to the end
        assert stage._scene.face == "happy" and stage._tuck > 0  # mascot small beside it
        assert place.local_participant.publish_track.await_count == 1  # no second track
        await asyncio.sleep(0.2)
        assert corner_pixel() != (255, 0, 0)
    finally:
        await stage.aclose()


def test_the_mascot_is_sad_on_a_winner_card_with_no_winner():
    import game

    async def run():
        stage = MagicMock()
        stage.hold_card = AsyncMock()
        visualizer._stages[1] = stage
        try:
            place = NS()
            visualizer._stages[id(place)] = stage
            await camera.show_winner(place, NS(outcome=game.Outcome.IMPOSTOR_LEFT, impostor="Ben",
                                               common_word="Mint", odd_word="Gum", scores={},
                                               accused=[]))
            return stage.hold_card.await_args.args[2]
        finally:
            visualizer._stages.pop(1, None)
            visualizer._stages.pop(id(place), None)
    assert asyncio.run(run()).face == "sad"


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
    assert icon.getpixel((round(pose.x), round(pose.y - 78)))[0] < 130  # the blue stage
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
    stage._grow = plain._grow = 1.0
    assert bytes(stage.frame().data) == bytes(plain.frame().data)
    assert stage._morph == 0.0


# ---- every shape, face and the name card ------------------------------------

STILL = visualizer.Pose(WIDTH / 2, HEIGHT / 2, visualizer.RADIUS, visualizer.RADIUS, 1.0,
                        (0.0, 0.0), 0.0)


def drawn(painter, *args, **kwargs):
    from PIL import Image
    data = painter.picture(STILL, *args, **kwargs)
    return Image.frombytes("RGBA", (WIDTH, HEIGHT), data).convert("RGB")


def test_every_icon_is_its_own_shape_and_stays_inside_the_square():
    from PIL import ImageChops
    painter = visualizer.Painter()
    side = (WIDTH - HEIGHT) // 2
    seen = {drawn(painter).tobytes()}
    for icon in visualizer.ICONS:
        picture = drawn(painter, icon, 1.0)
        seen.add(picture.tobytes())
        left, top, right, bottom = ImageChops.difference(picture, visualizer.backdrop()).getbbox()
        # Room to float: the mascot drifts up to 80 px sideways and 66 up or down.
        assert side + 80 <= left and right <= WIDTH - side - 80, icon
        assert 66 <= top and bottom <= HEIGHT - 66, icon
    assert len(seen) == len(visualizer.ICONS) + 1


def test_every_face_is_different_and_an_unknown_one_is_the_plain_face():
    painter = visualizer.Painter()
    faces = {name: drawn(painter, scene=visualizer.Scene(face=name)).tobytes()
             for name in visualizer.FACES}
    assert len(set(faces.values())) == len(faces)
    assert drawn(painter, scene=visualizer.Scene(face="furious")).tobytes() == faces["plain"]


def test_the_name_card_shrinks_the_mascot_into_the_corner_below_it():
    from PIL import ImageChops
    painter = visualizer.Painter()
    side = (WIDTH - HEIGHT) // 2
    blank = visualizer.backdrop()
    tucked = drawn(painter, card=("Aditri", "Your clue"), tuck=1.0)
    left, top, right, bottom = ImageChops.difference(tucked, blank).getbbox()
    assert side <= left and right <= WIDTH - side and bottom <= HEIGHT
    # The card fills the top of the square; under it only the corner mascot is drawn.
    below = ImageChops.difference(tucked, blank).crop((0, 400, WIDTH, HEIGHT)).getbbox()
    assert below and below[0] > WIDTH / 2 and below[2] - below[0] < visualizer.RADIUS
    assert tucked.getpixel((round(visualizer.CORNER[0]), round(visualizer.CORNER[1]) + 20))[0] > 230
    assert tucked.getpixel((WIDTH // 2, HEIGHT // 2))[0] < 60  # the mascot left the middle


def test_names_of_any_length_fit_on_the_card():
    from PIL import Image, ImageDraw
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    for name in ("Al", "Aditri", "Bartholomew-Maximilian the Third of Somewhere"):
        box = visualizer.name_card(name, "Round or guess?").getbbox()
        assert box and box[0] >= 36 and box[2] <= HEIGHT - 35
        text, font = visualizer._fit(draw, name, 132, 410, 44)
        assert draw.textlength(text, font=font) <= 410


def test_dots_show_how_many_are_in_and_the_countdown_shows_the_seconds():
    painter = visualizer.Painter()
    few = drawn(painter, "phone", 1.0, scene=visualizer.Scene(dots=(1, 4)))
    more = drawn(painter, "phone", 1.0, scene=visualizer.Scene(dots=(3, 4)))
    assert few.tobytes() != more.tobytes() != drawn(painter, "phone", 1.0).tobytes()
    early = drawn(painter, "ring", 1.0, scene=visualizer.Scene(left=0.9, seconds=18))
    late = drawn(painter, "ring", 1.0, scene=visualizer.Scene(left=0.1, seconds=2))
    assert early.tobytes() != late.tobytes()
    # The top right of the ring is used up first: bright early on, dark late.
    spot = (round(WIDTH / 2 + 90), round(HEIGHT / 2 - 90))
    assert early.getpixel(spot)[0] > 230 and late.getpixel(spot)[0] < 180


def test_the_mascot_pops_in_at_the_start_of_the_call():
    clock = Clock()
    stage = Stage(room(), Meter(clock), clock)
    stage.frame()
    assert 0.0 < stage._grow < 0.2
    for _ in range(visualizer.FPS):
        stage.frame()
    assert stage._grow == 1.0


def test_the_stage_tucks_the_mascot_away_for_a_name_and_swaps_names_in_place():
    clock = Clock()
    stage = Stage(room(), Meter(clock), clock)
    scene = [visualizer.Scene(name="Ana", label="Your clue")]
    stage.follow(lambda: scene[0])
    for _ in range(visualizer.FPS):
        stage.frame()
    assert stage._tuck == 1.0 and stage._card == ("Ana", "Your clue")
    scene[0] = visualizer.Scene(name="Ben", label="Your clue")
    stage.frame()
    assert stage._tuck == 1.0 and stage._card == ("Ben", "Your clue")
    scene[0] = visualizer.Scene()
    stage.frame()
    assert 0.0 < stage._tuck < 1.0 and stage._card == ("Ben", "Your clue")  # sliding away
    for _ in range(visualizer.FPS):
        stage.frame()
    assert stage._tuck == 0.0 and stage._card is None


# ---- the little things that make it look alive -------------------------------

def test_the_eyes_rest_on_a_spot_then_dart_to_the_next():
    quiet = [visualizer.pose(moment, 0.0, 0.0) for moment in moments(40.0)]
    resting = sum(1 for a, b in zip(quiet, quiet[1:]) if a.look == b.look)
    assert resting > len(quiet) * 0.6  # mostly still, not sliding about
    assert len({pose.look for pose in quiet}) > 4  # yet it looks at several places


def test_blinks_come_at_uneven_times_and_sometimes_in_pairs():
    step = 0.01
    opens = [visualizer.pose(index * step, 0.0, 0.0).eyes for index in range(12000)]
    starts = [index * step for index in range(1, len(opens))
              if opens[index] < 1.0 and opens[index - 1] == 1.0]
    gaps = [round(b - a, 2) for a, b in zip(starts, starts[1:])]
    assert len(starts) > 30 and len(set(gaps)) > 10
    assert any(gap < 0.6 for gap in gaps)  # a double blink
    assert all(0.0 <= value <= 1.0 for value in opens)


def test_the_talking_mouth_changes_shape_from_syllable_to_syllable():
    shapes = [visualizer.pose(moment, 1.0, 0.8).shape for moment in moments(6.0)]
    assert {round(wide, 1) for wide, _ in shapes} >= {0.7, 1.0, 1.4}
    for (a_wide, a_open), (b_wide, b_open) in zip(shapes, shapes[1:]):  # eased, never a jump
        assert abs(a_wide - b_wide) < 0.2 and abs(a_open - b_open) < 0.2
    for wide, opening in visualizer.MOUTHS:
        assert 0.5 <= wide <= 1.5 and 0.2 <= opening <= 1.0


def test_a_loud_word_widens_the_eyes():
    assert visualizer.pose(1.0, 1.0, 0.5).pop == 0.0
    assert visualizer.pose(1.0, 1.0, 1.0).pop == 1.0
    painter = visualizer.Painter()
    from dataclasses import replace
    calm = painter.picture(replace(STILL, mouth=0.9))
    loud = painter.picture(replace(STILL, mouth=0.9, pop=1.0))
    assert calm != loud


def test_the_face_slides_the_way_the_mascot_is_drifting():
    for moment in moments(30.0, 0.25):
        before, after = visualizer.pose(moment, 0.0, 0.0), visualizer.pose(moment + 0.01, 0.0, 0.0)
        now = visualizer.pose(moment, 0.0, 0.0)
        if abs(after.x - before.x) > 0.1:
            assert (after.x - before.x) * now.lean[0] > 0
        assert abs(now.lean[0]) <= 14 and abs(now.lean[1]) <= 10


def test_the_quiet_mascot_fidgets_in_turn_and_never_while_the_host_talks():
    seen = []
    for moment in moments(visualizer.FIDGET_EVERY * 8, 0.05):
        doing, through = visualizer.fidget(moment)
        assert 0.0 <= through < 1.0
        if doing and (not seen or seen[-1] != doing):
            seen.append(doing)
    assert set(seen[:4]) == set(visualizer.FIDGETS)  # each one before any repeats
    quiet = [visualizer.pose(moment, 0.0, 0.0) for moment in moments(60.0, 0.05)]
    assert max(pose.wink for pose in quiet) > 0.9 and max(pose.grin for pose in quiet) > 0.9
    assert max(abs(pose.look[0]) for pose in quiet) > 20  # the slow look left and right
    loud = [visualizer.pose(moment, 1.0, 0.8) for moment in moments(60.0, 0.05)]
    assert all(pose.wink == 0.0 and pose.grin == 0.0 for pose in loud)


def test_a_wink_a_grin_and_each_mouth_shape_are_all_drawn_differently():
    from dataclasses import replace
    painter = visualizer.Painter()
    pictures = [painter.picture(STILL), painter.picture(replace(STILL, wink=1.0)),
                painter.picture(replace(STILL, grin=1.0))]
    pictures += [painter.picture(replace(STILL, mouth=0.9, shape=shape))
                 for shape in visualizer.MOUTHS]
    assert len(set(pictures)) == len(pictures)


def test_sparkles_and_a_tilted_icon_stay_inside_the_square():
    from PIL import Image, ImageChops
    painter = visualizer.Painter()
    side = (WIDTH - HEIGHT) // 2
    plain = painter.picture(STILL, scene=visualizer.Scene(face="happy"))
    for moment in (0.0, 0.3, 0.7, 1.1):
        data = painter.picture(STILL, scene=visualizer.Scene(face="happy"), sparkle=moment)
        assert data != plain
        tile = Image.frombytes("RGBA", (WIDTH, HEIGHT), data).convert("RGB")
        box = ImageChops.difference(tile, visualizer.backdrop()).getbbox()
        assert box[0] >= side and box[2] <= WIDTH - side
    straight = painter.picture(STILL, "question", 1.0)
    assert painter.picture(STILL, "question", 1.0, tilt=4.0) != straight


def test_the_icon_sways_and_swells_only_while_it_is_an_icon():
    clock = Clock()
    stage = Stage(room(), Meter(clock), clock)
    calls = []
    real = stage._painter.picture
    stage._painter.picture = lambda *args, **kwargs: calls.append(kwargs) or real(*args, **kwargs)
    for _ in range(visualizer.FPS):
        clock.now += 1 / visualizer.FPS
        stage.frame()
    assert calls[-1]["tilt"] == 0.0 and calls[-1]["grow"] == pytest.approx(1.0)
    stage.follow(lambda: "question")
    for _ in range(visualizer.FPS * 2):
        clock.now += 1 / visualizer.FPS
        stage.frame()
    assert any(abs(call["tilt"]) > 1.0 for call in calls[-visualizer.FPS:])


@pytest.mark.parametrize("face", sorted(visualizer.FACES))
def test_she_has_blush_on_both_cheeks_whatever_her_face(face):
    picture = drawn(visualizer.Painter(), scene=visualizer.Scene(face=face))
    skin = picture.getpixel((WIDTH // 2, HEIGHT // 2 - 100))
    for x in (WIDTH // 2 - 89, WIDTH // 2 + 89):
        cheek = picture.getpixel((x, HEIGHT // 2 + 36))
        assert cheek[2] > skin[2] + 12 and cheek[1] < skin[1], (face, cheek, skin)


def test_she_has_eyelashes_on_the_outer_side_of_each_eye_only():
    picture = drawn(visualizer.Painter())
    dark = lambda x, y: sum(picture.getpixel((x, y))) < 200
    assert dark(552, 236) and dark(408, 236)  # the middle lash of each eye
    assert not dark(504, 236) and not dark(456, 236)  # nothing on the inner side


def test_her_eyelashes_follow_the_lid_down_when_she_blinks():
    import dataclasses
    from PIL import Image
    painter = visualizer.Painter()

    def top_of_lashes(pose):
        picture = Image.frombytes("RGBA", (WIDTH, HEIGHT), painter.picture(pose)).convert("RGB")
        return min(y for x in range(548, 580) for y in range(200, 270)
                   if sum(picture.getpixel((x, y))) < 200)

    assert top_of_lashes(dataclasses.replace(STILL, eyes=0.0)) > top_of_lashes(STILL) + 8
