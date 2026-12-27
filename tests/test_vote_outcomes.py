"""Tie votes and unanimous votes (CHE-25).

docs/RULES.md: the group wins only if the Impostor alone has the most votes. A
tie for the most votes, or no votes, lets the Impostor win.

The first test checks every possible set of votes against that rule, written
out here on its own, so it does not share code with `Game._tally`.
"""

import itertools
import random
from collections import Counter

import pytest

from game import MAX_PLAYERS, MIN_PLAYERS, Choice, Game, Outcome, Phase, WordPair, script
from imessage.play import recap_text

PAIR = WordPair(category="Candy", common="Sour Patch Kids", odd="Swedish Fish")
EVERYONE = ["Ana", "Ben", "Cy", "Di", "Eve", "Fay", "Gus", "Hal"]
SIZES = range(MIN_PLAYERS, MAX_PLAYERS + 1)


def at_voting(size: int, seed: int = 1) -> Game:
    names = EVERYONE[:size]
    game = Game(random.Random(seed))
    for name in names:
        game.add_player(name)
    game.start_game(PAIR)
    for name in names:
        game.confirm_word(name)
    while game.current_speaker:
        game.record_clue(game.current_speaker, "a clue")
    game.end_interrogation()
    for name in names:
        game.record_decision(name, Choice.VOTE)
    game.end_discussion()
    assert game.phase is Phase.VOTING
    return game


def crew(game: Game) -> list[str]:
    return [p for p in game.players if p != game.impostor]


def cast(game: Game, votes: dict[str, str]) -> None:
    """Record the votes, then close voting if someone abstained."""
    for voter, target in votes.items():
        game.record_vote(voter, target)
    if game.phase is Phase.VOTING:
        game.close_voting()


def group_should_win(votes: dict[str, str], impostor: str) -> bool:
    """The rule from docs/RULES.md, on its own: the Impostor alone has the most votes."""
    counts = Counter(votes.values())
    return counts[impostor] > max((n for p, n in counts.items() if p != impostor), default=0)


# ---- every possible vote ----------------------------------------------------


@pytest.mark.parametrize("size", [3, 4, 5])
def test_every_possible_vote_follows_the_rule(size):
    """Each player votes for any other player or abstains: every combination."""
    names = EVERYONE[:size]
    choices = [[None] + [t for t in names if t != voter] for voter in names]
    checked = 0
    for picks in itertools.product(*choices):
        game = at_voting(size)
        impostor = game.impostor
        votes = {voter: target for voter, target in zip(names, picks) if target}
        cast(game, votes)

        result = game.result
        won = group_should_win(votes, impostor)
        assert result.outcome is (Outcome.CREW_WINS if won else Outcome.IMPOSTOR_WINS), votes
        counts = Counter(votes.values())
        top = max(counts.values(), default=0)
        assert sorted(result.accused) == sorted(p for p in names if top and counts[p] == top)
        winners = crew(game) if won else [impostor]
        assert result.scores == {p: int(p in winners) for p in names}, votes
        checked += 1
    assert checked == size ** size


# ---- unanimous votes ----------------------------------------------------------


@pytest.mark.parametrize("size", SIZES)
def test_the_group_wins_when_everyone_else_votes_for_the_impostor(size):
    """Whoever the Impostor votes for, one vote can't beat or tie the rest."""
    for impostors_pick in range(size - 1):
        game = at_voting(size)
        impostor = game.impostor
        others = crew(game)
        cast(game, {p: impostor for p in others} | {impostor: others[impostors_pick]})

        assert game.result.outcome is Outcome.CREW_WINS
        assert game.result.accused == [impostor]
        assert game.scores == {p: int(p != impostor) for p in game.players}


@pytest.mark.parametrize("size", SIZES)
def test_the_group_wins_a_unanimous_vote_when_the_impostor_does_not_vote(size):
    game = at_voting(size)
    impostor = game.impostor
    cast(game, {p: impostor for p in crew(game)})

    assert game.result.outcome is Outcome.CREW_WINS
    assert impostor not in game.result.votes
    assert game.scores[impostor] == 0


@pytest.mark.parametrize("size", SIZES)
def test_the_impostor_wins_when_everyone_votes_for_the_same_wrong_player(size):
    game = at_voting(size)
    impostor = game.impostor
    scapegoat, other = crew(game)[:2]
    cast(game, {p: scapegoat for p in game.players if p != scapegoat} | {scapegoat: other})

    assert game.result.outcome is Outcome.IMPOSTOR_WINS
    assert game.result.accused == [scapegoat]
    assert game.scores == {p: int(p == impostor) for p in game.players}


def test_a_unanimous_win_is_announced_and_recapped_as_a_group_win():
    game = at_voting(4)
    impostor = game.impostor
    others = crew(game)
    cast(game, {p: impostor for p in others} | {impostor: others[0]})

    spoken = script.reveal_facts(game.result)
    assert f"Most of you voted for {impostor}." in spoken
    assert "The group wins!" in spoken
    assert f"{impostor} was the Impostor and got caught" in recap_text(game.result)


# ---- tie votes ----------------------------------------------------------------


def test_a_tie_between_the_impostor_and_one_other_lets_the_impostor_win():
    game = at_voting(4)
    impostor = game.impostor
    a, b, c = crew(game)
    cast(game, {a: impostor, b: impostor, c: a, impostor: a})

    assert game.result.outcome is Outcome.IMPOSTOR_WINS
    assert sorted(game.result.accused) == sorted([impostor, a])
    assert game.scores == {p: int(p == impostor) for p in game.players}


def test_a_tie_between_two_other_players_lets_the_impostor_win():
    game = at_voting(5)
    impostor = game.impostor
    a, b, c, d = crew(game)
    cast(game, {a: b, c: b, b: a, d: a, impostor: c})

    assert game.result.outcome is Outcome.IMPOSTOR_WINS
    assert sorted(game.result.accused) == sorted([a, b])
    assert impostor not in game.result.accused


def test_three_players_each_with_one_vote_is_a_tie():
    game = at_voting(3)
    impostor = game.impostor
    a, b = crew(game)
    cast(game, {a: impostor, b: a, impostor: b})

    assert game.result.outcome is Outcome.IMPOSTOR_WINS
    assert sorted(game.result.accused) == sorted(game.players)


def test_the_impostors_own_vote_can_turn_a_group_lead_into_a_tie():
    game = at_voting(4)
    impostor = game.impostor
    a, b, c = crew(game)
    for voter, target in {a: impostor, b: impostor, c: a}.items():
        game.record_vote(voter, target)
    assert game.phase is Phase.VOTING  # 2 to 1 for the Impostor, one vote to come

    game.record_vote(impostor, a)

    assert game.result.outcome is Outcome.IMPOSTOR_WINS


def test_a_tie_when_time_runs_out_with_votes_missing():
    game = at_voting(4)
    impostor = game.impostor
    a, b, _ = crew(game)
    cast(game, {a: impostor, b: a})

    assert game.result.outcome is Outcome.IMPOSTOR_WINS
    assert sorted(game.result.accused) == sorted([impostor, a])
    assert len(game.result.votes) == 2


def test_changing_a_vote_before_the_last_one_breaks_a_tie():
    game = at_voting(4)
    impostor = game.impostor
    a, b, c = crew(game)
    for voter, target in {a: impostor, b: impostor, c: a}.items():
        game.record_vote(voter, target)
    game.record_vote(c, impostor)  # c changes their mind
    game.record_vote(impostor, a)

    assert game.result.outcome is Outcome.CREW_WINS
    assert game.result.accused == [impostor]


def test_a_player_leaving_mid_vote_can_leave_a_tie():
    game = at_voting(5)
    impostor = game.impostor
    a, b, c, d = crew(game)
    for voter, target in {a: impostor, b: impostor, c: a}.items():
        game.record_vote(voter, target)
    game.remove_player(b)  # their vote for the Impostor goes with them
    cast(game, {d: a, impostor: d})

    assert game.result.outcome is Outcome.IMPOSTOR_WINS
    assert game.result.accused == [a]


def test_a_tie_is_announced_and_recapped_as_an_impostor_win():
    game = at_voting(4)
    impostor = game.impostor
    a, b, c = crew(game)
    cast(game, {a: impostor, b: impostor, c: a, impostor: a})

    spoken = script.reveal_facts(game.result)
    assert "It's a tie between" in spoken
    assert impostor in spoken and a in spoken
    assert "a tie means the Impostor gets away. The Impostor wins!" in spoken
    assert f"The Impostor wins! It was {impostor}." in recap_text(game.result)
    assert script.winner_caption(game.result) == f"{impostor.upper()} WINS"
