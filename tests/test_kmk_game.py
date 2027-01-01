"""Kiss, Marry, Kill: every state transition, the answers it can read, who is dealt, the script."""
import json
import random
from itertools import combinations

import pytest
from PIL import Image

from facetime.look import font
from game import GameError
from game.kmk import ACTIONS, MAX_PLAYERS, ROUNDS, KissMarryKill, Phase, Trio, celebs, script
from game.kmk.machine import same_picks
from game.kmk.picks import read_picks

ONE = Trio(("Shrek", "Batman", "Dracula"))
TWO = Trio(("Taylor Swift", "Harry Styles", "Bad Bunny"))
THREE = Trio(("Pizza", "Tacos", "Sushi"))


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
    game.next_round()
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
        assert game.phase is Phase.PICKED
        game.next_round()
    assert game.phase is Phase.RESULT and game.reveal_pending
    assert game.result.best == [{"players": ["Ana", "Ben"], "matches": 9, "of": 9}]
    assert [p["matches"] for p in game.result.pairs] == [9, 3, 3]
    game.mark_revealed()
    assert not game.reveal_pending
    game.start_game([ONE])
    assert game.game_number == 2 and game.history == []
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
    assert game.phase is Phase.PICKED and list(game.history[0]["picks"]) == ["Ben"]


def test_a_player_who_leaves_while_others_wait_for_them_ends_the_wait():
    game = table("Ana", "Ben", "Cy")
    play_round(game, "123", "123")
    game.remove_player("Cy")
    assert game.phase is Phase.PICKED


def test_too_few_players_ends_the_game_but_keeps_what_was_played():
    game = table("Ana", "Ben")
    play_round(game, "123", "123")
    game.next_round()
    game.record_picks("Ana", picks(TWO))
    game.remove_player("Ben")
    assert game.phase is Phase.RESULT and game.result.stopped
    assert game.result.best[0]["matches"] == 3 and len(game.result.rounds) == 1


def test_leaving_before_any_picks_leaves_nothing_to_tell():
    game = table("Ana", "Ben")
    game.remove_player("Ben")
    assert game.phase is Phase.RESULT and not game.result.pairs and not game.result.favorites


@pytest.mark.parametrize("action", [
    lambda g: g.close_picks(), lambda g: g.next_round(), lambda g: g.mark_revealed(),
    lambda g: g.record_picks("Ana", picks(ONE))])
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
    for deck in ([], [Trio(("Shrek", "shrek", "Batman"))]):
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
    check()
    game.next_round()
    check()
    game.end_session()
    check()
    assert seen == list(Phase)


def test_players_are_compared_only_over_rounds_they_both_played():
    game = table("Ana", "Ben", "Cy", deck=[ONE, TWO])
    play_round(game, "123", "123", "321")
    game.next_round()
    play_round(game, "123", "132")
    game.close_picks()
    game.next_round()
    assert {tuple(p["players"]): (p["matches"], p["of"]) for p in game.result.pairs} == {
        ("Ana", "Ben"): (4, 6), ("Ana", "Cy"): (1, 3), ("Ben", "Cy"): (1, 3)}


def test_a_favorite_needs_more_than_one_vote():
    game = table("Ana", "Ben", deck=[ONE])
    play_round(game, "123", "213")
    game.next_round()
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


# ---- the database ------------------------------------------------------------------------


EVERYONE = list(celebs.everyone().values())
LISTED = json.loads((celebs.FOLDER / "people.json").read_text(encoding="utf-8"))
FREE = ("CC0", "CC BY", "Public domain", "PD", "Attribution")


def test_there_are_enough_people_of_every_kind():
    assert len(EVERYONE) >= 150 and len({p.name for p in EVERYONE}) == len(EVERYONE)
    fields = {p.field for p in EVERYONE}
    assert len(fields) == 5
    assert all(sum(p.field == field for p in EVERYONE) >= 15 for field in fields)


@pytest.mark.parametrize("entry", LISTED, ids=lambda e: e["name"])
def test_every_entry_has_a_photo_a_free_licence_and_a_credit(entry):
    with Image.open(celebs.photo(entry["name"])) as photo:
        assert photo.size == (480, 600)
    credit = entry["credit"]
    assert credit["by"] and credit["licence"].startswith(FREE)
    assert credit["source"].startswith("https://commons.wikimedia.org/")
    assert 2026 - entry["born"] >= 18
    assert not credit["year"] or credit["year"] - entry["born"] > 18
    whole = Trio((entry["name"], "Zzyzx", "Qwop"))  # each of their names is enough to answer
    for said in (entry["name"], *entry.get("aka", ())):
        assert read_picks(f"kiss {said}, marry Zzyzx, kill Qwop", whole.options) == picks(whole), said


def test_the_typeface_has_every_letter_of_every_name():
    empty = bytes(font(40).getmask("\uffff"))  # the box it draws for a letter it lacks
    letters = {c for p in EVERYONE for c in p.name if c != " "}
    assert not [c for c in letters if bytes(font(40).getmask(c)) == empty]


def test_no_photo_is_left_without_an_entry():
    files = {path.name for path in (celebs.FOLDER / "photos").glob("*")}
    assert files == {celebs.file_name(entry["name"]) for entry in LISTED}


def test_someone_who_is_not_in_the_database_is_just_a_name():
    assert celebs.photo("Shrek") is None
    assert celebs.spoken("Shrek") == "Shrek" and celebs.nicknames("Shrek") == ()


# ---- dealing them ------------------------------------------------------------------------


def person(name, field="Actors", gender="man", *aka):
    return celebs.Celebrity(name, field, gender, name, aka)


@pytest.mark.parametrize("seed", range(20))
def test_a_game_has_nine_people_and_every_round_is_a_mix(seed):
    deck = celebs.Deck(random.Random(seed)).deal()
    known = {p.name: p for p in EVERYONE}
    assert len(deck) == ROUNDS and len({name for trio in deck for name in trio.options}) == 9
    for trio in deck:
        three = [known[name] for name in trio.options]
        assert len({p.field for p in three}) == 3 and len({p.gender for p in three}) > 1
        for a, b in combinations(three, 2):
            assert not celebs._own(a) & celebs._own(b)
        for order in ("123", "312", "231"):
            wanted = picks(trio, order)
            assert read_picks(order, trio.options) == wanted
            assert read_picks(", ".join(wanted.values()), trio.options) == wanted


def test_later_calls_bring_new_people(tmp_path):
    path, seen = tmp_path / "celebs.json", []
    for call in range(10):  # a new worker each call
        seen += [n for t in celebs.Deck(random.Random(call), path).deal() for n in t.options]
    assert len(set(seen)) == len(seen) == celebs.HISTORY_SIZE


def test_a_small_database_repeats_whoever_was_up_longest_ago():
    few = [person(f"{name} X{i}", gender=("man", "woman")[i % 2])
           for i, name in enumerate(("Ada", "Bob", "Cat", "Dan", "Eve", "Fay"))]
    for i, one in enumerate(few):
        few[i] = person(one.name.split()[0], gender=one.gender)
    deck = celebs.Deck(random.Random(1), people=few)
    first, second = deck.deal(1)[0].options, deck.deal(1)[0].options
    assert not set(first) & set(second)
    assert set(deck.deal(1)[0].options) == set(first)


def test_two_people_who_share_a_name_are_never_up_together():
    people = [person("Kevin Hart"), person("Kevin Durant", "Athletes"),
              person("Adele", "Musicians", "woman"), person("Mellow", "Streamers", "man", "kevin"),
              person("Cher", "Musicians", "woman")]
    for seed in range(20):
        options = celebs.Deck(random.Random(seed), people=people).deal(1)[0].options
        assert len({"Kevin Hart", "Kevin Durant", "Mellow"} & set(options)) == 1


def test_one_field_can_be_asked_for():
    field = celebs.find_field("athletes")
    known = {p.name: p for p in EVERYONE}
    for trio in celebs.Deck(random.Random(1), field=field).deal():
        assert {known[name].field for name in trio.options} == {"Athletes"}
        assert len({known[name].gender for name in trio.options}) > 1
    assert celebs.find_field("youtube") == "Streamers and YouTubers"
    assert celebs.find_field("politics") is None and celebs.find_field("") is None


def test_too_few_people_is_said_clearly():
    with pytest.raises(ValueError, match="Too few"):
        celebs.Deck(random.Random(1), people=[person("Cher"), person("Adele")]).deal()


@pytest.mark.parametrize("content", ["not json", "{}", "[1]", "null"])
def test_a_broken_history_is_ignored(tmp_path, content):
    path = tmp_path / "celebs.json"
    path.write_text(content)
    assert len(celebs.Deck(random.Random(1), path).deal()) == ROUNDS


def test_a_history_that_cannot_be_saved_does_not_stop_the_game(tmp_path):
    assert celebs.Deck(random.Random(1), tmp_path / "gone" / "celebs.json").deal()


# ---- what the host says --------------------------------------------------------------------


def test_the_rules_are_short():
    assert len(script.RULES.split()) <= 27


def test_the_host_says_hard_names_right():
    options = ("SZA", "KSI", "MrBeast")
    assert script.reveal(Trio(options), 0) == "Number one: Sizza."
    assert script.reveal(Trio(options), 2) == "Number three: Mister Beast."


def test_each_round_is_announced_as_what_it_is():
    assert [script.round_start(n, 3) for n in (1, 2, 3)] == [
        "Here's your first three.", "Next three.", "Last three."]
    assert script.round_start(1, 1) == "Here's your three."


def finished(*rounds, names=("Ana", "Ben", "Cy")):
    game = table(*names, deck=[ONE, TWO, THREE][:len(rounds)])
    for orders in rounds:
        play_round(game, *orders)
        game.next_round()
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


def test_the_ending_also_names_the_pair_who_agree_least():
    result = finished(["123", "123", "213"], ["123", "123", "231"])
    assert result.best[0]["players"] == ["Ana", "Ben"] and result.least is None  # a tie for last
    result = finished(["123", "123", "213"], ["123", "132", "231"])
    assert {tuple(p["players"]): p["matches"] for p in result.pairs} == {
        ("Ana", "Ben"): 4, ("Ana", "Cy"): 1, ("Ben", "Cy"): 2}
    assert result.least == {"players": ["Ana", "Cy"], "matches": 1, "of": 6}
    assert "Ana and Cy, you agreed on 1." in script.result_rest(result)
    assert script.least_alike(result) == "Least alike: Ana & Cy, 1 of 6"
    duo = finished(["123", "231"], names=("Ana", "Ben"))
    assert duo.least is None and script.least_alike(duo) == ""


def test_who_did_what_with_each_of_the_three():
    done = finished(["123", "123", "213"]).rounds[0]
    assert script.who_picked(done, "Shrek") == [("Kiss", "Ana, Ben"), ("Marry", "Cy")]
    assert script.who_picked(done, "Dracula") == [("Kill", "Ana, Ben, Cy")]
