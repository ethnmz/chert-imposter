"""Kiss, Marry, Kill: every state transition, the answers it can read, packs and script."""
import json
import random

import pytest

from game import GameError
from game.kmk import ACTIONS, MAX_PLAYERS, ROUNDS, KissMarryKill, Phase, Trio, packs, script
from game.kmk.machine import same_picks
from game.kmk.picks import read_picks
from game.script import _Questions
from tests.fake_claude import FakeClaude, api_down

ONE = Trio("Wildcard", ("Shrek", "Batman", "Dracula"))
TWO = Trio("Celebrities", ("Taylor Swift", "Harry Styles", "Bad Bunny"))
THREE = Trio("Wildcard", ("Pizza", "Tacos", "Sushi"))


def picks(trio, order="123"):
    return {action: trio.options[int(n) - 1] for action, n in zip(ACTIONS, order)}


def table(*names, deck=(ONE, TWO, THREE)):
    game = KissMarryKill()
    for name in names or ("Ana", "Ben", "Cy"):
        game.add_player(name)
    game.start_game(deck)
    return game


def play_round(game, *orders):
    for name, order in zip(list(game.players), orders):
        game.record_picks(name, picks(game.trio, order))


# ---- players ------------------------------------------------------------------


def test_two_to_four_players():
    game = KissMarryKill()
    game.add_player("Ana")
    with pytest.raises(GameError, match="at least 2"):
        game.start_game([ONE])
    assert game.phase is Phase.LOBBY and game.game_number == 0
    for name in ("Ben", "Cy", "Dee"):
        game.add_player(name)
    with pytest.raises(GameError, match="full"):
        game.add_player("Eve")
    assert len(game.players) == MAX_PLAYERS


@pytest.mark.parametrize("name", ["", "  ", "ana", " A na"])
def test_a_name_has_to_be_new(name):
    game = KissMarryKill()
    game.add_player("Ana")
    with pytest.raises(GameError):
        game.add_player(name)


def test_someone_who_joins_mid_game_plays_the_next_one():
    game = table("Ana", "Ben", deck=[ONE])
    game.add_player("Cy")
    assert game.players == ["Ana", "Ben"] and game.pending == ["Ana", "Ben"]
    play_round(game, "123", "123")
    game.end_roasts()
    game.start_game([TWO])
    assert game.players == ["Ana", "Ben", "Cy"] and game.waiting == []


def test_someone_waiting_can_leave_again():
    game = table("Ana", "Ben")
    game.add_player("Cy")
    game.remove_player("cy")
    assert game.waiting == [] and game.phase is Phase.PICKS


# ---- a game -----------------------------------------------------------------------


def test_a_whole_game():
    game = table("Ana", "Ben", "Cy")
    for number in (1, 2, 3):
        assert game.phase is Phase.PICKS and game.round == number and not game.picks
        play_round(game, "123", "123", "213")
        assert game.phase is Phase.ROASTS
        game.record_defense("Ana", "Why?", "Because.")
        game.end_roasts()
    assert game.phase is Phase.RESULT and game.reveal_pending
    assert game.result.best == [{"players": ["Ana", "Ben"], "matches": 9, "of": 9}]
    assert [p["matches"] for p in game.result.pairs] == [9, 3, 3]
    game.mark_revealed()
    assert not game.reveal_pending
    game.start_game([ONE])
    assert game.game_number == 2 and game.history == [] and game.defenses == []
    game.end_session()
    assert game.phase is Phase.ENDED


def test_picks_can_change_until_the_last_ones_are_in():
    game = table("Ana", "Ben")
    game.record_picks("ana", picks(ONE, "123"))
    game.record_picks("Ana", picks(ONE, "321"))
    assert game.pending == ["Ben"]
    game.record_picks("Ben", picks(ONE, "123"))
    assert game.history[0]["picks"]["Ana"] == picks(ONE, "321")
    with pytest.raises(GameError):
        game.record_picks("Ana", picks(ONE, "123"))


@pytest.mark.parametrize("wrong", [
    {"kiss": "Shrek", "marry": "Batman"},
    {"kiss": "Shrek", "marry": "Shrek", "kill": "Dracula"},
    {"kiss": "Shrek", "marry": "Batman", "kill": "Pizza"},
])
def test_picks_use_each_of_the_three_once(wrong):
    game = table()
    with pytest.raises(GameError):
        game.record_picks("Ana", wrong)
    assert game.picks == {}


def test_when_time_runs_out_the_round_goes_on_with_what_it_has():
    game = table("Ana", "Ben", "Cy")
    game.record_picks("Ben", picks(ONE))
    game.close_picks()
    assert game.phase is Phase.ROASTS and list(game.history[0]["picks"]) == ["Ben"]


def test_a_player_who_leaves_while_others_wait_for_them_ends_the_wait():
    game = table("Ana", "Ben", "Cy")
    play_round(game, "123", "123")
    game.remove_player("Cy")
    assert game.phase is Phase.ROASTS


def test_too_few_players_ends_the_game_but_keeps_what_was_played():
    game = table("Ana", "Ben")
    play_round(game, "123", "123")
    game.end_roasts()
    game.record_picks("Ana", picks(TWO))
    game.remove_player("Ben")
    assert game.phase is Phase.RESULT and game.result.stopped
    assert game.result.best[0]["matches"] == 3 and len(game.result.rounds) == 1


def test_leaving_before_any_picks_leaves_nothing_to_tell():
    game = table("Ana", "Ben")
    game.remove_player("Ben")
    assert game.phase is Phase.RESULT and not game.result.pairs and not game.result.favorites


@pytest.mark.parametrize("action", [
    lambda g: g.close_picks(), lambda g: g.end_roasts(), lambda g: g.mark_revealed(),
    lambda g: g.record_defense("Ana", "?", "!"), lambda g: g.record_picks("Ana", picks(ONE))])
def test_nothing_happens_in_the_wrong_phase(action):
    game = KissMarryKill()
    game.add_player("Ana")
    before = game.to_dict()
    with pytest.raises(GameError):
        action(game)
    assert game.to_dict() == before


def test_a_deck_has_to_be_playable():
    game = KissMarryKill()
    game.add_player("Ana"), game.add_player("Ben")
    for deck in ([], [Trio("X", ("Shrek", "shrek", "Batman"))]):
        with pytest.raises(GameError):
            game.start_game(deck)
    assert game.phase is Phase.LOBBY


def test_a_save_restores_every_phase():
    game = KissMarryKill()
    seen = []

    def check():
        copy = KissMarryKill.from_dict(json.loads(json.dumps(game.to_dict())))
        assert copy.to_dict() == game.to_dict() and copy.result == game.result
        seen.append(game.phase)
    check()
    game.add_player("Ana"), game.add_player("Ben")
    game.start_game([ONE])
    game.record_picks("Ana", picks(ONE))
    check()
    game.record_picks("Ben", picks(ONE, "132"))
    game.record_defense("Ana", "Why?", "Because.")
    check()
    game.end_roasts()
    check()
    game.end_session()
    check()
    assert seen == list(Phase)


def test_players_are_compared_only_over_rounds_they_both_played():
    game = table("Ana", "Ben", "Cy", deck=[ONE, TWO])
    play_round(game, "123", "123", "321")
    game.end_roasts()
    play_round(game, "123", "132")
    game.close_picks()
    game.end_roasts()
    assert {tuple(p["players"]): (p["matches"], p["of"]) for p in game.result.pairs} == {
        ("Ana", "Ben"): (4, 6), ("Ana", "Cy"): (1, 3), ("Ben", "Cy"): (1, 3)}


def test_a_favorite_needs_more_than_one_vote():
    game = table("Ana", "Ben", deck=[ONE])
    play_round(game, "123", "213")
    game.end_roasts()
    assert game.result.favorites == {"kill": "Dracula"}


# ---- reading picks ------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "2 1 3", "213", "2,1,3", "2-1-3", "2. 1. 3.", "#2 #1 #3", "two one three",
    "Batman Shrek Dracula", "batman, shrek, dracula!", "Batmn, shrek, dracla",
    "kiss 2 marry 1 kill 3", "Kill 3, marry 1, kiss 2", "kiss: batman\nmarry: shrek\nkill: dracula",
    "I'd kill Dracula and marry Shrek", "Batman kiss, Shrek marry, Dracula kill",
    "um, I would kiss Batman, I'd marry Shrek because he has a house, and kill Dracula",
    "Marry Shrek. Kiss Batman.", "Mary Shrek, kiss Batman, kill Dracula",
])
def test_ways_to_answer(text):
    assert read_picks(text, ONE.options) == picks(ONE, "213")


@pytest.mark.parametrize("text", [
    "", None, "lol", "1", "1 2", "1 1 2", "1 2 3 1", "kill them all", "all of them", "4 5 6",
    "marry Shrek, no wait, marry Batman", "kiss Shrek and marry Shrek", "none",
    "one sec", "give me a second", "wait what are the options",
])
def test_unclear_answers_are_not_guessed(text):
    assert len(read_picks(text, ONE.options)) < 3


def test_the_rest_can_come_in_a_second_answer():
    first = read_picks("I'd kiss Batman", ONE.options)
    assert first == {"kiss": "Batman"}
    assert read_picks("Shrek", ONE.options, first) == picks(ONE, "213")
    assert read_picks("Batman", ONE.options, first) == first  # he's taken
    assert read_picks("marry Shrek", ONE.options, first) == picks(ONE, "213")
    assert read_picks("uh, what?", ONE.options, first) == first
    assert read_picks("kiss Shrek, marry Batman", ONE.options, first) == picks(ONE, "123")


def test_names_with_several_words_and_accents():
    assert read_picks("taylor, harry, bunny", TWO.options) == picks(TWO)
    assert read_picks("marry Harry Styles, kill Bad Bunny", TWO.options) == picks(TWO)
    assert read_picks("kiss number two, marry one, kill three", TWO.options) == picks(TWO, "213")
    options = ("Beyoncé", "Rihanna", "Bruno Mars")
    assert read_picks("beyonce rihanna bruno", options)["kiss"] == "Beyoncé"
    assert read_picks("Beyoncé’s first, Rihanna, Bruno", options)["marry"] == "Rihanna"


# ---- the packs --------------------------------------------------------------------------


EVERY = [(pack.name, trio) for pack in packs.PACKS for trio in pack.trios]


def test_the_four_packs_hold_enough_for_many_games():
    assert [p.name for p in packs.PACKS] == ["Celebrities", "Campus", "Anime and games", "Wildcard"]
    assert all(len(pack.trios) >= 10 for pack in packs.PACKS)
    names = [option for _, trio in EVERY for option in trio]
    assert len(set(names)) == len(names)


@pytest.mark.parametrize("trio", [t for _, t in EVERY], ids=lambda t: t[0])
def test_every_prompt_fits_and_can_be_answered_in_every_way(trio):
    assert all(len(option) <= packs.MAX_OPTION for option in trio)
    whole = Trio("", trio)
    for order in ("123", "312", "231"):
        wanted = picks(whole, order)
        assert read_picks(order, trio) == wanted
        assert read_picks(", ".join(wanted.values()), trio) == wanted
        assert read_picks(" ".join(f"{a} {o}" for a, o in reversed(wanted.items())), trio) == wanted
        assert read_picks(script.read_out(["Ana"], wanted), trio) == wanted


def test_a_game_mixes_packs_and_later_games_bring_new_prompts(tmp_path):
    path = tmp_path / "prompts.json"
    seen = []
    for call in range(10):  # a new worker each call
        deck = packs.Deck(random.Random(call), path).deal()
        assert len(deck) == ROUNDS and len({trio.pack for trio in deck}) == ROUNDS
        seen += [trio.options for trio in deck]
    assert len(set(seen)) == len(seen) == packs.HISTORY_SIZE


def test_one_pack_can_be_asked_for_and_never_runs_dry():
    pack = packs.find_pack("anime")
    deck = packs.Deck(random.Random(1), pack=pack)
    for _ in range(8):  # twice as many as it holds
        dealt = deck.deal()
        assert {trio.pack for trio in dealt} == {"Anime and games"}
        assert len({trio.options for trio in dealt}) == ROUNDS
    assert packs.find_pack("politics") is None and packs.find_pack("") is None


@pytest.mark.parametrize("content", ["not json", "{}", "[1]", "null"])
def test_a_broken_prompt_history_is_ignored(tmp_path, content):
    path = tmp_path / "prompts.json"
    path.write_text(content)
    assert len(packs.Deck(random.Random(1), path).deal()) == ROUNDS


def test_a_history_that_cannot_be_saved_does_not_stop_the_game(tmp_path):
    assert packs.Deck(random.Random(1), tmp_path / "gone" / "prompts.json").deal()


# ---- what the host says --------------------------------------------------------------------


def test_the_rules_are_short():
    assert len(script.RULES.split()) <= 25


def test_players_with_the_same_picks_are_read_out_together():
    same, other = picks(ONE, "213"), picks(ONE, "123")
    grouped = script.groups({"Ana": same, "Ben": other, "Cy": dict(same)})
    assert [names for names, _ in grouped] == [["Ana", "Cy"], ["Ben"]]
    assert script.read_out(*grouped[0]) == (
        "Ana and Cy would kiss Batman, marry Shrek and kill Dracula.")


def test_names_read_well_inside_a_sentence():
    assert script.in_line("The gym bro") == "the gym bro"
    assert script.in_line("The Rock") == "The Rock" and script.in_line("Theo") == "Theo"


@pytest.mark.parametrize("orders, says", [
    (["123", "213"], "You both killed Dracula"), (["123", "213", "213"], "All of you killed Dracula"),
    (["123", "321"], "You both want to marry Batman"), (["123", "132"], "You both would kiss Shrek"),
    (["123", "231"], "Not one match"), (["123", "123", "231"], None), (["123"], None)])
def test_the_verdict_is_true(orders, says):
    line = script.verdict({str(i): picks(ONE, order) for i, order in enumerate(orders)})
    assert line.startswith(says) if says else line == ""


def test_everyone_gets_to_defend_something_and_no_line_comes_twice():
    for names in (("Ana", "Ben"), ("Ana", "Ben", "Cy"), ("Ana", "Ben", "Cy", "Dee")):
        game, asked, lines = table(*names), [], []
        while game.phase is not Phase.RESULT:
            play_round(game, "123", "213", "132", "321")
            targets = script.roast_targets(game)
            assert len(targets) == 2 and len({t["action"] for t in targets}) == 2
            for target, item in zip(targets, script.roasts(game), strict=True):
                player, question = item["player"], item["question"]
                assert player in question and target["option"] in question
                assert question.endswith("?")
                game.record_defense(player, question, "Because.")
                asked.append(player)
                lines.append(question.replace(player, "").replace(target["option"], ""))
            game.end_roasts()
        assert set(asked) == set(names)
        assert len(set(lines)) == len(lines)


def test_players_who_left_or_did_not_pick_are_not_asked():
    game = table("Ana", "Ben", "Cy", "Dee")
    play_round(game, "123", "213", "321")
    game.close_picks()
    game.remove_player("Ana")
    assert {t["player"] for t in script.roast_targets(game)} == {"Ben", "Cy"}


def test_claude_writes_the_questions_and_every_bad_one_is_replaced():
    game = table("Ana", "Ben")
    play_round(game, "123", "231")
    targets = script.roast_targets(game)
    good = [f"{t['player']}, {t['option']}? Really?" for t in targets]
    ready = [q["question"] for q in script.roasts(game)]
    ask = lambda *drafts: [q["question"] for q in script.roasts(  # noqa: E731
        game, FakeClaude(_Questions(questions=list(drafts))))]
    assert ask(*good) == good
    assert ask(good[0]) == [good[0], ready[1]]
    assert ask(f"Zed, {targets[0]['option']}? Really?", good[1]) == [ready[0], good[1]]  # wrong player
    assert ask(f"{targets[0]['player']}, really?", good[1]) == [ready[0], good[1]]  # no option
    assert ask(good[0][:-1], good[1]) == [ready[0], good[1]]  # not a question
    assert ask(good[0] + " why" * 40 + "?", good[1]) == [ready[0], good[1]]  # too long
    assert [q["question"] for q in script.roasts(game, FakeClaude(api_down()))] == ready


def finished(*rounds, names=("Ana", "Ben", "Cy")):
    game = table(*names, deck=[ONE, TWO, THREE][:len(rounds)])
    for orders in rounds:
        play_round(game, *orders)
        game.end_roasts()
    return game.result


def test_the_ending_for_a_duo_is_how_alike_they_are():
    result = finished(["123", "123"], ["123", "321"], names=("Ana", "Ben"))
    assert script.result_answer(result) == "4 out of 6!"
    assert script.caption(result) == "4 out of 6"
    assert "You agreed on" not in script.result_rest(result)


def test_the_ending_names_the_pair_who_think_alike():
    result = finished(["123", "231", "123"])
    assert script.result_answer(result) == "Ana and Cy!"
    assert "3 out of 3" in script.result_rest(result)


def test_the_ending_with_a_tie_or_no_match_at_all():
    tie = finished(["123", "213", "321"])  # Ana matches both others once
    assert script.result_answer(tie) == "It's a tie!" and script.caption(tie) == "It's a tie"
    assert "level with" in script.result_rest(tie)
    everyone = finished(["123", "123", "123"])
    assert "3 pairs" in script.result_rest(everyone)
    none = finished(["123", "231", "312"])
    assert script.result_answer(none) == "Nobody!" and not none.best
    assert "single thing" in script.result_rest(none)


def test_two_answers_match_on_nothing_one_or_all():
    orders = ["123", "132", "213", "231", "312", "321"]
    assert {same_picks(picks(ONE, a), picks(ONE, b)) for a in orders for b in orders} == {0, 1, 3}
