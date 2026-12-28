"""What the mascot looks like (facetime.mascot)."""
import math

import pytest
from PIL import Image, ImageColor

from facetime import look as colours
from facetime import mascot
from facetime.mascot import Ball, Look, Mascot

RADIUS = 150


def drawn(**kwargs):
    image, corner = mascot.draw(Mascot(270, 270, **kwargs), RADIUS)
    page = Image.new("RGB", (540, 540), colours.EDGE)
    page.paste(image, corner, image)
    return page


def count(image, colour, near=40):
    want = ImageColor.getrgb(colour)
    return sum(n for n, seen in image.getcolors(maxcolors=1 << 20)
               if max(abs(a - b) for a, b in zip(seen, want)) < near)


def test_she_is_a_short_fat_cylinder_with_a_pale_flat_top():
    page, stage = drawn(), ImageColor.getrgb(colours.EDGE)
    at = lambda x, y: page.getpixel((round(270 + x * RADIUS), round(270 + y * RADIUS)))
    for side in (-1, 1):
        assert at(side * 0.92, 0) != stage and at(side * 0.98, 0) == stage
        assert at(side * 0.85, 0.87) == stage  # her ends are oval
    assert at(0, -0.87) != stage and at(0, 0.87) != stage and at(0, 0.92) == stage
    near = lambda pixel, colour: max(abs(a - b) for a, b in zip(pixel, ImageColor.getrgb(colour))) < 6
    assert near(at(0, -0.7), colours.LID) and near(at(0, -0.2), colours.BODY)
    assert sum(at(0.6, 0.78)) < sum(at(-0.6, -0.2)) - 40  # shaded underneath


def test_her_shading_turns_with_her_and_goes_as_she_becomes_an_icon():
    lid = ImageColor.getrgb(colours.LID)
    over = drawn(tumble=180.0)
    assert max(abs(a - b) for a, b in zip(over.getpixel((270, 270 + 105)), lid)) < 6
    for icon in ("question", "phone", "envelope"):
        page = drawn(icon=icon, grown=1.0, turn=-mascot.AWAY)
        assert count(page, colours.LID, 4) == 0 and count(page, colours.BODY, 4) > 1000
    assert count(drawn(size=0.36), colours.LID, 6) > 200  # still there in the corner


def test_at_rest_she_looks_straight_at_us():
    rest = mascot.FACES["plain"][0]
    assert (rest.yaw, rest.pitch, rest.roll) == (0, 0, 0)
    assert sum(look == rest for look in mascot.FACES["plain"]) > len(mascot.FACES["plain"]) / 2
    page = drawn()
    for y in range(190, 380, 4):  # the same on both sides
        for x in range(4, 125, 4):
            left, right = page.getpixel((270 - x, y)), page.getpixel((269 + x, y))
            assert max(abs(a - b) for a, b in zip(left, right)) < 90, (x, y)


def test_what_is_painted_on_the_ball_goes_round_it():
    x, y, z = Ball(0, 0, 0).spot(0.3, -0.2)
    assert (x, y) == pytest.approx((0.3, -0.2)) and z > 0
    x, y, z = Ball(90, 0, 0).spot(0.0, 0.0)
    assert (x, y, z) == pytest.approx((1.0, 0.0, 0.0), abs=1e-9)  # at the right edge
    assert Ball(180, 0, 0).spot(0.0, 0.0)[2] == pytest.approx(-1.0)
    assert Ball(0, -30, 0).spot(0.0, 0.0)[1] < 0  # up is up
    square = [(-0.1, -0.1), (0.1, -0.1), (0.1, 0.1), (-0.1, 0.1)]
    assert Ball(180, 0, 0).outline(square) is None
    assert all(math.hypot(x, y) <= 1.0001 for x, y in Ball(88, 0, 0).outline(square))


def test_an_eye_thins_out_towards_the_edge():
    square = [(-0.1, 0.0), (0.1, 0.0)]
    wide = [seen[1][0] - seen[0][0] for seen in
            (Ball(yaw, 0, 0).outline(square) for yaw in (0, 40, 70))]
    assert wide[0] > wide[1] > wide[2] > 0


def test_turned_away_there_is_no_face():
    assert count(drawn(), colours.FACE) > 1000
    for side in (-1, 1):
        for looks in mascot.FACES.values():
            page = drawn(look=looks[0], turn=side * mascot.AWAY)
            assert count(page, colours.FACE) == 0


def test_every_expression_has_its_own_looks_and_an_unknown_one_is_plain():
    pages = {face: drawn(look=looks[0]).tobytes() for face, looks in mascot.FACES.items()}
    assert len(set(pages.values())) == len(pages)
    assert mascot.look_for("furious", 3.0) == mascot.look_for("plain", 3.0)


def test_she_goes_through_all_her_looks_at_uneven_times():
    for face, looks in mascot.FACES.items():
        slots = [mascot.look_for(face, moment / 10) for moment in range(2400)]
        assert {look for _, look in slots} == set(looks)
        changes = [index for index in range(1, 2400) if slots[index][0] != slots[index - 1][0]]
        assert len({b - a for a, b in zip(changes, changes[1:])}) > 1
        assert min(b - a for a, b in zip(changes, changes[1:])) >= 12  # never twitchy


def test_a_blink_shuts_fast_and_opens_gently():
    path = [mascot.lids(index / 100) for index in range(-5, 40)]
    assert path[0] == 1.0 and min(path) == 0.0 and path[-1] == 1.0
    assert path.index(0.0) - 5 == pytest.approx(8, abs=1)
    assert mascot.lids(0.12) == 0.0 and 0 < mascot.lids(0.22) < 1


def test_a_shut_eye_is_a_thin_line_and_a_smiling_one_is_a_bow():
    tall = lambda points: max(y for _, y in points) - min(y for _, y in points)
    open_, shut = mascot.eye(0.46, 0.21, 1.0, 0.0, 0.0), mascot.eye(0.46, 0.21, 0.0, 0.0, 0.0)
    assert tall(open_) == pytest.approx(0.46, abs=0.01) and tall(shut) < 0.07
    bow = mascot.eye(0.46, 0.21, 1.0, 1.0, 0.0)
    middle = min(bow, key=lambda point: abs(point[0]))
    assert middle[1] < max(bow, key=lambda point: point[0])[1]  # higher in the middle


def test_she_has_two_eyes_a_smile_and_blush():
    page = drawn()
    assert count(page, colours.BLUSH, 12) > 800
    dark = lambda x, y: sum(page.getpixel((round(270 + 150 * x), round(270 + 150 * y)))) < 200
    assert dark(-mascot.APART, mascot.EYES) and dark(mascot.APART, mascot.EYES)
    middle = next(y for y in range(400) if dark(0, 0.2 + y / 400))
    corner = next(y for y in range(400) if dark(0.15, 0.2 + y / 400))
    assert middle > corner  # up at the corners


def test_her_mouth_opens_with_her_voice():
    sizes = [count(drawn(voice=voice), colours.FACE) for voice in (0.0, 0.3, 0.6, 1.0)]
    assert sizes == sorted(sizes) and sizes[-1] > sizes[0] + 500


def test_every_mouth_is_one_closed_shape_inside_her_face():
    for looks in mascot.FACES.values():
        for look in looks:
            for voice in (0.0, 0.5, 1.0):
                spots = [spot for piece in mascot.mouth(look, voice) for spot in piece]
                assert max(abs(x) for x, _ in spots) < 0.25
                assert 0.0 < min(y for _, y in spots) and max(y for _, y in spots) < 0.6


def test_every_icon_is_its_own_shape_and_fits_beside_a_drifting_edge():
    pages = {None: drawn()}
    for icon in mascot.ICONS:
        page = pages[icon] = drawn(icon=icon, grown=1.0, moment=1.0, seconds=9,
                                   turn=-180 if icon == "ring" else -mascot.AWAY)
        box = [(x, y) for x in range(0, 540, 3) for y in range(0, 540, 3)
               if page.getpixel((x, y)) != ImageColor.getrgb(colours.EDGE)]
        assert min(x for x, _ in box) > 60 and max(x for x, _ in box) < 480, icon
        assert min(y for _, y in box) > 60 and max(y for _, y in box) < 480, icon
    assert len({page.tobytes() for page in pages.values()}) == len(pages)
    assert drawn(icon="spaceship", grown=1.0).tobytes() == drawn().tobytes()


def test_an_icon_grows_out_of_the_ball_without_a_jump():
    for icon in mascot.ICONS:
        last = None
        for step in range(41):
            now = count(drawn(icon=icon, grown=step / 40, turn=-mascot.AWAY), colours.BODY, 90)
            assert last is None or abs(now - last) < 7500, (icon, step)
            last = now


def test_the_seconds_are_written_on_her_back():
    assert count(drawn(icon="ring", grown=1.0, turn=0.0, seconds=20), colours.FACE) \
        == count(drawn(), colours.FACE)
    page = drawn(icon="ring", grown=1.0, turn=-180.0, seconds=20)
    assert count(page, colours.FACE) > 1500 and count(page, colours.BLUSH, 12) == 0


def test_the_seconds_never_poke_past_her_edge_as_she_turns():
    for turn in range(-180, 181, 10):
        page = drawn(icon="ring", grown=1.0, turn=turn, seconds=20)
        for x in [*range(100, 127), *range(414, 440)]:
            assert all(sum(page.getpixel((x, y))) > 200 for y in range(120, 420, 6)), turn


def test_ribbons_and_a_tumble_stay_on_the_tile():
    for moment in range(20):
        page = drawn(party=1.0, tumble=moment * 40.0, moment=moment / 7)
        edge = [page.getpixel((x, y)) for x in range(540) for y in (0, 539)] \
            + [page.getpixel((x, y)) for y in range(540) for x in (0, 539)]
        assert set(edge) == {ImageColor.getrgb(colours.EDGE)}
    assert drawn(party=1.0, moment=1.0).tobytes() != drawn(moment=1.0).tobytes()


def test_the_outlines_are_smooth_all_the_way_round():
    for shape in ("herself", "phone", "envelope"):
        edge = mascot.outline(shape)
        assert all(0.3 < far < 1.4 for far in edge)
        assert max(abs(a - b) for a, b in zip(edge, edge[1:] + edge[:1])) < 0.12
