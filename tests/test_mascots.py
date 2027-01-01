"""Every game's mascot (facetime.mascots). A new file in that folder is tested here too."""
import math

import pytest
from PIL import Image, ImageChops, ImageColor

from facetime import look, mascot, mascots, visualizer
from facetime.mascot import Mascot
from facetime.mascots import CAST, MELLOW, kit
from tests.test_look import contrast
from tests.test_mascot import count

RADIUS = 150
everyone = pytest.mark.parametrize("who", CAST.values(), ids=CAST)


def drawn(who, **kwargs):
    image, corner = mascot.draw(Mascot(270, 270, who=who, **kwargs), RADIUS)
    page = Image.new("RGB", (540, 540), look.EDGE)
    page.paste(image, corner, image)
    return page


def test_every_planned_game_has_its_own_mascot():
    games = [who.game for who in CAST.values()]
    assert len(set(games)) == len(games)
    assert {"impostor", "kiss marry kill", "this or that", "most likely to", "trivia",
            "would you rather", "how well do you know me"} <= set(games)
    assert len({who.name for who in CAST.values()}) == len(CAST)


def test_a_mascot_is_picked_by_game_or_file_and_mellow_stands_in():
    for file, who in CAST.items():
        assert mascots.pick(file) is who and mascots.pick(f" {who.game.title()} ") is who
    for wrong in (None, "", "chess", "kit"):
        assert mascots.pick(wrong) is MELLOW


@everyone
def test_her_outline_can_be_seen_from_her_middle_all_the_way_round(who):
    reach = mascot.outline("herself", who)
    assert all(0.55 < far <= kit.REACH for far in reach)
    assert max(abs(a - b) for a, b in zip(reach, reach[1:] + reach[:1])) < 0.12
    for x, y in who.edge or ():
        far = reach[round(math.atan2(y, x) / (2 * math.pi) * mascot.STEPS) % mascot.STEPS]
        assert math.hypot(x, y) == pytest.approx(far, abs=0.04), (x, y)


@everyone
def test_what_sticks_out_of_her_stays_inside_the_countdown(who):
    for patch in who.behind + who.front:
        assert max(math.hypot(x, y) for x, y in patch.points) <= kit.REACH, patch.colour


@everyone
def test_her_face_can_be_read_and_she_stands_out_from_the_stage(who):
    assert contrast(who.body, who.backdrop.edge) >= 2
    assert contrast(who.body, who.backdrop.centre) >= 1.5
    assert contrast(look.FACE, who.body) >= 4.5
    page = drawn(who)
    right, down, size = who.face
    for side in (-1, 1):  # her eyes are there, and what is round them is light
        x, y = right + side * mascot.APART * size, down + mascot.EYES * size
        spot = lambda dx: page.getpixel((round(270 + RADIUS * (x + dx)), round(270 + RADIUS * y)))
        assert sum(spot(0)) < 200
        for dx in (-0.16, 0.16):
            assert contrast("#%02x%02x%02x" % spot(dx * size), look.FACE) >= 3


@everyone
def test_type_can_be_read_all_over_her_background(who):
    """The winner card is written straight on it, pattern and all."""
    page = visualizer.backdrop(who).resize((96, 54), Image.BOX)
    colours = ["#%02x%02x%02x" % page.getpixel((x, y)) for x in range(21, 75) for y in range(54)]
    for ink in (look.INK, look.ACCENT, look.SOFT, look.SCORE):
        poor = [colour for colour in colours if contrast(ink, colour) < 2.8]
        assert len(poor) < len(colours) * 0.02, (ink, poor[:3])  # a moon may be bright


def test_every_mascot_has_her_own_voice():
    voices = [who.voice for who in CAST.values()]
    assert len(set(voices)) == len(voices) and all(len(voice) == 20 for voice in voices)
    assert all(abs(who.volume) <= 6 for who in CAST.values())  # more would be a wrong voice


def test_every_mascot_has_her_own_background_and_it_is_handed_out_fresh():
    means = [visualizer.backdrop(who).resize((1, 1), Image.BOX).getpixel((0, 0))
             for who in CAST.values()]
    for index, one in enumerate(means):
        assert all(math.dist(one, other) > 30 for other in means[:index])
    visualizer.backdrop(MELLOW).paste((255, 0, 0), (0, 0, 960, 540))  # drawing on it is harmless
    assert visualizer.backdrop(MELLOW).getpixel((0, 0)) != (255, 0, 0)


def test_the_tile_and_the_winner_card_are_on_her_background():
    from facetime import camera
    from game import Outcome
    from types import SimpleNamespace
    shrimp, blank = mascots.pick("shrimp"), visualizer.backdrop(mascots.pick("shrimp"))
    data = visualizer.Painter().picture(Mascot(*visualizer.MIDDLE, who=shrimp))
    tile = Image.frombytes("RGBA", blank.size, data).convert("RGB")
    result = SimpleNamespace(impostor="Ben", common_word="Mint", odd_word="Gum", scores={"Ana": 1},
                             outcome=Outcome.CREW_WINS, accused=["Ben"])
    for page in (tile, camera.card_image(result, visualizer.CORNER_ROOM, shrimp)):
        assert page.crop((0, 0, 210, 540)).tobytes() == blank.crop((0, 0, 210, 540)).tobytes()


@everyone
def test_her_face_goes_out_of_sight_and_nothing_she_wears_is_left_on_an_icon(who):
    for side in (-1, 1):
        assert count(drawn(who, turn=side * mascot.AWAY), look.FACE, 20) == 0
    for icon in ("question", "envelope", "two ways"):
        page = drawn(who, icon=icon, grown=1.0, turn=-mascot.AWAY)
        plain = {ImageColor.getrgb(colour) for colour in (look.EDGE, who.body, look.FACE)}
        flat = sum(n for n, colour in page.getcolors(1 << 20) if colour in plain)
        assert flat > 540 * 540 * 0.97, icon  # the rest is smoothed edges


@everyone
def test_she_keeps_her_shape_when_the_seconds_are_on_her_back(who):
    away = drawn(who, turn=-180.0)
    ring = drawn(who, turn=-180.0, icon="ring", grown=1.0)
    assert ImageChops.difference(away, ring).getbbox() is None


@everyone
def test_every_expression_shows_on_her(who):
    pages = {face: drawn(who, look=looks[0]).tobytes() for face, looks in mascot.FACES.items()}
    assert len(set(pages.values())) == len(pages)


@everyone
def test_she_stays_on_the_square_when_she_wins_and_in_the_corner(who):
    painter, blank = visualizer.Painter(), visualizer.backdrop(who)
    painter._rays = lambda *args: None  # part of the background: they fill the tile
    side = (visualizer.WIDTH - visualizer.HEIGHT) // 2
    for place in ({"x": visualizer.MIDDLE[0], "y": visualizer.MIDDLE[1], "party": 1.0},
                  {"x": visualizer.CORNER[0], "y": visualizer.CORNER[1],
                   "size": visualizer.SMALL}):
        for tumble in range(0, 360, 45):
            data = painter.picture(Mascot(**place, who=who, tumble=tumble, voice=1.0))
            tile = Image.frombytes("RGBA", blank.size, data).convert("RGB")
            left, top, right, bottom = ImageChops.difference(tile, blank).getbbox()
            assert left > side and right < visualizer.WIDTH - side
            assert top > 0 and bottom < visualizer.HEIGHT


def test_the_stage_can_change_mascot_during_a_call():
    class Quiet:
        level = staticmethod(lambda: 0.0)

    now = [0.0]
    stage = visualizer.Stage(None, Quiet, lambda: now[0], mascots.pick("shrimp"))
    seen = []
    stage._painter.picture = lambda mascot, **kwargs: seen.append(mascot.who) or bytes(960 * 540 * 4)
    stage.frame()
    stage.who, now[0] = mascots.pick("trivia"), 0.1
    stage.frame()
    assert [who.game for who in seen] == ["would you rather", "trivia"]


def test_a_line_and_a_mirrored_shape_are_closed_and_even():
    bar = kit.line(0.2, (0, 0), (1, 0), tip=0.1)
    assert min(x for x, _ in bar) == pytest.approx(-0.1, abs=0.01)
    assert max(x for x, _ in bar) == pytest.approx(1.05, abs=0.01)
    assert max(y for _, y in bar) == pytest.approx(0.1, abs=0.01)
    heart = kit.mirrored((0, -1), (0.8, 0), (0, 1))
    assert sum(x for x, _ in heart) == pytest.approx(0.0, abs=1e-9)
