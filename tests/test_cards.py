"""The picture cards texted to players (CHE-76)."""
import io

import numpy as np
import pytest
from PIL import Image, ImageColor, ImageDraw

from facetime.look import PANEL
from game.words import MAX_WORD_LENGTH
from imessage import cards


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
