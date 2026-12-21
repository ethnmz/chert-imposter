"""Tests for the daily theme, twist and streak (CHE-14)."""

import random
from datetime import date, timedelta

import pytest

from game import Game, Outcome, WordPair
from game.daily import (
    EPOCH,
    PACKS,
    TWISTS,
    Streak,
    at_risk,
    counts_for_streak,
    daily_pair,
    daily_theme,
    record_game,
    streak_on,
    theme_intro,
    tomorrow_teaser,
)
from game.words import _PairAnswer, is_valid_pair
from tests.fake_claude import FakeClaude

DAY = date(2027, 1, 4)


def days(start: date, count: int) -> list[date]:
    return [start + timedelta(days=i) for i in range(count)]


# ---- packs ------------------------------------------------------------------


def test_every_pack_pair_is_valid_and_can_start_a_game():
    for name, pairs in PACKS.items():
        assert len(pairs) >= 5
        for common, odd in pairs:
            pair = WordPair(name, common, odd)
            assert is_valid_pair(pair), pair
            game = Game(random.Random(0))
            for player in ["Ana", "Ben", "Cy"]:
                game.add_player(player)
            game.start_game(pair)


def test_no_pair_appears_in_two_packs():
    seen = [frozenset(pair) for pairs in PACKS.values() for pair in pairs]
    assert len(seen) == len(set(seen))


# ---- daily theme --------------------------------------------------------------


def test_same_date_gives_the_same_theme():
    assert daily_theme(DAY) == daily_theme(DAY)


def test_every_pack_is_used_once_per_cycle():
    for cycle in range(3):
        start = EPOCH + timedelta(days=cycle * len(PACKS))
        names = [daily_theme(d).name for d in days(start, len(PACKS))]
        assert sorted(names) == sorted(PACKS)


def test_dates_before_the_epoch_still_work():
    names = [daily_theme(d).name for d in days(EPOCH - timedelta(days=len(PACKS)), len(PACKS))]
    assert sorted(names) == sorted(PACKS)


def test_theme_pairs_are_the_pack_in_a_daily_order_and_direction():
    theme = daily_theme(DAY)
    assert {frozenset((p.common, p.odd)) for p in theme.pairs} == {frozenset(p) for p in PACKS[theme.name]}
    assert all(p.category == theme.name for p in theme.pairs)
    assert theme.twist in TWISTS


def test_which_word_is_odd_varies_across_days():
    directions = set()
    for d in days(EPOCH, len(PACKS) * 4):
        for pair in daily_theme(d).pairs:
            if {pair.common, pair.odd} == {"Coffee", "Energy drink"}:
                directions.add(pair.odd)
    assert directions == {"Coffee", "Energy drink"}


def test_twists_vary_and_some_days_have_none():
    twists = {daily_theme(d).twist for d in days(EPOCH, 60)}
    assert None in twists and len(twists) >= 4


# ---- daily pair ---------------------------------------------------------------


def test_daily_pair_walks_the_pack_then_falls_back_to_the_theme():
    theme = daily_theme(DAY)
    used: set[WordPair] = set()
    for expected in theme.pairs:
        pair = daily_pair(DAY, used, random.Random(1))
        assert pair == expected
        used.add(pair)

    claude = FakeClaude(_PairAnswer(category=theme.name, common="Alpha", odd="Bravo"))
    extra = daily_pair(DAY, used, random.Random(1), claude)
    assert {extra.common, extra.odd} == {"Alpha", "Bravo"}
    assert theme.name in claude.prompt


def test_daily_pair_skips_pairs_played_in_either_direction():
    first = daily_theme(DAY).pairs[0]
    swapped = WordPair(first.category, first.odd, first.common)
    assert daily_pair(DAY, {swapped}, random.Random(1)) == daily_theme(DAY).pairs[1]


def test_daily_pair_without_claude_still_returns_a_valid_pair_after_the_pack():
    used = set(daily_theme(DAY).pairs)
    assert is_valid_pair(daily_pair(DAY, used, random.Random(1)))


# ---- streaks --------------------------------------------------------------------


def test_first_game_starts_a_streak():
    s = record_game(Streak(), DAY)
    assert (s.current, s.best, s.last_day, s.days_played, s.games) == (1, 1, DAY, 1, 1)


def test_more_games_the_same_day_count_games_not_days():
    s = record_game(record_game(Streak(), DAY), DAY)
    assert (s.current, s.days_played, s.games) == (1, 1, 2)


def test_consecutive_days_grow_the_streak():
    s = Streak()
    for d in days(DAY, 4):
        s = record_game(s, d)
    assert (s.current, s.best, s.days_played) == (4, 4, 4)


def test_a_missed_day_resets_the_streak_but_keeps_the_best():
    s = Streak()
    for d in days(DAY, 3):
        s = record_game(s, d)
    s = record_game(s, DAY + timedelta(days=4))
    assert (s.current, s.best, s.days_played) == (1, 3, 4)


def test_an_earlier_date_counts_the_game_but_never_moves_the_streak():
    s = record_game(record_game(Streak(), DAY), DAY + timedelta(days=1))
    later = record_game(s, DAY)
    assert (later.current, later.last_day, later.days_played, later.games) == (2, s.last_day, 2, 3)


def test_streak_on_a_day_is_zero_once_it_has_broken():
    s = record_game(Streak(), DAY)
    assert streak_on(s, DAY) == 1
    assert streak_on(s, DAY + timedelta(days=1)) == 1
    assert streak_on(s, DAY + timedelta(days=2)) == 0
    assert streak_on(Streak(), DAY) == 0


def test_at_risk_only_the_day_after_playing():
    s = record_game(Streak(), DAY)
    assert not at_risk(s, DAY)
    assert at_risk(s, DAY + timedelta(days=1))
    assert not at_risk(s, DAY + timedelta(days=2))
    assert not at_risk(Streak(), DAY)


def test_streak_survives_json():
    import json

    s = record_game(record_game(Streak(), DAY), DAY + timedelta(days=1))
    assert Streak.from_dict(json.loads(json.dumps(s.to_dict()))) == s
    assert Streak.from_dict(Streak().to_dict()) == Streak()


@pytest.mark.parametrize(
    ("outcome", "counts"),
    [
        (Outcome.CREW_WINS, True),
        (Outcome.IMPOSTOR_WINS, True),
        (Outcome.IMPOSTOR_LEFT, False),
        (Outcome.NOT_ENOUGH_PLAYERS, False),
    ],
)
def test_only_games_played_to_a_real_reveal_count(outcome, counts):
    class FakeResult:
        pass

    result = FakeResult()
    result.outcome = outcome
    assert counts_for_streak(result) is counts


# ---- host lines -------------------------------------------------------------------


def a_day_with_a_twist() -> date:
    return next(d for d in days(EPOCH, 60) if daily_theme(d).twist)


def a_day_without_a_twist() -> date:
    return next(d for d in days(EPOCH, 60) if daily_theme(d).twist is None)


def test_intro_names_the_theme_and_twist():
    d = a_day_with_a_twist()
    theme = daily_theme(d)
    assert theme_intro(theme, Streak()) == f"Today's theme is {theme.name}. Today's twist: {theme.twist}"
    plain = daily_theme(a_day_without_a_twist())
    assert theme_intro(plain, Streak()) == f"Today's theme is {plain.name}."


def test_intro_mentions_a_streak_at_stake_or_already_extended():
    d = a_day_without_a_twist()
    yesterday = record_game(record_game(Streak(), d - timedelta(days=2)), d - timedelta(days=1))
    assert theme_intro(daily_theme(d), yesterday).endswith("You're on a 2-day streak. Finish a game to make it 3.")
    today = record_game(yesterday, d)
    assert theme_intro(daily_theme(d), today).endswith("You're on a 3-day streak.")
    broken = record_game(Streak(), d - timedelta(days=5))
    assert "streak" not in theme_intro(daily_theme(d), broken)


def test_teaser_names_tomorrows_theme_and_the_streak_at_stake():
    tomorrow = daily_theme(DAY + timedelta(days=1)).name
    two = record_game(record_game(Streak(), DAY - timedelta(days=1)), DAY)
    assert tomorrow_teaser(DAY, two) == f"Tomorrow's theme is {tomorrow}. Play tomorrow to keep your 2-day streak."
    one = record_game(Streak(), DAY)
    assert tomorrow_teaser(DAY, one).endswith("Play tomorrow to start a streak.")
    assert tomorrow_teaser(DAY, Streak()).endswith("See you then!")


def test_teaser_warns_when_today_has_no_finished_game_yet():
    yesterday = record_game(record_game(Streak(), DAY - timedelta(days=2)), DAY - timedelta(days=1))
    assert tomorrow_teaser(DAY, yesterday).endswith("Finish a game today to keep your 2-day streak.")
