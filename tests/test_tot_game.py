"""This or That in /game (CHE-58, CHE-62): state machine, answers, packs, host lines."""
import json
import random

import pytest

from game import GameError
from game.this_or_that import KIND, ROUNDS, Phase, Prompt, Result, ThisOrThat, script
from game.this_or_that.answers import read_choice, read_picks
from game.this_or_that.machine import alone_on, is_unanimous, lone_wolf, pairs_alike, sides
from game.this_or_that.packs import MAX_OPTION, PACKS, Deck, find_pack, is_valid, load_packs

PIZZA = Prompt("Pizza", "Tacos", "Food")
DEBATE = Prompt("Hot dog is a sandwich", "Hot dog is not", "Hot Takes")
MILK = Prompt("Cereal first", "Milk first", "Food")


def table(*names, deck=(PIZZA, DEBATE, MILK)):
    game = ThisOrThat()
    for name in names:
        game.add_player(name)
    game.start_game(list(deck))
    return game


def answer(game, *picks):
    """Each player in order picks 1 or 2 ("1", "2", or None to stay quiet), then the
    prompt closes."""
    for player, pick in zip(list(game.players), picks):
        if pick is not None:
            game.record_answer(player, game.prompt.options[int(pick) - 1])
    if game.phase is Phase.ANSWERS:
        game.close_answers()


def finished(*rounds, names=("Ana", "Ben", "Cy")):
    game = table(*names)
    for picks in rounds:
        answer(game, *picks)
        game.next_round()
    return game.result


# ---- roster and start ---------------------------------------------------------


def test_a_game_starts_with_two_to_eight_players():
    game = ThisOrThat()
    game.add_player("Ana")
    with pytest.raises(GameError):
        game.start_game([PIZZA])
    game.add_player("Ben")
    game.start_game([PIZZA])
    assert game.phase is Phase.ANSWERS and game.prompt == PIZZA and game.round == 1
    for name in ("Cy", "Di", "Eli", "Fay", "Gus", "Hal"):
        game.add_player(name)
    with pytest.raises(GameError):
        game.add_player("Ed")
    assert game.waiting == ["Cy", "Di", "Eli", "Fay", "Gus", "Hal"]  # joined mid-game: in from the next one


@pytest.mark.parametrize("bad", [[], [Prompt("Pizza", "pizza")], [Prompt("Pizza", " ")]])
def test_a_bad_deck_changes_nothing(bad):
    game = ThisOrThat()
    game.add_player("Ana")
    game.add_player("Ben")
    with pytest.raises(GameError):
        game.start_game(bad)
    assert game.phase is Phase.LOBBY and game.game_number == 0


def test_the_same_name_twice_is_refused():
    game = ThisOrThat()
    game.add_player("Ana")
    with pytest.raises(GameError):
        game.add_player(" ana ")


# ---- answering ------------------------------------------------------------------


def test_the_prompt_closes_when_the_last_answer_is_in():
    game = table("Ana", "Ben", "Cy")
    game.record_answer("Ana", "Pizza")
    game.record_answer("ben", "tacos")
    assert game.pending == ["Cy"] and game.phase is Phase.ANSWERS
    game.record_answer("Ana", "Tacos")  # changed her mind
    game.record_answer("Cy", "Tacos")
    assert game.phase is Phase.ANSWERED
    assert game.history[-1]["answers"] == {"Ana": "Tacos", "Ben": "Tacos", "Cy": "Tacos"}
    assert game.split == {"Tacos": ["Ana", "Ben", "Cy"], "Pizza": []}


def test_an_answer_that_is_neither_option_is_refused():
    game = table("Ana", "Ben")
    with pytest.raises(GameError):
        game.record_answer("Ana", "Sushi")
    with pytest.raises(GameError):
        game.record_answer("Zed", "Pizza")
    assert game.answers == {}


def test_time_running_out_leaves_the_silent_out():
    game = table("Ana", "Ben", "Cy")
    game.record_answer("Ana", "Pizza")
    game.close_answers()
    assert game.history[-1]["answers"] == {"Ana": "Pizza"}
    with pytest.raises(GameError):
        game.record_answer("Ben", "Pizza")  # too late


def test_three_prompts_then_the_result():
    game = table("Ana", "Ben")
    for _ in range(3):
        answer(game, "1", "1")
        assert game.phase is Phase.ANSWERED
        game.next_round()
    assert game.phase is Phase.RESULT and game.reveal_pending
    game.mark_revealed()
    assert not game.reveal_pending


def test_play_again_starts_a_new_game_with_whoever_waited():
    game = table("Ana", "Ben", deck=(PIZZA,))
    game.add_player("Cy")
    answer(game, "1", "2")
    game.next_round()
    game.mark_revealed()
    game.start_game([DEBATE])
    assert game.players == ["Ana", "Ben", "Cy"] and game.game_number == 2 and game.history == []


# ---- leaving ---------------------------------------------------------------------------


def test_a_player_who_leaves_mid_prompt_is_not_waited_for():
    game = table("Ana", "Ben", "Cy")
    game.record_answer("Ana", "Pizza")
    game.record_answer("Ben", "Tacos")
    game.remove_player("Cy")
    assert game.phase is Phase.ANSWERED


def test_leaving_drops_the_answer_in_progress_but_keeps_earlier_ones():
    game = table("Ana", "Ben", "Cy")
    answer(game, "1", "1", "2")
    game.next_round()
    game.record_answer("Cy", "Hot dog is not")
    game.remove_player("Cy")
    assert "Cy" not in game.answers and game.history[0]["answers"]["Cy"] == "Tacos"


def test_down_to_one_player_the_game_wraps_up():
    game = table("Ana", "Ben")
    answer(game, "1", "1")
    game.next_round()
    game.remove_player("Ben")
    assert game.phase is Phase.RESULT and game.result.stopped
    assert len(game.result.rounds) == 1


def test_someone_waiting_can_leave():
    game = table("Ana", "Ben")
    game.add_player("Cy")
    game.remove_player("Cy")
    assert game.waiting == [] and game.phase is Phase.ANSWERS


# ---- the result --------------------------------------------------------------------------


def test_who_is_most_in_sync_and_the_lone_wolf():
    result = finished(("1", "1", "2"), ("2", "2", "1"), ("1", "1", "1"))
    assert result.best == [{"players": ["Ana", "Ben"], "matches": 3, "of": 3}]
    assert result.unanimous == 1 and result.answered == 3
    assert result.alone == {"Cy": 2} and result.lone_wolf == "Cy"


def test_being_alone_once_does_not_make_a_lone_wolf():
    result = finished(("1", "1", "2"), ("1", "1", "1"), ("2", "2", "2"))
    assert result.alone == {"Cy": 1} and result.lone_wolf is None


def test_a_level_lone_wolf_is_nobody():
    assert lone_wolf({"Ana": 2, "Cy": 2}) is None
    assert lone_wolf({"Ana": 3, "Cy": 2}) == "Ana"


def test_two_players_have_no_odd_one_out():
    assert alone_on({"options": ["A", "B"], "answers": {"Ana": "A", "Ben": "B"}}) is None
    assert alone_on({"options": ["A", "B"], "answers": {"Ana": "A", "Ben": "B", "Cy": "B",
                                                        "Di": "A"}}) is None  # 2-2


def test_unanimous_needs_two_answers():
    assert not is_unanimous({"options": ["A", "B"], "answers": {"Ana": "A"}})
    assert is_unanimous({"options": ["A", "B"], "answers": {"Ana": "A", "Ben": "A"}})


def test_pairs_only_count_prompts_both_answered():
    history = [{"options": ["A", "B"], "answers": {"Ana": "A", "Ben": "A"}},
               {"options": ["A", "B"], "answers": {"Ana": "A"}}]
    assert pairs_alike(history) == [{"players": ["Ana", "Ben"], "matches": 1, "of": 1}]


def test_sides_put_the_bigger_side_first():
    done = {"options": ["Pizza", "Tacos"], "answers": {"Ana": "Tacos", "Ben": "Pizza", "Cy": "Tacos"}}
    assert sides(done) == {"Tacos": ["Ana", "Cy"], "Pizza": ["Ben"]}


@pytest.mark.parametrize("phase", ["answers", "answered", "result"])
def test_a_saved_game_comes_back_the_same(phase):
    game = table("Ana", "Ben", "Cy")
    game.record_answer("Ana", "Tacos")
    if phase != "answers":
        answer(game, None, "1", "2")
    if phase == "result":
        game.next_round()
        answer(game, "1", "1", "1")
        game.next_round()
        answer(game, "2", "2", "1")
        game.next_round()
    data = json.loads(json.dumps(game.to_dict()))
    back = ThisOrThat.from_dict(data)
    assert back.to_dict() == game.to_dict() and data["kind"] == KIND == "this or that"
    assert back.phase is game.phase and back.prompt == game.prompt


# ---- reading an answer (CHE-63) -----------------------------------------------------------


@pytest.mark.parametrize("text, picked", [
    ("2", "Tacos"), ("#2", "Tacos"), ("two", "Tacos"), ("the second one", "Tacos"),
    ("tacos", "Tacos"), ("TACOS!!", "Tacos"), ("def taco", "Tacos"), ("I'd say tacos", "Tacos"),
    ("1", "Pizza"), ("pizza obviously", "Pizza"), ("first", "Pizza"),
    ("pizza or tacos", None), ("lol", None), ("", None), (None, None),
    ("one of my favourite questions", None), ("1 2", None),
])
def test_reading_a_pick(text, picked):
    assert read_choice(text, PIZZA) == picked


@pytest.mark.parametrize("text, picked", [
    ("sandwich", "Hot dog is a sandwich"), ("not", "Hot dog is not"), ("Hot dog is not", "Hot dog is not"),
    ("hot dog", None), ("it's not a sandwich", None),
])
def test_reading_a_pick_between_long_options(text, picked):
    assert read_choice(text, DEBATE) == picked


@pytest.mark.parametrize("text, picked", [
    ("milk first", "Milk first"), ("cereal", "Cereal first"), ("first", None), ("2", "Milk first")])
def test_a_number_word_inside_an_option_is_part_of_it(text, picked):
    assert read_choice(text, MILK) == picked


@pytest.mark.parametrize("text, picked", [("1", "Top 10"), ("2", "Top 3"), ("10", None), ("top 3", "Top 3"), ("the top one", "Top 10")])
def test_a_digit_is_always_the_number_on_the_card(text, picked):
    assert read_choice(text, Prompt("Top 10", "Top 3")) == picked


# ---- the packs (CHE-58) --------------------------------------------------------------------


def test_the_four_packs_are_all_there_and_valid():
    assert set(PACKS) == {"Food", "Dating", "Hot Takes", "Campus"}
    for pack, prompts in PACKS.items():
        assert len(prompts) >= 2 * ROUNDS  # two games before a pack repeats
        assert all(is_valid(p) and p.pack == pack for p in prompts)
        keys = [frozenset((p.this.casefold(), p.that.casefold())) for p in prompts]
        assert len(set(keys)) == len(keys)


def test_every_prompt_fits_the_board_and_reads_by_name():
    for prompts in PACKS.values():
        for prompt in prompts:
            assert max(len(o) for o in prompt.options) <= MAX_OPTION
            assert read_choice("1", prompt) == prompt.this and read_choice("2", prompt) == prompt.that
            assert read_choice(prompt.this, prompt) == prompt.this
            assert read_choice(prompt.that, prompt) == prompt.that


def test_a_bad_prompt_in_the_file_is_skipped(tmp_path):
    path = tmp_path / "packs.json"
    path.write_text(json.dumps({"Food": [["Pizza", "pizza"], ["Pizza", "Tacos"]],
                                "Empty": [["x" * 40, "y"]]}))
    assert load_packs(path) == {"Food": (Prompt("Pizza", "Tacos", "Food"),)}
    path.write_text(json.dumps({"Empty": [["a", "a"]]}))
    with pytest.raises(ValueError):
        load_packs(path)


@pytest.mark.parametrize("name, pack", [("food", "Food"), ("hot takes", "Hot Takes"),
                                        ("HotTakes", "Hot Takes"), ("chess", None), (None, None)])
def test_finding_a_pack(name, pack):
    assert find_pack(name) == pack


def test_a_game_is_one_pack_and_the_packs_take_turns(tmp_path):
    deck = Deck(random.Random(1), tmp_path / "played.json")
    packs = []
    for _ in range(len(PACKS)):
        dealt = deck.deal()
        assert len(dealt) == ROUNDS and len({p.pack for p in dealt}) == 1
        packs.append(dealt[0].pack)
    assert sorted(packs) == sorted(PACKS)


def test_prompts_do_not_repeat_across_calls_until_the_pack_is_used_up(tmp_path):
    path = tmp_path / "played.json"
    seen = []
    for _ in range(len(PACKS) * 3):  # a new call each time
        for prompt in Deck(random.Random(len(seen)), path, "Food").deal():
            seen.append(frozenset(prompt.options))
    first = seen[: len(PACKS["Food"])]
    assert len(set(first)) == len(first)  # the whole pack before any repeat


def test_a_chosen_pack_is_kept(tmp_path):
    deck = Deck(random.Random(2), None, "Campus")
    assert {p.pack for _ in range(3) for p in deck.deal()} == {"Campus"}


def test_an_unreadable_history_is_ignored(tmp_path):
    path = tmp_path / "played.json"
    path.write_text("not json")
    assert Deck(random.Random(0), path).played == []
    Deck(random.Random(0), path).deal(2)
    assert len(json.loads(path.read_text())) == 2


# ---- what the host says ---------------------------------------------------------------------


@pytest.mark.parametrize("picks, players, line", [
    ({}, 3, "Not one answer. Bold strategy. Next."),
    ({"Ana": "Tacos"}, 3, "Just Ana, with Tacos. Everyone else is scared."),
    ({"Ana": "Tacos", "Ben": "Tacos"}, 2, "You both picked Tacos. Cute."),
    ({"Ana": "Tacos", "Ben": "Tacos", "Cy": "Tacos"}, 3, "Unanimous! Everyone's with Tacos."),
    ({"Ana": "Pizza", "Ben": "Tacos"}, 2, "Split! Ana says Pizza, Ben says Tacos. Fight it out."),
    ({"Ana": "Pizza", "Ben": "Tacos", "Cy": "Tacos"}, 3,
     "Ben and Cy: Tacos. Ana, you're on your own with Pizza. Defend yourself."),
    ({"Ana": "Pizza", "Ben": "Tacos", "Cy": "Tacos", "Di": "Pizza"}, 4,
     "Dead even. Ana and Di: Pizza. Ben and Cy: Tacos."),
])
def test_how_the_group_split_is_said(picks, players, line):
    done = {"options": ["Pizza", "Tacos"], "answers": picks}
    assert script.split(PIZZA, sides(done), players) == line
    assert script.defends(sides(done)) == ("Fight it out" in line or "Defend" in line)


def test_the_prompt_is_read_as_a_question():
    assert script.ask(PIZZA, 1, 8) == "First one. Pizza, or Tacos?"
    assert script.ask(PIZZA, 4, 8) == "Pizza, or Tacos? Go!"
    assert script.ask(PIZZA, 8, 8) == "Last one. Pizza, or Tacos? Go!"


def test_the_rules_are_one_line():
    assert len(script.RULES.split()) <= 20 and "Shout" in script.RULES


@pytest.mark.parametrize("rounds, names", [
    ((("1", "1", "2"), ("2", "2", "1"), ("1", "1", "1")), ("Ana", "Ben", "Cy")),
    ((("1", "2", "1"), ("2", "1", "1"), ("1", "1", "2")), ("Ana", "Ben", "Cy")),
    ((("1", "2"), ("2", "1"), ("1", "2")), ("Ana", "Ben")),
    ((("1", "1"), ("2", "2"), ("1", "1")), ("Ana", "Ben")),
    (((None, None, None),) * 3, ("Ana", "Ben", "Cy")),
])
def test_every_ending_can_be_said(rounds, names):
    result = finished(*rounds, names=names)
    for line in (script.result_start(result), script.result_answer(result), script.result_rest(result),
                 script.caption(result), script.subtitle(result)):
        assert isinstance(line, str)
    assert len(script.facts(result)) <= 2


def test_the_ending_for_a_duo_is_a_score():
    result = finished(("1", "1"), ("2", "1"), ("1", "1"), names=("Ana", "Ben"))
    assert script.result_answer(result) == "2 out of 3!"
    assert script.caption(result) == "2 out of 3"


def test_the_ending_for_a_group_names_the_pair_and_the_lone_wolf():
    result = finished(("1", "1", "2"), ("2", "2", "1"), ("1", "1", "1"))
    assert script.result_answer(result) == "Ana and Ben!"
    rest = script.result_rest(result)
    assert "3 times out of 3" in rest and "1 out of 3" in rest and "lone wolf: Cy" in rest
    assert script.facts(result) == [("All agreed", "1 of 3"), ("Lone wolf", "Cy")]


def test_a_duo_that_never_matches_scores_zero():
    result = finished(("1", "2"), ("2", "1"), ("1", "2"), names=("Ana", "Ben"))
    assert result.best == [] and script.result_answer(result) == "0 out of 3!"
    assert script.caption(result) == "0 out of 3" and script.facts(result) == []


def test_the_order_is_kept_all_game():
    game = ThisOrThat()
    for name in ("Ana", "Ben", "Cy"):
        game.add_player(name)
    game.start_game([PIZZA, DEBATE], order=["cy", "Ana"])
    assert game.turn_order == ["Cy", "Ana", "Ben"]
    game.record_answer("Cy", "Pizza")
    game.retract(["Cy"])
    assert game.pending == ["Ana", "Ben", "Cy"]
    game.close_answers()
    game.next_round()
    assert game.turn_order == ["Cy", "Ana", "Ben"]
    game.remove_player("Ana")
    assert ThisOrThat.from_dict(game.to_dict()).turn_order == ["Cy", "Ben"]


@pytest.mark.parametrize("prompt, text, picks", [
    (PIZZA, "tacos pizza tacos tacos", ["Tacos", "Pizza", "Tacos", "Tacos"]),
    (PIZZA, "Um, definitely tacos! Pizza.", ["Tacos", "Pizza"]),
    (PIZZA, "two one the second one", ["Tacos", "Pizza", "Tacos"]),
    (PIZZA, "lol what", []),
    (Prompt("Ice cream", "Cake"), "ice cream ice cream cake", ["Ice cream", "Ice cream", "Cake"]),
])
def test_reading_every_shout_in_a_burst(prompt, text, picks):
    assert read_picks(text, prompt) == picks


def test_a_big_group_is_counted_not_listed():
    done = {"options": ["Pizza", "Tacos"],
            "answers": {f"P{n}": "Tacos" if n == 7 else "Pizza" for n in range(8)}}
    assert script.split(PIZZA, sides(done), 8) == (
        "7 for Pizza. P7, you're on your own with Tacos. Defend yourself.")
    done["answers"].update(P5="Tacos", P6="Tacos")
    assert script.split(PIZZA, sides(done), 8) == "5 for Pizza, 3 for Tacos."
