"""Tests for word pairs (CHE-11)."""

import random

import pytest

from game import Game, WordPair
from game.words import WORD_BANK, _PairAnswer, choose_pair, generate_pair, is_valid_pair, pick_from_bank
from tests.fake_claude import FakeClaude, api_down


def test_every_curated_pair_is_valid_and_unique():
    assert all(is_valid_pair(p) for p in WORD_BANK)
    keys = [frozenset((p.common.lower(), p.odd.lower())) for p in WORD_BANK]
    assert len(keys) == len(set(keys))


def test_every_curated_pair_can_start_a_game():
    for pair in WORD_BANK:
        game = Game(random.Random(0))
        for name in ["Ana", "Ben", "Cy"]:
            game.add_player(name)
        game.start_game(pair)


@pytest.mark.parametrize(
    "pair",
    [
        WordPair("Candy", "Twix", "twix"),
        WordPair("Candy", "Fish", "Swedish Fish"),
        WordPair("Candy", "Twix", ""),
        WordPair("", "Twix", "Kit Kat"),
        WordPair("Candy", "Twix", "x" * 31),
    ],
)
def test_bad_pairs_are_rejected(pair):
    assert not is_valid_pair(pair)


def test_bank_pick_is_repeatable_with_a_seed():
    assert pick_from_bank(random.Random(7)) == pick_from_bank(random.Random(7))


def test_bank_pick_avoids_used_pairs_in_either_order():
    rng = random.Random(3)
    used = set()
    for _ in range(len(WORD_BANK)):
        used.add(pick_from_bank(rng, used))
    canonical = {frozenset((p.common, p.odd)) for p in used}
    assert len(canonical) == len(WORD_BANK)


def test_bank_pick_repeats_once_everything_was_played():
    assert pick_from_bank(random.Random(1), set(WORD_BANK)) is not None


def test_bank_pick_sometimes_swaps_which_word_is_odd():
    rng = random.Random(0)
    first = WORD_BANK[0]
    picks = {pick_from_bank(rng, set(WORD_BANK) - {first}) for _ in range(40)}
    assert {first, WordPair(first.category, first.odd, first.common)} <= picks


def test_generated_pair_is_used_when_valid():
    claude = FakeClaude(_PairAnswer(category=" Snacks ", common="Doritos", odd="Cheetos"))
    pair = generate_pair(claude, category="Snacks")
    assert pair == WordPair("Snacks", "Doritos", "Cheetos")
    assert "Snacks" in claude.prompt
    assert claude.calls[0]["model"] == "claude-opus-5-5"


def test_generated_pair_avoids_words_already_played():
    used = {WordPair("Snacks", "Doritos", "Cheetos")}
    claude = FakeClaude(_PairAnswer(category="Snacks", common="doritos", odd="Pringles"))
    assert generate_pair(claude, avoid=used) is None
    assert "Doritos" in claude.prompt


@pytest.mark.parametrize(
    "claude",
    [
        FakeClaude(api_down()),
        FakeClaude(_PairAnswer(category="Candy", common="Fish", odd="Swedish Fish")),
        FakeClaude(_PairAnswer(category="Candy", common="Twix", odd="Kit Kat"), stop_reason="refusal"),
        FakeClaude(None),
    ],
    ids=["api-error", "invalid-pair", "refusal", "no-output"],
)
def test_choose_pair_falls_back_to_the_bank(claude):
    pair = choose_pair(random.Random(2), claude)
    canonical = {frozenset((p.common, p.odd)) for p in WORD_BANK}
    assert frozenset((pair.common, pair.odd)) in canonical


def test_choose_pair_without_a_client_uses_the_bank():
    assert choose_pair(random.Random(5)) == pick_from_bank(random.Random(5))
