import asyncio
import math
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from livekit import rtc
from livekit.agents.voice import io
from PIL import Image, ImageChops, ImageColor, ImageDraw

from facetime.mascots import pick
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
    source = MagicMock()
    source.aclose = AsyncMock()
    monkeypatch.setattr(visualizer.rtc, "VideoSource", MagicMock(return_value=source))
    monkeypatch.setattr(visualizer.rtc.LocalVideoTrack, "create_video_track", MagicMock())
    monkeypatch.setattr(camera, "WINNER_SECONDS", 0.6)  # long enough to fade in
    red = Image.new("RGB", (WIDTH, HEIGHT), "#ff0000")
    asked = []
    monkeypatch.setattr(camera, "card_image",
                        lambda result, foot=0, who=None: asked.append(who) or red)
    place = room()
    stage = Stage(place, Meter(), who=pick("shrimp"))
    await stage.open()

    def corner_pixel():
        frame = source.capture_frame.call_args.args[0]
        return Image.frombytes("RGBA", (WIDTH, HEIGHT), bytes(frame.data)).getpixel((5, 5))[:3]
    try:
        await camera.show_winner(place, NS(outcome=game.Outcome.CREW_WINS))
        assert asked == [pick("shrimp")]  # on her own background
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
        stage = MagicMock(who=pick("impostor"))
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


# ---- what the painter draws ---------------------------------------------------

SIDE = (WIDTH - HEIGHT) // 2


def picture(painter=None, scene=None, **kwargs):
    """The tile with the mascot in the middle; `kwargs` are a Mascot's or the painter's."""
    names = visualizer.Mascot.__dataclass_fields__
    mascot = visualizer.Mascot(**{"x": WIDTH / 2, "y": HEIGHT / 2,
                                  **{k: v for k, v in kwargs.items() if k in names}})
    data = (painter or visualizer.Painter()).picture(
        mascot, scene=scene, **{k: v for k, v in kwargs.items() if k not in names})
    return Image.frombytes("RGBA", (WIDTH, HEIGHT), data).convert("RGB")


def changed(image):
    return ImageChops.difference(image, visualizer.backdrop()).getbbox()


def test_the_name_card_fills_the_top_and_the_mascot_fits_under_it():
    corner = dict(x=visualizer.CORNER[0], y=visualizer.CORNER[1], size=visualizer.SMALL)
    tucked = picture(card=("Aditri", "Your clue"), tuck=1.0, **corner)
    left, top, right, bottom = changed(tucked)
    assert SIDE <= left and right <= WIDTH - SIDE and bottom <= HEIGHT
    below = ImageChops.difference(tucked, visualizer.backdrop()).crop(
        (0, 400, WIDTH, HEIGHT)).getbbox()
    assert below and below[0] > WIDTH / 2 and below[2] - below[0] < visualizer.RADIUS


def test_names_of_any_length_fit_on_the_card():
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    for name in ("Al", "Aditri", "Bartholomew-Maximilian the Third of Somewhere"):
        box = visualizer.name_card(name, "Round or guess?").getbbox()
        assert box and box[0] >= 36 and box[2] <= HEIGHT - 35
        text, font = visualizer._fit(draw, name, 132, 410, 44)
        assert draw.textlength(text, font=font) <= 410


def test_dots_show_how_many_are_in_and_the_countdown_how_long_is_left():
    Scene = visualizer.Scene
    tiles = [picture(), picture(scene=Scene(dots=(1, 4))), picture(scene=Scene(dots=(3, 4))),
             picture(scene=Scene(left=0.9, seconds=18), halo=1.0),
             picture(scene=Scene(left=0.1, seconds=2), halo=1.0)]
    assert len({tile.tobytes() for tile in tiles}) == len(tiles)
    for tile in tiles:
        left, top, right, bottom = changed(tile)
        assert SIDE <= left and right <= WIDTH - SIDE and top >= 0
    # The top left of the ring is the last to go: white early on, not late.
    spot = (round(WIDTH / 2 - 130), round(HEIGHT / 2 - 130))
    assert min(tiles[3].getpixel(spot)) > 200 and tiles[4].getpixel(spot)[0] < 100


# ---- the stage: what she does, frame by frame -----------------------------------

def played(scenes, seconds, energy=None, fps=visualizer.FPS):
    """Run a stage on a pretend clock. `scenes(t)` is the scene at t seconds.
    Returns what the painter was asked to draw for each frame."""
    clock = Clock()
    stage = Stage(room(), Meter(clock), clock)
    start, calls = clock.now, []
    stage.follow(lambda: scenes(clock.now - start))
    stage._painter.picture = lambda mascot, **kwargs: calls.append(
        {"mascot": mascot, **kwargs}) or bytes(WIDTH * HEIGHT * 4)
    for _ in range(int(seconds * fps)):
        clock.now += 1 / fps
        if energy:
            stage._level = energy(clock.now - start)
        stage.frame()
    return calls


def icons_seen(calls):
    seen = []
    for call in calls:
        mascot = call["mascot"]
        if mascot.icon and mascot.rest > 0.9 and (not seen or seen[-1] != mascot.icon):
            seen.append(mascot.icon)
    return seen


def test_a_frame_changes_with_the_voice():
    quiet, loud = picture(), picture(voice=1.0)
    assert quiet.tobytes() != loud.tobytes()
    assert changed(loud)[2] > changed(quiet)[2]  # she swells a little


def test_she_grows_in_and_comes_round_to_face_us():
    mascots = [call["mascot"] for call in played(lambda t: None, 2.0)]
    sizes = [mascot.size for mascot in mascots]
    assert sizes[0] < 0.2 and sizes == sorted(sizes) and max(sizes) <= 1.0
    assert sizes[-1] == pytest.approx(1.0, abs=0.01)
    assert mascots[0].turn > 90 and mascots[-1].turn == pytest.approx(0.0, abs=0.1)


@pytest.mark.parametrize("mood", [lambda: "spaceship", lambda: 1 / 0, lambda: 7])
def test_a_wrong_or_failing_mood_leaves_the_mascot_herself(mood):
    calls = played(lambda t: mood(), 3.0)
    assert icons_seen(calls) == [] and calls[-1]["mascot"].icon is None


def test_an_icon_is_only_a_moment_then_she_is_herself_again_however_long_the_scene():
    calls = played(lambda t: visualizer.Scene(icon="question", dots=(1, 4)), 20.0)
    shown = sum(call["mascot"].rest > 0.95 for call in calls) / visualizer.FPS
    away = sum(call["mascot"].icon is not None for call in calls) / visualizer.FPS
    assert 0.9 < shown < 1.4 and away < 2.4
    last = calls[-1]["mascot"]
    assert last.icon is None and last.core == pytest.approx((0, 0, 1), abs=0.001)
    assert calls[-1]["marks"] == 1.0 and calls[-1]["scene"].dots[0] == pytest.approx(1)


def test_she_says_hello_as_herself_before_any_icon():
    calls = played(lambda t: visualizer.Scene(icon="phone"), 4.0)
    hello = calls[:int(visualizer.HELLO_SECONDS * visualizer.FPS) - 1]
    assert all(call["mascot"].icon is None for call in hello)
    assert icons_seen(calls) == ["phone"]


def test_an_icon_that_is_held_stays_until_the_scene_changes():
    scene = visualizer.Scene(icon="waiting", hold=True)
    calls = played(lambda t: scene if t < 8 else visualizer.Scene(), 11.0)
    assert calls[int(7.9 * visualizer.FPS)]["mascot"].rest > 0.95
    assert calls[-1]["mascot"].icon is None


def test_every_icon_in_turn_gets_its_moment():
    order = list(visualizer.ICONS)
    for icon in order:
        if icon != "ring":
            assert icons_seen(played(lambda t: visualizer.Scene(icon=icon), 5.0)) == [icon]
    calls = played(lambda t: visualizer.Scene(icon="question" if t < 5 else "tick"), 10.0)
    assert icons_seen(calls) == ["question", "tick"]


def test_the_waiting_dot_becomes_the_dot_of_the_exclamation_mark():
    calls = played(lambda t: visualizer.Scene(icon="waiting", hold=True) if t < 4
                   else visualizer.Scene(icon="exclamation"), 6.0)
    assert icons_seen(calls) == ["waiting", "exclamation"]
    between = calls[4 * visualizer.FPS:int(4.6 * visualizer.FPS)]
    assert max(call["mascot"].core[2] for call in between) < 0.3  # she never swells back


def test_an_icon_called_off_early_turns_back():
    calls = played(lambda t: visualizer.Scene(icon="tick" if 2 < t < 2.15 else None), 5.0)
    assert min(call["mascot"].core[2] for call in calls) < 0.95
    last = calls[-1]["mascot"]
    assert last.icon is None and last.core[2] == pytest.approx(1.0, abs=0.001)


def test_her_face_is_out_of_sight_while_she_is_an_icon():
    for call in played(lambda t: visualizer.Scene(icon="question"), 5.0):
        if call["mascot"].rest > 0.95:
            assert abs(call["mascot"].turn) > 150


def test_the_countdown_is_on_her_back_then_round_her():
    def scene(t):
        left = max(0.0, 20 - t)
        return visualizer.Scene(icon="ring", left=left / 20, seconds=int(left + 0.999))
    calls = played(scene, 10.0)
    backs = [call for call in calls if call["mascot"].turn < -170]
    assert backs and all(call["mascot"].seconds is not None for call in backs)
    assert calls[-1]["halo"] == 1.0 and calls[-1]["scene"].seconds == 10
    assert calls[-1]["mascot"].turn == pytest.approx(0.0, abs=0.5)
    assert calls[-1]["mascot"].seconds is None


def test_she_rolls_to_the_corner_for_a_name_and_back_after_it():
    card = visualizer.Scene(name="Ana", label="Your clue", face="listening")
    calls = played(lambda t: card if 2 < t < 5 else None, 8.0)
    there, back = calls[int(4.9 * visualizer.FPS)], calls[-1]
    assert there["card"] == ("Ana", "Your clue") and there["tuck"] == 1.0
    assert there["mascot"].size == pytest.approx(visualizer.SMALL, abs=0.01)
    assert there["mascot"].x == pytest.approx(visualizer.CORNER[0], abs=3)
    assert there["mascot"].look.yaw < -15 and there["mascot"].look.pitch < -10  # at the name
    assert back["card"] is None and back["mascot"].x == pytest.approx(WIDTH / 2, abs=6)
    turns = [call["mascot"].turn for call in calls[2 * visualizer.FPS:3 * visualizer.FPS]]
    assert min(turns) < -250 and turns == sorted(turns)  # one full roll


def test_a_new_name_takes_over_in_place():
    calls = played(lambda t: visualizer.Scene(name="Ana" if t < 3 else "Ben"), 4.0)
    at = 3 * visualizer.FPS
    assert calls[at + 1]["card"][0] == "Ben" and calls[at + 1]["old_card"][0] == "Ana"
    assert all(call["tuck"] == 1.0 for call in calls[at:]) and calls[-1]["swap"] == 1.0


def test_someone_joining_makes_her_look_at_their_dot_as_it_fills():
    calls = played(lambda t: visualizer.Scene(dots=(1 if t < 4 else 2, 4)), 7.0)
    at = 4 * visualizer.FPS
    assert calls[at + 20]["mascot"].look.pitch > 12
    done = [call["scene"].dots[0] for call in calls]
    assert done == sorted(done) and done[-1] == pytest.approx(2, abs=0.01)


def test_winning_is_a_dance_in_front_of_the_rays_then_she_is_still_again():
    win = visualizer.Scene(face="happy", hop=True)
    mascots = [call["mascot"] for call in played(lambda t: win if t > 1 else None, 8.0)]
    assert max(mascot.party for mascot in mascots) == 1.0
    leans = [mascot.tumble for mascot in mascots]
    assert min(leans) < -10 and 10 < max(leans) <= visualizer.DANCE_LEAN  # both ways, never over
    assert max(abs(a - b) for a, b in zip(leans, leans[1:])) < 4
    last = mascots[-1]
    assert last.party == 0.0 and last.tumble == 0.0


def test_the_rays_turn_behind_her_and_are_gone_once_a_card_is_up():
    painter = visualizer.Painter()
    ray = ImageColor.getrgb(visualizer.RAYS[0])

    def rays(party, moment=1.0, **kwargs):
        data = painter.picture(visualizer.Mascot(*visualizer.MIDDLE, party=party, moment=moment),
                               **kwargs)
        page = Image.frombytes("RGBA", (WIDTH, HEIGHT), data).convert("RGB")
        return page, sum(n for n, seen in page.getcolors(1 << 20) if seen == ray)
    page, full = rays(1.0)
    assert full > WIDTH * HEIGHT * 0.15 and rays(0.0)[1] < full / 50
    assert 0 < rays(0.5)[1] < full  # they shoot out from behind her
    assert rays(1.0, 1.5)[0].tobytes() != page.tobytes()
    card = visualizer.backdrop()
    assert rays(1.0, tuck=1.0, base=card)[1] < full / 50


def test_she_hangs_almost_still_and_only_her_eyes_move():
    mascots = [call["mascot"] for call in played(lambda t: None, 30.0)][2 * visualizer.FPS:]
    for value in ("x", "y"):
        places = [getattr(mascot, value) for mascot in mascots]
        assert 2 < max(places) - min(places) < 14
    yaws = [mascot.look.yaw for mascot in mascots]
    assert max(yaws) > 15 and min(yaws) < -15
    assert sum(abs(yaw) < 5 for yaw in yaws) > 0.4 * len(yaws)  # mostly straight at us


def test_she_blinks_whenever_she_looks_somewhere_new():
    mascots = [call["mascot"] for call in played(lambda t: None, 30.0)][2 * visualizer.FPS:]
    for index in range(1, len(mascots) - 12):
        if abs(mascots[index + 8].look.yaw - mascots[index].look.yaw) > 12:
            assert min(mascot.open for mascot in mascots[index - 8 if index > 8 else 0:index + 8]) < 0.2
    shut = sum(mascot.open < 0.5 for mascot in mascots) / len(mascots)
    assert 0.02 < shut < 0.2


def test_a_change_of_expression_melts_and_never_jumps():
    order = list(visualizer.FACES)
    calls = played(lambda t: visualizer.Scene(face=order[int(t) % len(order)]), 24.0)
    for before, after in zip(calls, calls[1:]):
        a, b = before["mascot"].look, after["mascot"].look
        assert abs(a.tall - b.tall) < 0.06 and abs(a.yaw - b.yaw) < 9 and abs(a.arch - b.arch) < 0.2


def test_the_same_journey_at_any_frame_rate_and_no_fling_after_a_stall():
    scene = lambda t: visualizer.Scene(name="Ana", face="listening") if 1.5 < t < 3 else None
    slow, fast = played(scene, 5.0, fps=30), played(scene, 5.0, fps=60)
    for index in (20, 40, 60, 100, 140):
        a, b = slow[index]["mascot"], fast[index * 2 + 1]["mascot"]
        assert math.hypot(a.x - b.x, a.y - b.y) < 12 and abs(a.size - b.size) < 0.06
    clock = Clock()
    stage = Stage(room(), Meter(clock), clock)
    for gap in [1 / 30] * 30 + [8.0] + [1 / 30] * 30:
        clock.now += gap
        stage.frame()
        assert abs(stage._x.value - WIDTH / 2) < 1 and stage._size.value <= 1.0


def test_she_never_leaves_the_square_through_a_whole_games_scenes():
    Scene = visualizer.Scene
    order = [Scene(icon="phone", dots=(0, 4)), Scene(name="Ana", face="listening"), Scene(),
             Scene(icon="ring", left=0.5, seconds=10), Scene(icon="waiting", hold=True),
             Scene(icon="exclamation"), Scene(face="happy", hop=True)]
    for call in played(lambda t: order[min(6, int(t / 2.5))], 20.0,
                       energy=lambda t: 0.8 if t % 1.1 < 0.6 else 0.0):
        mascot, reach = call["mascot"], visualizer.RADIUS * call["mascot"].size * 1.04
        assert SIDE <= mascot.x - reach and mascot.x + reach <= WIDTH - SIDE
        assert 0 <= mascot.y - reach and mascot.y + reach <= HEIGHT


@pytest.mark.parametrize("players", [2, 3, 4])
def test_a_rounds_clues_fit_on_one_card_above_the_mascot(players):
    clues = tuple(("Bartholomew the Third", "a really long clue about nothing in particular")
                  for _ in range(players))
    box = visualizer.clue_board(clues).getbbox()
    assert box[0] >= 36 and box[2] <= HEIGHT - 35 and box[1] >= 30 and box[3] <= 392
    corner = dict(x=visualizer.CORNER[0], y=visualizer.CORNER[1], size=visualizer.SMALL)
    left, top, right, bottom = changed(picture(card=(clues, ""), tuck=1.0, **corner))
    assert SIDE <= left and right <= WIDTH - SIDE and top >= 0


def test_a_texted_emoji_is_left_off_the_clue_card():
    assert visualizer._plain("cold \U0001f9ca drink") == "cold drink"
    assert visualizer._plain("\U0001f9ca") == "..."
    assert visualizer._plain("caf\u00e9") == "caf\u00e9"


def test_the_clue_card_comes_up_and_turns_into_a_name():
    clues = (("Ana", "cold"), ("Ben", "sticky"))
    calls = played(lambda t: visualizer.Scene(clues=clues) if t < 3 else
                   visualizer.Scene(name="Ana"), 5.0)
    at = 3 * visualizer.FPS
    assert calls[at - 1]["card"] == (clues, "") and calls[at - 1]["tuck"] == 1.0
    assert calls[at - 1]["mascot"].look.pitch < -10  # she looks up at it
    assert calls[at + 1]["old_card"] == (clues, "") and calls[-1]["card"][0] == "Ana"


def test_laughing_she_bobs_a_little_and_stops():
    calls = played(lambda t: visualizer.Scene(face="laughing") if t < 4 else None, 8.0)
    ys = [call["mascot"].y for call in calls]
    middle = ys[2 * visualizer.FPS:4 * visualizer.FPS]
    assert 4 < max(middle) - min(middle) < 16
    assert max(abs(b - a) for a, b in zip(ys, ys[1:])) < 2.5  # smooth
