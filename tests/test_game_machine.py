"""Tests for the Impostor state machine: every transition and edge case (CHE-17)."""

import json
import random

import pytest

from game import FULL, MAX_PLAYERS, MAX_ROUNDS, QUICK, Choice, Game, GameError, Outcome, Phase, WordPair

PAIR = WordPair(category="Candy", common="Sour Patch Kids", odd="Swedish Fish")
NAMES = ["Ana", "Ben", "Cy", "Di"]


def lobby(names=NAMES, seed=1) -> Game:
    game = Game(random.Random(seed))
    for name in names:
        game.add_player(name)
    return game


def at_clues(names=NAMES, seed=1) -> Game:
    game = lobby(names, seed)
    game.start_game(PAIR)
    for name in names:
        game.confirm_word(name)
    return game


def play_round(game: Game) -> None:
    while game.current_speaker:
        game.record_clue(game.current_speaker, "a clue")


def at_decision(names=NAMES, seed=1) -> Game:
    game = at_clues(names, seed)
    play_round(game)
    game.end_interrogation()
    return game


def at_voting(names=NAMES, seed=1) -> Game:
    game = at_decision(names, seed)
    for name in names:
        game.record_decision(name, Choice.VOTE)
    game.end_discussion()
    return game


def crew(game: Game) -> list[str]:
    return [p for p in game.players if p != game.impostor]


def vote_all_for(game: Game, target: str, fallback: str) -> None:
    for player in list(game.players):
        game.record_vote(player, target if player != target else fallback)


# ---- lobby ----------------------------------------------------------------


def test_new_game_starts_in_lobby():
    assert Game().phase is Phase.LOBBY


def test_add_player_trims_and_rejects_blank_and_duplicate_names():
    game = Game()
    assert game.add_player("  Ana ") == "Ana"
    with pytest.raises(GameError):
        game.add_player("   ")
    with pytest.raises(GameError):
        game.add_player("ana")
    assert game.players == ["Ana"]


def test_add_player_rejects_more_than_the_maximum():
    game = lobby([f"P{i}" for i in range(MAX_PLAYERS)])
    with pytest.raises(GameError):
        game.add_player("Extra")


def test_remove_player_in_lobby():
    game = lobby()
    game.remove_player("ben")
    assert game.players == ["Ana", "Cy", "Di"]
    assert game.phase is Phase.LOBBY


def test_remove_unknown_player_is_an_error():
    with pytest.raises(GameError):
        lobby().remove_player("Zed")


def test_start_needs_minimum_players_and_two_different_words():
    game = lobby(["Ana", "Ben"])
    with pytest.raises(GameError):
        game.start_game(PAIR)
    game.add_player("Cy")
    with pytest.raises(GameError):
        game.start_game(WordPair("Candy", "Mars", " mars "))
    assert game.phase is Phase.LOBBY
    game.start_game(PAIR)
    assert game.phase is Phase.WORDS


# ---- words ----------------------------------------------------------------


def test_exactly_one_player_gets_the_odd_word():
    game = lobby()
    game.start_game(PAIR)
    words = [game.word_for(name) for name in NAMES]
    assert words.count(PAIR.odd) == 1
    assert words.count(PAIR.common) == len(NAMES) - 1
    assert game.word_for(game.impostor) == PAIR.odd


def test_same_seed_gives_the_same_impostor_and_order():
    first, second = at_clues(seed=7), at_clues(seed=7)
    assert first.impostor == second.impostor
    assert first.order == second.order


def test_word_for_needs_a_running_game_and_a_known_player():
    game = lobby()
    with pytest.raises(GameError):
        game.word_for("Ana")
    game.start_game(PAIR)
    with pytest.raises(GameError):
        game.word_for("Zed")


def test_clues_start_when_everyone_confirms():
    game = lobby()
    game.start_game(PAIR)
    for name in NAMES[:-1]:
        game.confirm_word(name)
    assert game.phase is Phase.WORDS
    game.confirm_word(NAMES[-1])
    assert game.phase is Phase.CLUES
    assert game.round == 1
    assert sorted(game.order) == sorted(NAMES)


def test_close_confirmations_starts_clues_without_everyone():
    game = lobby()
    game.start_game(PAIR)
    game.confirm_word("Ana")
    game.close_confirmations()
    assert game.phase is Phase.CLUES


def test_names_match_ignoring_case_and_spaces():
    game = lobby()
    game.start_game(PAIR)
    game.confirm_word("  ANA ")
    assert game.confirmed == {"Ana"}


# ---- clues ----------------------------------------------------------------


def test_clues_go_in_speaking_order_then_interrogation():
    game = at_clues()
    order = list(game.order)
    for speaker in order:
        assert game.current_speaker == speaker
        game.record_clue(speaker, f"{speaker}'s clue")
    assert game.phase is Phase.INTERROGATION
    assert game.current_speaker is None
    assert [c["player"] for c in game.clues] == order
    assert all(c["round"] == 1 and c["source"] == "voice" for c in game.clues)


def test_clue_out_of_turn_or_empty_is_rejected():
    game = at_clues()
    with pytest.raises(GameError):
        game.record_clue(game.order[1], "too early")
    with pytest.raises(GameError):
        game.record_clue(game.order[0], "   ")
    assert game.clues == []
    assert game.turn == 0


def test_text_fallback_clue_records_its_source():
    game = at_clues()
    game.record_clue(game.current_speaker, "typed", source="text")
    assert game.clues[0]["source"] == "text"


def test_skip_clue_moves_to_the_next_speaker():
    game = at_clues()
    first, second = game.order[0], game.order[1]
    game.skip_clue(first)
    assert game.clues[0] == {"round": 1, "player": first, "text": None, "source": "skipped"}
    assert game.current_speaker == second


def test_clue_is_rejected_outside_the_clue_phase():
    game = at_decision()
    with pytest.raises(GameError):
        game.record_clue("Ana", "late")


# ---- interrogation --------------------------------------------------------


def test_interrogation_is_recorded_then_moves_to_decision():
    game = at_clues()
    play_round(game)
    game.record_interrogation("ana", "Why that clue?", "It felt right.")
    assert game.interrogations == [
        {"round": 1, "player": "Ana", "question": "Why that clue?", "answer": "It felt right."}
    ]
    game.end_interrogation()
    assert game.phase is Phase.DECISION


def test_interrogation_methods_need_the_interrogation_phase():
    game = at_clues()
    with pytest.raises(GameError):
        game.record_interrogation("Ana", "q", "a")
    with pytest.raises(GameError):
        game.end_interrogation()


# ---- decision -------------------------------------------------------------


def test_majority_for_another_round_rotates_the_speaking_order():
    game = at_decision()
    first_order = list(game.order)
    for name in NAMES[:3]:
        game.record_decision(name, Choice.CONTINUE)
    assert game.phase is Phase.DECISION
    game.record_decision(NAMES[3], Choice.VOTE)
    assert game.phase is Phase.CLUES
    assert game.round == 2
    assert game.order == first_order[1:] + first_order[:1]
    assert game.current_speaker == first_order[1]


def test_majority_for_vote_moves_to_discussion():
    game = at_decision()
    for name in NAMES:
        game.record_decision(name, "vote")
    assert game.phase is Phase.DISCUSSION


def test_decision_tie_means_another_round():
    """CHE-49: a split group plays on; the round cap ends it."""
    game = at_decision()
    game.record_decision("Ana", Choice.CONTINUE)
    game.record_decision("Ben", Choice.CONTINUE)
    game.record_decision("Cy", Choice.VOTE)
    game.record_decision("Di", Choice.VOTE)
    assert game.phase is Phase.CLUES and game.round == 2


def test_close_decision_uses_the_answers_so_far():
    game = at_decision()
    game.record_decision("Ana", Choice.VOTE)
    game.close_decision()
    assert game.phase is Phase.DISCUSSION

    silent = at_decision()
    silent.close_decision()
    assert silent.phase is Phase.CLUES  # nothing said: another round


# ---- "round or vote?" said out loud (CHE-49) -------------------------------------


def test_what_was_said_counts_with_the_texts():
    game = at_decision()
    game.record_decision("Ana", Choice.CONTINUE)
    game.hear_decision(Choice.VOTE, 2)
    game.close_decision()
    assert game.phase is Phase.DISCUSSION  # 2 votes heard beat 1 texted round


def test_a_spoken_tie_means_another_round():
    game = at_decision()
    game.hear_decision(Choice.VOTE)
    game.hear_decision(Choice.CONTINUE)
    game.close_decision()
    assert game.phase is Phase.CLUES


def test_voices_never_settle_it_early():
    """Nobody knows who spoke, so only the host's window closes it."""
    game = at_decision()
    game.hear_decision(Choice.VOTE, 10)
    assert game.phase is Phase.DECISION


def test_hearing_zero_times_or_after_the_question_changes_nothing():
    game = at_decision()
    game.hear_decision(Choice.VOTE, 0)
    assert game.heard == []
    game.close_decision()
    with pytest.raises(GameError):
        game.hear_decision(Choice.VOTE)


def test_what_was_heard_is_forgotten_next_round_and_survives_a_restart():
    game = at_decision()
    game.hear_decision(Choice.CONTINUE, 2)
    restored = Game.from_dict(json.loads(json.dumps(game.to_dict())))
    assert restored.heard == [Choice.CONTINUE, Choice.CONTINUE]
    game.close_decision()
    play_round(game)
    game.end_interrogation()
    assert game.heard == []


def test_a_save_from_before_voices_counted_restores():
    data = at_decision().to_dict()
    del data["heard"]
    assert Game.from_dict(data).heard == []


def test_a_player_can_change_their_decision_and_bad_choices_are_rejected():
    game = at_decision()
    game.record_decision("Ana", Choice.CONTINUE)
    game.record_decision("Ana", Choice.VOTE)
    assert game.decisions == {"Ana": Choice.VOTE}
    with pytest.raises(ValueError):
        game.record_decision("Ben", "maybe")


def test_decisions_are_cleared_for_each_round():
    game = at_decision()
    for name in NAMES:
        game.record_decision(name, Choice.CONTINUE)
    play_round(game)
    game.end_interrogation()
    assert game.decisions == {}
    assert [c["round"] for c in game.clues] == [1] * 4 + [2] * 4


# ---- discussion and voting ------------------------------------------------


def test_discussion_ends_into_voting():
    game = at_decision()
    game.hear_decision(Choice.VOTE)  # guess: a tie or silence means another round
    game.close_decision()
    with pytest.raises(GameError):
        game.record_vote("Ana", "Ben")
    game.end_discussion()
    assert game.phase is Phase.VOTING
    assert game.pending_voters == game.order


def test_crew_wins_when_the_impostor_alone_has_the_most_votes():
    game = at_voting()
    impostor = game.impostor
    vote_all_for(game, impostor, crew(game)[0])
    assert game.phase is Phase.REVEAL
    result = game.result
    assert result.outcome is Outcome.CREW_WINS
    assert result.accused == [impostor]
    assert result.impostor == impostor
    assert (result.category, result.common_word, result.odd_word) == ("Candy", "Sour Patch Kids", "Swedish Fish")
    assert result.rounds == 1
    assert len(result.clues) == 4
    assert result.scores == {p: (0 if p == impostor else 1) for p in NAMES}


def test_impostor_wins_when_someone_else_has_the_most_votes():
    game = at_voting()
    scapegoat = crew(game)[0]
    vote_all_for(game, scapegoat, game.impostor)
    assert game.result.outcome is Outcome.IMPOSTOR_WINS
    assert game.result.accused == [scapegoat]
    assert game.scores[game.impostor] == 1
    assert all(game.scores[p] == 0 for p in crew(game))


def test_an_unbroken_tie_for_the_most_votes_lets_the_impostor_win():
    game = at_voting()
    impostor = game.impostor
    a, b, c = crew(game)
    game.record_vote(a, impostor)
    game.record_vote(b, impostor)
    game.record_vote(c, a)
    game.record_vote(impostor, a)
    assert game.phase is Phase.TIEBREAK
    game.close_tiebreak()  # nobody broke it (CHE-40)
    assert game.result.outcome is Outcome.IMPOSTOR_WINS
    assert sorted(game.result.accused) == sorted([impostor, a])


def test_results_stay_hidden_until_the_last_vote_and_votes_can_change():
    game = at_voting()
    impostor = game.impostor
    a, b, c = crew(game)
    game.record_vote(a, b)
    game.record_vote(a, impostor)
    game.record_vote(b, impostor)
    game.record_vote(c, impostor)
    assert game.phase is Phase.VOTING
    assert game.result is None
    assert game.pending_voters == [impostor]
    game.record_vote(impostor, a)
    assert game.result.votes[a] == impostor
    assert game.result.outcome is Outcome.CREW_WINS


def test_self_votes_and_unknown_targets_are_rejected():
    game = at_voting()
    with pytest.raises(GameError):
        game.record_vote("Ana", "Ana")
    with pytest.raises(GameError):
        game.record_vote("Ana", "Zed")
    assert game.votes == {}


def test_close_voting_counts_missing_votes_as_abstentions():
    game = at_voting()
    game.record_vote(crew(game)[0], game.impostor)
    game.close_voting()
    assert game.result.outcome is Outcome.CREW_WINS
    assert len(game.result.votes) == 1


def test_close_voting_with_no_votes_lets_the_impostor_win():
    game = at_voting()
    game.close_voting()
    assert game.result.outcome is Outcome.IMPOSTOR_WINS
    assert game.result.accused == []


# ---- players dropping mid-game --------------------------------------------


def test_impostor_leaving_ends_the_game_with_no_points():
    game = at_clues()
    impostor = game.impostor
    game.remove_player(impostor)
    assert game.phase is Phase.REVEAL
    assert game.result.outcome is Outcome.IMPOSTOR_LEFT
    assert game.result.impostor == impostor
    assert set(game.scores.values()) == {0}


def test_dropping_below_the_minimum_ends_the_game():
    game = at_clues(["Ana", "Ben", "Cy"])
    game.remove_player(crew(game)[0])
    assert game.result.outcome is Outcome.NOT_ENOUGH_PLAYERS
    assert set(game.scores.values()) == {0}


def test_drop_during_words_can_complete_the_confirmations():
    game = lobby(["Ana", "Ben", "Cy", "Di", "Eve"])
    game.start_game(PAIR)
    straggler = crew(game)[0]
    for name in game.players:
        if name != straggler:
            game.confirm_word(name)
    game.remove_player(straggler)
    assert game.phase is Phase.CLUES
    assert straggler not in game.order


FIVE = ["Ana", "Ben", "Cy", "Di", "Eve"]


def five_at_clues(impostor_position: int) -> Game:
    """A 5-player game at the first clue, with the Impostor at a known place in the order."""
    for seed in range(200):
        game = at_clues(FIVE, seed)
        if game.order.index(game.impostor) == impostor_position:
            return game
    raise AssertionError("no seed found")


def test_current_speaker_dropping_passes_the_turn():
    game = five_at_clues(impostor_position=4)
    first, second, third = game.order[:3]
    game.record_clue(first, "clue")
    game.remove_player(second)
    assert game.phase is Phase.CLUES
    assert game.current_speaker == third
    assert second not in game.order


def test_earlier_speaker_dropping_keeps_the_turn_on_the_same_player():
    game = five_at_clues(impostor_position=4)
    first, second = game.order[:2]
    game.record_clue(first, "clue")
    game.remove_player(first)
    assert game.current_speaker == second


def test_last_speaker_dropping_finishes_the_round():
    game = five_at_clues(impostor_position=0)
    last = game.order[-1]
    while game.current_speaker != last:
        game.record_clue(game.current_speaker, "clue")
    game.remove_player(last)
    assert game.phase is Phase.INTERROGATION
    assert len(game.clues) == 4


def test_drop_during_decision_can_settle_it():
    game = at_decision(["Ana", "Ben", "Cy", "Di", "Eve"])
    holdout = crew(game)[0]
    for name in game.players:
        if name != holdout:
            game.record_decision(name, Choice.CONTINUE)
    game.remove_player(holdout)
    assert game.phase is Phase.CLUES
    assert game.round == 2


def test_drop_during_voting_removes_their_vote_and_votes_for_them():
    game = at_voting(["Ana", "Ben", "Cy", "Di", "Eve"])
    impostor = game.impostor
    a, b, c, d = crew(game)
    game.record_vote(a, d)
    game.record_vote(d, impostor)
    game.record_vote(b, impostor)
    game.remove_player(d)
    assert game.votes == {b: impostor}
    assert a in game.pending_voters
    game.record_vote(a, impostor)
    game.record_vote(c, impostor)
    game.record_vote(impostor, a)
    assert game.result.outcome is Outcome.CREW_WINS
    assert d not in game.result.votes


# ---- late joins and play again --------------------------------------------


def test_late_joiner_waits_then_plays_the_next_game():
    game = at_clues()
    game.add_player("Eve")
    assert game.waiting == ["Eve"]
    assert "Eve" not in game.order
    with pytest.raises(GameError):
        game.word_for("Eve")
    with pytest.raises(GameError):
        game.add_player("eve")
    game.remove_player(game.impostor)
    game.start_game(PAIR)
    assert "Eve" in game.players
    assert game.waiting == []
    assert game.scores["Eve"] == 0


def test_waiting_player_can_leave_without_affecting_the_game():
    game = at_clues()
    game.add_player("Eve")
    game.remove_player("Eve")
    assert game.waiting == []
    assert game.phase is Phase.CLUES


def test_play_again_keeps_scores_and_resets_the_round():
    game = at_voting()
    first_impostor = game.impostor
    vote_all_for(game, first_impostor, crew(game)[0])
    game.start_game(WordPair("Fruit", "Lemon", "Lime"))
    assert game.phase is Phase.WORDS
    assert game.game_number == 2
    assert (game.round, game.clues, game.votes, game.decisions, game.result) == (0, [], {}, {}, None)
    assert sum(game.scores.values()) == 3
    for name in NAMES:
        game.confirm_word(name)
    play_round(game)
    game.end_interrogation()
    game.hear_decision(Choice.VOTE)  # guess: a tie or silence means another round
    game.close_decision()
    game.end_discussion()
    game.close_voting()
    assert game.result.game_number == 2
    assert sum(game.result.scores.values()) == 4


def test_play_again_needs_enough_players_left():
    game = at_clues(["Ana", "Ben", "Cy"])
    game.remove_player(crew(game)[0])
    with pytest.raises(GameError):
        game.start_game(PAIR)
    assert game.phase is Phase.REVEAL


def test_start_game_is_rejected_mid_game():
    game = at_clues()
    with pytest.raises(GameError):
        game.start_game(PAIR)
    assert game.phase is Phase.CLUES


def test_end_session_stops_everything():
    game = at_clues()
    game.end_session()
    assert game.phase is Phase.ENDED
    with pytest.raises(GameError):
        game.add_player("Eve")
    with pytest.raises(GameError):
        game.start_game(PAIR)
    with pytest.raises(GameError):
        game.record_clue("Ana", "clue")


# ---- save and restore -----------------------------------------------------


@pytest.mark.parametrize("build", [lobby, at_clues, at_decision, at_voting])
def test_snapshot_survives_json_and_restores_the_same_state(build):
    game = build()
    if game.phase is Phase.VOTING:
        game.record_vote(crew(game)[0], game.impostor)
    snapshot = json.loads(json.dumps(game.to_dict()))
    restored = Game.from_dict(snapshot)
    assert restored.to_dict() == game.to_dict()
    assert restored.phase is game.phase


def test_restored_game_plays_on_to_the_same_result():
    game = at_clues()
    game.record_clue(game.current_speaker, "before the crash")
    restored = Game.from_dict(json.loads(json.dumps(game.to_dict())))
    for g in (game, restored):
        play_round(g)
        g.end_interrogation()
        g.hear_decision(Choice.VOTE)  # guess: a tie or silence means another round
        g.close_decision()
        g.end_discussion()
        vote_all_for(g, g.impostor, crew(g)[0])
    assert restored.result == game.result
    assert Game.from_dict(restored.to_dict()).result == game.result


# ---- repeating an unfinished reveal (CHE-45) ------------------------------


def counted() -> Game:
    game = at_voting()
    vote_all_for(game, game.impostor, crew(game)[0])
    assert game.phase is Phase.REVEAL
    return game


def test_counting_the_votes_leaves_the_reveal_pending_until_the_host_finishes_it():
    game = counted()
    assert not game.revealed and game.reveal_pending
    scores = dict(game.scores)
    game.mark_revealed()
    assert game.revealed and not game.reveal_pending
    assert game.scores == scores  # marking it never scores again


def test_a_pending_reveal_is_saved_and_restored_with_its_votes():
    game = counted()
    restored = Game.from_dict(json.loads(json.dumps(game.to_dict())))
    assert restored.reveal_pending
    assert restored.result == game.result and restored.result.votes == game.votes


def test_a_save_from_before_this_change_is_never_replayed():
    data = counted().to_dict()
    del data["revealed"]
    assert not Game.from_dict(data).reveal_pending


def test_a_game_that_ended_before_any_clue_has_no_reveal_to_repeat():
    game = Game(random.Random(1))
    for name in NAMES[:3]:
        game.add_player(name)
    game.start_game(PAIR)
    game.remove_player(game.impostor)  # their word text failed
    assert game.phase is Phase.REVEAL and not game.revealed
    assert not game.reveal_pending


def test_only_a_reveal_can_be_marked_revealed():
    with pytest.raises(GameError):
        at_voting().mark_revealed()


def test_the_next_game_starts_after_a_finished_reveal():
    game = counted()
    game.mark_revealed()
    game.start_game(WordPair("Tea", "Coffee", "Drinks"))
    assert game.phase is Phase.WORDS and not game.reveal_pending


# ---- review fixes (Aditri) -------------------------------------------------


def test_failed_start_game_leaves_waiting_players_waiting():
    game = at_voting()
    game.add_player("Eve")
    vote_all_for(game, crew(game)[0], crew(game)[1])
    assert game.phase is Phase.REVEAL
    before = game.to_dict()
    with pytest.raises(GameError):
        game.start_game(WordPair(category="Candy", common="Twix", odd=" twix "))
    assert game.to_dict() == before
    assert game.waiting == ["Eve"]


def test_failed_start_game_for_too_few_players_changes_nothing():
    game = lobby(["Ana", "Ben"])
    before = game.to_dict()
    with pytest.raises(GameError):
        game.start_game(PAIR)
    assert game.to_dict() == before


def test_waiting_players_count_toward_the_minimum():
    game = at_voting(["Ana", "Ben", "Cy"])
    game.add_player("Di")
    game.close_voting()
    game.remove_player(next(p for p in game.players if p != game.impostor))
    game.remove_player(next(p for p in game.players if p != game.impostor))
    assert len(game.players) == 1 and game.waiting == ["Di"]
    survivor = game.players[0]
    with pytest.raises(GameError):
        game.start_game(PAIR)
    game.add_player("Eve")  # joins during the reveal, so straight into the roster
    game.start_game(PAIR)
    assert game.players == [survivor, "Eve", "Di"] and game.waiting == []


def test_names_match_ignoring_inner_whitespace():
    game = lobby(["Mary Jane", "Ben", "Cy"])
    game.start_game(PAIR)
    game.confirm_word("maryjane")
    game.confirm_word("MARY   JANE")
    assert game.confirmed == {"Mary Jane"}
    with pytest.raises(GameError):
        game.add_player("MaryJane")


# ---- round cap -------------------------------------------------------------


def everyone_picks_another_round(game: Game) -> None:
    for name in list(game.players):
        game.record_decision(name, Choice.CONTINUE)


def test_before_the_last_round_the_group_is_still_asked():
    game = at_clues()
    for _ in range(MAX_ROUNDS - 1):
        play_round(game)
        game.end_interrogation()
        assert game.phase is Phase.DECISION
        everyone_picks_another_round(game)

    assert (game.phase, game.round) == (Phase.CLUES, MAX_ROUNDS)


def test_after_the_last_round_the_game_goes_straight_to_discussion():
    game = at_clues()
    for _ in range(MAX_ROUNDS - 1):
        play_round(game)
        game.end_interrogation()
        everyone_picks_another_round(game)
    play_round(game)

    game.end_interrogation()

    assert game.phase is Phase.DISCUSSION
    assert game.round == MAX_ROUNDS
    with pytest.raises(GameError):
        game.record_decision("Ana", Choice.CONTINUE)


def test_the_round_cap_resets_for_the_next_game():
    game = at_clues()
    for _ in range(MAX_ROUNDS - 1):
        play_round(game)
        game.end_interrogation()
        everyone_picks_another_round(game)
    play_round(game)
    game.end_interrogation()
    game.end_discussion()
    game.close_voting()

    game.start_game(PAIR)
    game.close_confirmations()
    play_round(game)
    game.end_interrogation()

    assert (game.phase, game.round) == (Phase.DECISION, 1)


def test_a_game_that_ended_during_the_deal_keeps_its_number_when_dealt_again():
    game = lobby()
    game.start_game(PAIR)
    gone = game.impostor
    game.remove_player(gone)  # their word text failed: they sit out
    game.add_player(gone)
    assert game.phase is Phase.REVEAL and game.result.outcome is Outcome.IMPOSTOR_LEFT

    game.start_game(PAIR)

    assert game.game_number == 1
    assert all(score == 0 for score in game.scores.values())


def test_a_game_that_ended_during_clues_counts():
    game = at_clues()
    game.remove_player(game.impostor)  # left after the clues started

    game.start_game(PAIR)

    assert game.game_number == 2


def test_the_kept_number_survives_save_and_restore():
    game = lobby()
    game.start_game(PAIR)
    game.remove_player(game.impostor)
    restored = Game.from_dict(json.loads(json.dumps(game.to_dict())))

    restored.start_game(PAIR)

    assert restored.game_number == 1


# ---- quick game (fits Chert's 5-minute call) ----------------------------------


def quick_at_clues(names=NAMES, seed=1) -> Game:
    game = Game(random.Random(seed), QUICK)
    for name in names:
        game.add_player(name)
    game.start_game(PAIR)
    game.close_confirmations()
    return game


def test_a_new_game_is_the_full_game_by_default():
    assert Game().format == FULL
    game = at_decision()
    assert game.phase is Phase.DECISION


def test_a_quick_game_goes_from_its_one_round_straight_to_discussion():
    game = quick_at_clues()
    play_round(game)

    game.end_interrogation()

    assert game.phase is Phase.DISCUSSION and game.round == 1
    with pytest.raises(GameError):
        game.record_decision("Ana", Choice.CONTINUE)


def test_a_quick_game_plays_through_to_a_result_that_names_its_format():
    game = quick_at_clues()
    play_round(game)
    game.end_interrogation()
    game.end_discussion()
    vote_all_for(game, game.impostor, crew(game)[0])

    assert game.phase is Phase.REVEAL
    assert game.result.outcome is Outcome.CREW_WINS
    assert game.result.format == "quick" and game.result.rounds == 1


def test_play_again_keeps_the_quick_format():
    game = quick_at_clues()
    play_round(game)
    game.end_interrogation()
    game.end_discussion()
    game.close_voting()

    game.start_game(PAIR)
    game.close_confirmations()
    play_round(game)
    game.end_interrogation()

    assert game.phase is Phase.DISCUSSION and game.game_number == 2


def test_the_format_survives_save_and_restore():
    game = quick_at_clues()
    play_round(game)
    restored = Game.from_dict(json.loads(json.dumps(game.to_dict())))

    restored.end_interrogation()

    assert restored.format == QUICK and restored.phase is Phase.DISCUSSION


def test_a_save_from_before_formats_restores_as_the_full_game():
    game = at_voting()
    vote_all_for(game, game.impostor, crew(game)[0])
    data = json.loads(json.dumps(game.to_dict()))
    del data["format"]
    del data["result"]["format"]

    restored = Game.from_dict(data)

    assert restored.format == FULL and restored.result.format == "full"


def test_only_the_full_game_offers_play_again_in_the_same_call():
    assert FULL.play_again and not QUICK.play_again


# ---- how long another game could take (CHE-32) -------------------------------


def test_another_full_game_takes_longer_with_more_players():
    assert FULL.worst_case_seconds(3) == 491  # 8:11, from the time model
    assert FULL.worst_case_seconds(8) == 611  # 10:11
    assert QUICK.worst_case_seconds(5) < FULL.worst_case_seconds(3)


def test_one_full_game_always_fits_in_a_15_minute_call():
    """The worst first game (8 players, slow check-in, 3 rounds, a tie) is about 11:40 in
    the time model; another game's worst case plus a first game's setup stays under 15:00."""
    setup = 2 * 60  # check-in, rules and the word texts, worst case
    assert FULL.worst_case_seconds(MAX_PLAYERS) + setup < 15 * 60
