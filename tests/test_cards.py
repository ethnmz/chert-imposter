"""The picture cards texted to players (CHE-76)."""
import io
import math

import numpy as np
import pytest
from PIL import Image, ImageColor, ImageDraw

from facetime import look, mascots
from facetime.look import PANEL
from facetime.mascots import CAST
from game.words import MAX_WORD_LENGTH
from imessage import cards
from tests.test_look import contrast


def opened(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    assert image.format == "JPEG" and image.width == cards.SENT_WIDTH
    return image


def test_cards_are_small_enough_to_send_fast():
    everyone = {f"Player number {n}": n for n in range(8)}
    for card in (cards.prompt_card("Your secret word", "Sour Patch Kids", chip="Candy"),
                 cards.choice_card("Who?", list(enumerate(everyone, 1))),
                 cards.result_card("Done", "Yes", facts=[("A", "b"), ("C", "d")], scores=everyone)):
        opened(card)
        assert len(card) < 200_000


@pytest.mark.parametrize("word", ["Tea", "Sour Patch Kids", "The Lord of the Rings Trilogy",
                                  "W" * MAX_WORD_LENGTH, "WWWWWWWW WWWWWW WWWWWW WWWWWWW"])
def test_a_secret_word_is_never_cut_short_and_stays_on_its_panel(word):
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    assert " ".join(cards._wrapped(draw, word, 190, 940)) == word
    image = opened(cards.prompt_card("Your secret word", word, chip="Candy"))
    for x in (68, image.width - 68):  # the panel's own colour down both sides of the word
        for y in range(350, 500, 5):
            assert max(abs(a - b) for a, b in zip(image.getpixel((x, y)), PANEL)) < 12
    # A clear gap between the word and the line above it, and the category below it.
    for top in (335, 509):
        row = [image.getpixel((x, top)) for x in range(70, image.width - 70, 3)]
        assert all(max(abs(a - b) for a, b in zip(pixel, PANEL)) < 24 for pixel in row)


def test_the_card_for_either_word_is_laid_out_the_same():
    one, two = (opened(cards.prompt_card("Your secret word", word, chip="Candy", foot="Bye"))
                for word in ("Mint", "Gum"))
    assert one.size == two.size
    for box in ((0, 0, 900, 340), (0, 520, 900, 675)):  # everything but the word
        assert one.crop(box).resize((60, 30)).tobytes() == pytest.approx(
            two.crop(box).resize((60, 30)).tobytes(), abs=3)


def test_players_level_on_points_share_a_place():
    assert cards.ranked({"cy": 2, "Ben": 2, "Ana": 3, "Di": 0}) == [
        (1, "Ana", 3), (2, "Ben", 2), (2, "cy", 2), (4, "Di", 0)]


def test_emoji_are_left_out_and_unknown_letters_are_refused():
    assert cards.drawable("Ana 🎉") == "Ana" and cards.drawable("José’s") == "José’s"
    for text in ("寿司", "Аня", "🎉", ""):
        with pytest.raises(cards.CannotDraw):
            cards.drawable(text)


def test_a_card_grows_with_its_rows():
    def tall(make, *sizes):
        return [opened(make(n)).height for n in sizes]
    for heights in (tall(lambda n: cards.choice_card("Who?", [(i, "Ana") for i in range(n)]), 2, 4, 7),
                    tall(lambda n: cards.result_card("Done", "Yes", scores={str(i): i for i in range(n)}),
                         0, 3, 8)):
        assert heights == sorted(set(heights))


def test_a_win_has_rays_and_a_stopped_game_does_not():
    gold = ImageColor.getrgb(cards.ACCENT)

    def near_gold(party):
        image = opened(cards.result_card("Done", "Yes", party=party)).crop((0, 0, 900, 300))
        return (np.abs(np.asarray(image).astype(int) - gold).max(axis=2) < 20).sum()
    assert near_gold(True) > 5000 and near_gold(False) == 0


def side(data, who):
    """How far the strip down the card's left side is from `who`'s background colours."""
    image = opened(data)
    mean = image.crop((0, 0, 36, image.height)).resize((1, 1), Image.BOX).getpixel((0, 0))
    edge, centre = (ImageColor.getrgb(c) for c in (who.backdrop.edge, who.backdrop.centre))
    return min(math.dist(mean, [a + (b - a) * part / 10 for a, b in zip(edge, centre)])
               for part in range(11))


@pytest.mark.parametrize("who", CAST.values(), ids=CAST)
def test_every_card_is_on_the_background_of_the_mascot_on_the_call(who):
    people = [(1, "Ana", None), (2, "Ben", None), (3, "Cy", None)]
    for data in (cards.prompt_card("Your secret word", "Mint", chip="Candy", foot="Bye", who=who),
                 cards.choice_card("Who?", [(1, "Ana"), (2, "Ben")], foot="Bye", who=who),
                 cards.photo_card("Who?", people, foot="Bye", who=who),
                 cards.photo_result_card("Done", "Yes", "", [[("Ana", None, [("Kiss", "Ben")])] * 3] * 3,
                                         party=False, who=who),
                 cards.result_card("Done", "Yes", facts=[("A", "b")], scores={"Ana": 1},
                                   party=False, who=who)):
        assert side(data, who) < 26
        others = [side(data, other) for other in CAST.values() if other is not who]
        assert side(data, who) < min(others)


@pytest.mark.parametrize("who", CAST.values(), ids=CAST)
def test_type_can_be_read_on_every_background(who):
    for height in (698, 900, 1130, 2200):
        page = cards._stage(who, height).resize((60, height // 20), Image.BOX)
        colours = ["#%02x%02x%02x" % page.getpixel((x, y))
                   for x in range(page.width) for y in range(page.height)]
        poor = [c for c in colours if contrast(look.INK, c) < 2.8 or contrast(look.SOFT, c) < 2.8]
        assert len(poor) < len(colours) * 0.03, (height, poor[:3])  # a moon may be bright
    panel = "#%02x%02x%02x" % PANEL
    assert contrast(who.backdrop.idle or who.backdrop.light, panel) >= 3  # the places
    assert contrast(look.SCORE, "#%02x%02x%02x" % cards._leader(who)) >= 4.5


def test_a_tall_card_has_more_hearts_not_bigger_ones():
    who = mascots.pick("kiss marry kill")
    short, tall = (np.asarray(cards._stage(who, height)).astype(int) for height in (1130, 2200))

    def heart_rows(page):  # along the left edge: runs of rows where a heart is
        strip = page[:, 0:60, 1].max(axis=1) > page[:, 0:60, 1].min(axis=1) + 8
        runs = np.diff(np.concatenate(([0], strip.astype(int), [0])))
        return np.flatnonzero(runs == -1) - np.flatnonzero(runs == 1)
    assert len(heart_rows(tall)) > len(heart_rows(short))
    # They come in sizes from 0.8 to 1.2. Stretched to the tall card they'd be twice as big.
    assert max(heart_rows(tall)) < max(heart_rows(short)) * 1.5
