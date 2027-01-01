"""Tests for word pairs (CHE-11)."""

import random

import pytest

from game import Game, WordPair
from game.words import (
    CATEGORIES,
    HISTORY_SIZE,
    OBVIOUS_PAIRS,
    RECENT_CATEGORIES,
    WORD_BANK,
    PlayedPairs,
    _PairAnswer,
    choose_pair,
    generate_pair,
    is_valid_pair,
    pick_category,
    pick_from_bank,
)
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


# ---- fresh pairs across calls (CHE-31) -------------------------------------------


def swapped(pair):
    return WordPair(pair.category, pair.odd, pair.common)


def test_played_pairs_are_remembered_by_the_next_call(tmp_path):
    path = tmp_path / "played_pairs.json"
    first = PlayedPairs(path)
    first.add(WORD_BANK[0])
    first.add(WORD_BANK[5])
    assert PlayedPairs(path).pairs == [WORD_BANK[0], WORD_BANK[5]]


def test_a_new_call_does_not_repeat_the_last_calls_pair(tmp_path):
    """The playtest bug: one game per call, and the pair came back each call."""
    path = tmp_path / "played_pairs.json"
    seen = []
    for call in range(len(WORD_BANK)):
        played = PlayedPairs(path)  # a new call: only the file carries over
        pair = choose_pair(random.Random(0), used=played.pairs,
                           avoid_categories=played.recent_categories())
        played.add(pair)
        seen.append(frozenset((pair.common, pair.odd)))
    assert len(set(seen)) == len(WORD_BANK)


def test_replaying_a_pair_moves_it_to_the_end_in_either_order():
    played = PlayedPairs()
    played.add(WORD_BANK[0]); played.add(WORD_BANK[1]); played.add(swapped(WORD_BANK[0]))
    assert played.pairs == [WORD_BANK[1], swapped(WORD_BANK[0])]


def test_the_history_keeps_only_the_latest_pairs(tmp_path):
    path = tmp_path / "played_pairs.json"
    played = PlayedPairs(path, size=3)
    for pair in WORD_BANK[:5]:
        played.add(pair)
    assert played.pairs == list(WORD_BANK[2:5])
    assert PlayedPairs(path, size=3).pairs == list(WORD_BANK[2:5])
    assert HISTORY_SIZE >= len(WORD_BANK)


@pytest.mark.parametrize("text", ["not json", '{"a": 1}', '[{"category": "Candy"}]', "[1, 2]"])
def test_an_unreadable_history_file_starts_empty(tmp_path, text):
    path = tmp_path / "played_pairs.json"
    path.write_text(text)
    played = PlayedPairs(path)
    assert played.pairs == []
    played.add(WORD_BANK[0])  # and is overwritten with a good one
    assert PlayedPairs(path).pairs == [WORD_BANK[0]]


def test_a_history_that_cannot_be_saved_still_works_for_this_call(tmp_path):
    played = PlayedPairs(tmp_path / "missing-folder" / "played_pairs.json")
    played.add(WORD_BANK[0])
    assert played.pairs == [WORD_BANK[0]]


def test_recent_categories_are_newest_first():
    played = PlayedPairs()
    for category in ("Candy", "Drinks", "Animals", "Places"):
        played.add(next(p for p in WORD_BANK if p.category == category))
    assert played.recent_categories(3) == ["Places", "Animals", "Drinks"]


def test_the_category_for_claude_avoids_recent_ones_ignoring_case():
    avoid = [c.upper() for c in CATEGORIES[:-1]]
    assert pick_category(random.Random(4), avoid) == CATEGORIES[-1]
    assert pick_category(random.Random(4), CATEGORIES) in CATEGORIES  # all used: any


def test_claude_is_asked_for_a_category_away_from_the_last_ones():
    claude = FakeClaude(_PairAnswer(category="Snacks", common="Doritos", odd="Cheetos"))
    choose_pair(random.Random(1), claude, avoid_categories=["Candy", "Fast food"])
    asked = claude.prompt.split("The category is: ")[1].split("\n")[0]
    assert asked in CATEGORIES and asked not in ("Candy", "Fast food")


def test_claude_gets_different_prompts_across_calls():
    """With no category, a fixed prompt let Claude answer the same pair every call."""
    prompts = set()
    for seed in range(6):
        claude = FakeClaude(_PairAnswer(category="Snacks", common="Doritos", odd="Cheetos"))
        choose_pair(random.Random(seed), claude)
        prompts.add(claude.prompt)
    assert len(prompts) > 1


def test_a_given_category_is_kept():
    claude = FakeClaude(_PairAnswer(category="Snacks", common="Doritos", odd="Cheetos"))
    choose_pair(random.Random(1), claude, category="Snacks", avoid_categories=["Snacks"])
    assert "The category is: Snacks" in claude.prompt


def test_the_bank_avoids_recent_categories_while_it_can():
    recent = ["Candy", "Apps", "Animals"]
    picks = {pick_from_bank(random.Random(s), avoid_categories=recent).category for s in range(30)}
    assert picks and not picks & set(recent)
    only_candy_left = [p for p in WORD_BANK if p.category != "Candy"]
    assert pick_from_bank(random.Random(0), only_candy_left, ["Candy"]).category == "Candy"


def test_the_bank_treats_a_played_pair_as_played_ignoring_case_and_order():
    used = [WordPair(p.category, p.odd.upper(), p.common.lower()) for p in WORD_BANK[1:]]
    pick = pick_from_bank(random.Random(0), used)
    assert frozenset((pick.common, pick.odd)) == frozenset((WORD_BANK[0].common, WORD_BANK[0].odd))


# ---- less obvious, more varied pairs (CHE-36) --------------------------------


def test_the_bank_has_no_obvious_twins():
    obvious = {frozenset(w.lower() for w in pair) for pair in OBVIOUS_PAIRS}
    assert not [p for p in WORD_BANK if frozenset((p.common.lower(), p.odd.lower())) in obvious]


@pytest.mark.parametrize("common, odd", [("Tennis", "Pickleball"), ("pickleball", "TENNIS")])
def test_an_obvious_twin_from_claude_is_rejected(common, odd):
    claude = FakeClaude(_PairAnswer(category="Sports", common=common, odd=odd))
    assert generate_pair(claude) is None


def test_the_bank_is_spread_over_many_categories():
    counts = {}
    for pair in WORD_BANK:
        counts[pair.category] = counts.get(pair.category, 0) + 1
    assert len(counts) >= 20 and max(counts.values()) <= 4


def test_games_in_a_row_come_from_different_categories():
    """With Claude down, a whole evening of games still changes subject every time."""
    for seed in range(20):
        rng, played = random.Random(seed), PlayedPairs()
        for _ in range(RECENT_CATEGORIES + 1):
            played.add(choose_pair(rng, used=played.pairs,
                                   avoid_categories=played.recent_categories()))
        assert len({p.category for p in played.pairs}) == RECENT_CATEGORIES + 1


# ---- the curated database (CHE-48) -------------------------------------------


def test_the_bank_is_the_json_file_and_holds_over_a_hundred_pairs():
    from game.words import BANK_FILE, load_bank

    assert BANK_FILE.name == "word_pairs.json"
    assert load_bank() == WORD_BANK
    assert len(WORD_BANK) >= 100


def test_a_bad_entry_in_the_file_is_skipped(tmp_path):
    from game.words import load_bank

    path = tmp_path / "pairs.json"
    path.write_text('[{"category": "Candy", "common": "Twix", "odd": "twix"},'
                    ' {"category": " Snacks ", "common": "Popcorn", "odd": "Pretzels"}]')
    assert load_bank(path) == (WordPair("Snacks", "Popcorn", "Pretzels"),)


def test_a_file_with_no_usable_pairs_is_an_error(tmp_path):
    from game.words import load_bank

    path = tmp_path / "pairs.json"
    path.write_text('[{"category": "Candy", "common": "Twix", "odd": ""}]')
    with pytest.raises(ValueError):
        load_bank(path)


def test_after_the_whole_bank_the_longest_unplayed_come_back_first():
    history = list(WORD_BANK)  # oldest first
    oldest = {frozenset((p.common, p.odd)) for p in history[: len(history) // 4]}
    for seed in range(30):
        pick = pick_from_bank(random.Random(seed), history)
        assert frozenset((pick.common, pick.odd)) in oldest


def test_a_long_run_of_calls_rotates_through_the_whole_bank_twice(tmp_path):
    """Two full rotations: no pair comes back until every other one has been played."""
    played = PlayedPairs(tmp_path / "played.json")
    rng, seen = random.Random(3), []
    for _ in range(2 * len(WORD_BANK)):
        pair = choose_pair(rng, used=played.pairs, avoid_categories=played.recent_categories())
        played.add(pair)
        seen.append(frozenset((pair.common, pair.odd)))
    assert len(set(seen[: len(WORD_BANK)])) == len(WORD_BANK)
    gaps = [seen.index(key, i + 1) - i for i, key in enumerate(seen[: len(WORD_BANK)]) if key in seen[i + 1:]]
    assert min(gaps) >= len(WORD_BANK) * 3 // 4
