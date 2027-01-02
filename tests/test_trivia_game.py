"""Trivia's rules in plain code: turns, steals, points, answers and the question packs."""
import json
import random
from collections import Counter

import pytest

from facetime.voice import without_echo
from game import GameError
from game.trivia import TIERS, Phase, Question, Trivia, packs, script
from game.trivia.answers import is_pass, read_answer

OPTIONS = ("Titanic", "Taylor Swift", "Billie Eilish", "The Who")


def ask(points=100, answer=1, category="Movies", text="Which one is it?"):
    return Question(category, points, text, OPTIONS, OPTIONS[answer - 1])


def table(*names, laps=1, points=100, start=True):
    game = Trivia()
    for name in names:
        game.add_player(name)
    if start:
        game.start_game([ask(points)] * (laps * len(names)))
    return game


def same(game):
    """A game survives being saved and loaded as JSON."""
    copy = Trivia.from_dict(json.loads(json.dumps(game.to_dict())))
    assert copy.to_dict() == game.to_dict()
    return copy


def finished(*who, names=("Ana", "Ben")):
    """A game where `who` got each question in turn (None: nobody)."""
    game = table(*names, laps=len(who) // len(names))
    for winner in who:
        while game.phase is not Phase.ANSWERED:
            game.record_answer(game.answering, 1) if game.answering == winner \
                else game.pass_turn(game.answering)
        game.next_question()
    return game.result


# ---- turns, steals and points ------------------------------------------------------------


def test_a_right_answer_scores_and_ends_the_question():
    game = table("Ana", "Ben", points=200)
    assert (game.phase, game.answering, game.asked) == (Phase.QUESTION, "Ana", "Ana")
    assert game.record_answer("ana", 1) is True
    assert game.phase is Phase.ANSWERED and game.answering is None
    assert game.scores == {"Ana": 200, "Ben": 0} and game.history[0]["winner"] == "Ana"


def test_a_miss_lets_the_next_player_steal_the_same_points():
    game = table("Ana", "Ben", "Cy")
    assert game.record_answer("Ana", 2) is False
    assert (game.phase, game.answering, game.asked) == (Phase.STEAL, "Ben", "Ana")
    assert [n for n, _ in game.open_options] == [1, 3, 4]  # numbers stay as on the card
    game.record_answer("Ben", 1)
    assert game.scores == {"Ana": 0, "Ben": 100, "Cy": 0}


def test_nobody_loses_points_and_only_one_player_can_steal():
    game = table("Ana", "Ben", "Cy")
    game.record_answer("Ana", 2)
    game.record_answer("Ben", 3)
    assert game.phase is Phase.ANSWERED and game.history[0]["winner"] is None
    assert set(game.scores.values()) == {0}
    assert game.history[0]["tries"] == [{"player": "Ana", "choice": "Taylor Swift"},
                                        {"player": "Ben", "choice": "Billie Eilish"}]


def test_passing_counts_as_a_miss():
    game = table("Ana", "Ben")
    game.pass_turn("Ana")
    assert game.phase is Phase.STEAL and len(game.open_options) == 4
    game.pass_turn("Ben")
    assert game.phase is Phase.ANSWERED


def test_an_option_that_was_wrong_cannot_be_picked_again():
    game = table("Ana", "Ben")
    game.record_answer("Ana", 2)
    before = game.to_dict()
    for number, reason in ((2, "already wrong"), (0, "1 to 4"), (5, "1 to 4")):
        with pytest.raises(GameError, match=reason):
            game.record_answer("Ben", number)
    assert game.to_dict() == before


def test_only_the_player_whose_turn_it_is_can_answer():
    game = table("Ana", "Ben")
    for action in (lambda: game.record_answer("Ben", 1), lambda: game.pass_turn("Ben"),
                   lambda: game.record_answer("Zed", 1)):
        with pytest.raises(GameError):
            action()
    assert game.phase is Phase.QUESTION and game.tries == []


def test_questions_go_round_the_table_and_the_last_player_passes_to_the_first():
    game, asked = table("Ana", "Ben", "Cy", laps=2), []
    while game.phase is not Phase.RESULT:
        asked.append(game.asked)
        game.pass_turn(game.asked)
        if asked[-1] == "Cy":
            assert game.answering == "Ana"
        game.record_answer(game.answering, 1)
        game.next_question()
    assert asked == ["Ana", "Ben", "Cy"] * 2
    assert game.scores == {"Ana": 200, "Ben": 200, "Cy": 200}


def test_the_winner_ties_and_a_game_without_points():
    assert finished("Ana", None).winners == ["Ana"]
    assert finished("Ana", "Ben").winners == ["Ana", "Ben"]
    assert finished(None, None).winners == []
    result = finished("Ben", "Ben")
    assert result.steals == {"Ben": 1} and result.right == 2


def test_phases_refuse_what_does_not_belong_to_them():
    game = Trivia()
    game.add_player("Ana")
    with pytest.raises(GameError, match="at least 2"):
        game.start_game([ask()])
    game.add_player("Ben")
    for action in (lambda: game.record_answer("Ana", 1), lambda: game.pass_turn("Ana"),
                   game.next_question, game.finish_early, game.mark_revealed):
        with pytest.raises(GameError):
            action()
    game.start_game([ask(), ask()])
    for action in (game.next_question, game.finish_early, game.mark_revealed,
                   lambda: game.start_game([ask(), ask()])):
        with pytest.raises(GameError):
            action()


@pytest.mark.parametrize("questions", [
    [], [ask()], [ask()] * 3,
    [Question("M", 100, "?", ("a", "b", "c", "c"), "a")] * 2,
    [Question("M", 100, "?", ("a", "b", "c"), "a")] * 2,
    [Question("M", 100, "?", ("a", "b", "c", "d"), "e")] * 2,
    [Question("M", 0, "?", ("a", "b", "c", "d"), "a")] * 2])
def test_an_unfair_or_broken_deal_is_refused_and_changes_nothing(questions):
    game = table("Ana", "Ben", start=False)
    before = game.to_dict()
    with pytest.raises(GameError):
        game.start_game(questions)
    assert game.to_dict() == before


def test_finishing_early_keeps_the_scores():
    game = table("Ana", "Ben", laps=2)
    game.record_answer("Ana", 1)
    game.finish_early()
    assert game.phase is Phase.RESULT and game.result.winners == ["Ana"]
    assert not game.result.stopped and len(game.result.questions) == 1


def test_play_again_starts_from_zero_with_somebody_else_first():
    game = table("Ana", "Ben")
    game.record_answer("Ana", 1)
    game.finish_early()
    assert game.reveal_pending
    game.mark_revealed()
    assert not game.reveal_pending
    game.add_player("Cy")
    game.start_game([ask()] * 3)
    assert game.game_number == 2 and game.answering == "Ben"
    assert game.scores == {"Ana": 0, "Ben": 0, "Cy": 0} and game.result is None


# ---- joining and leaving -----------------------------------------------------------------


def test_joining():
    game = table("Ana", "Ben")
    assert game.add_player(" Cy ") == "Cy" and game.waiting == ["Cy"]
    game.add_player("Dee")
    for name in ("", "ana", "Eve"):  # no name, taken, full
        with pytest.raises(GameError):
            game.add_player(name)
    game.remove_player("dee")
    assert game.waiting == ["Cy"] and game.phase is Phase.QUESTION
    game.end_session()
    with pytest.raises(GameError, match="ended"):
        game.add_player("Eve")


def test_the_player_being_asked_leaves_and_the_next_can_steal():
    game = table("Ana", "Ben", "Cy", laps=2)
    game.remove_player("Ana")
    assert (game.phase, game.answering) == (Phase.STEAL, "Ben")
    game.record_answer("Ben", 1)
    assert [slot["player"] for slot in game.deck[1:]] == ["Ben", "Cy"] * 2
    assert game.scores == {"Ben": 100, "Cy": 0}


def test_the_stealer_leaves_and_the_question_is_over():
    game = table("Ana", "Ben", "Cy")
    game.pass_turn("Ana")
    game.remove_player("Ben")
    assert game.phase is Phase.ANSWERED and game.players == ["Ana", "Cy"]
    game.next_question()
    assert game.asked == "Cy"  # Ben's own question went with them
    game.pass_turn("Cy")
    assert game.answering == "Ana"


@pytest.mark.parametrize("phase", [Phase.QUESTION, Phase.STEAL, Phase.ANSWERED])
def test_a_duo_that_loses_one_stops_without_a_winner(phase):
    game = table("Ana", "Ben", laps=2)
    if phase is Phase.ANSWERED:
        game.record_answer("Ana", 1)
    elif phase is Phase.STEAL:
        game.pass_turn("Ana")
    game.remove_player("Ben")
    assert game.phase is Phase.RESULT and game.result.stopped and not game.result.winners
    assert set(game.result.scores) == {"Ana", "Ben"} and game.answering is None


def test_someone_who_leaves_between_questions_at_the_end_cannot_win():
    game = table("Ana", "Ben", "Cy")
    game.record_answer("Ana", 1)
    game.remove_player("Ana")
    for _ in range(2):
        game.next_question()
        game.record_answer(game.answering, 1)
    game.next_question()
    assert game.result.scores == {"Ben": 100, "Cy": 100}
    game.remove_player("Ben")  # after the ending it changes nothing
    assert game.phase is Phase.RESULT and game.result.winners == ["Ben", "Cy"]


# ---- save and restore ----------------------------------------------------------------------


def test_a_game_can_be_saved_and_restored_in_every_phase():
    game = Trivia()
    same(game)
    game.add_player("Ana"), game.add_player("Ben")
    game.start_game([ask(), ask(300, 4)])
    game.add_player("Cy")
    game = same(game)
    game.record_answer("Ana", 2)
    game = same(game)
    assert game.phase is Phase.STEAL and [n for n, _ in game.open_options] == [1, 3, 4]
    game.record_answer("Ben", 1)
    game = same(game)
    game.next_question()
    game.record_answer("Ben", 4)
    game.next_question()
    game = same(game)
    assert game.result.winners == ["Ben"] and game.reveal_pending
    game.end_session()
    assert same(game).phase is Phase.ENDED


# ---- reading answers ---------------------------------------------------------------------------


@pytest.mark.parametrize("said, number", [
    ("2", 2), ("#2", 2), ("Two.", 2), ("number two", 2), ("Option 2, please", 2), ("Too.", 2),
    ("the second one", 2), ("the last one", 4), ("For", 4), ("one", 1), ("I'm going with one", 1),
    ("Titanic!", 1), ("um, I think it's Taylor Swift", 2), ("Swift", 2), ("TAYLOR", 2),
    ("the who", 4), ("Billy Eilish", 3), ("billieeilish", 3), ("2, Taylor Swift", 2),
    ("I don't know, maybe Titanic", 1), ("Not sure. Titanic?", 1),
    ("", None), ("...", None), ("lol", None), ("5", None), ("two or three", None),
    ("Titanic or Taylor Swift", None), ("not Titanic", None), ("it's not two", None),
    ("this one is hard", None), ("what was the question again", None)])
def test_reading_an_answer(said, number):
    assert read_answer(said, OPTIONS) == number


@pytest.mark.parametrize("said", [
    "Just a second.", "Wait a second.", "One second.", "My first guess...", "Nice!", "Nice one.",
    "That's a good question.", "Ooh, good one.", "I love this show.", "I love this game.",
    "I saw that movie.", "Wait, who?", "Who sings that?", "How much time do I have?",
    "Time out.", "That's too long.", "This is amazing!", "Great.", "The big one.",
    "Is it my turn?", "Turn on the light.", "Three hundred points.", "Read it again, please."])
def test_table_talk_is_never_an_answer_to_any_question(said):
    for q in questions():
        assert read_answer(said, q.options) is None, q.text


def test_every_option_can_be_said_in_the_usual_ways():
    for q in questions():
        for number, option in enumerate(q.options, 1):
            word, nth = [("one", "first"), ("two", "second"), ("three", "third"),
                         ("four", "fourth")][number - 1]
            for said in (option, f"Um, {option.lower()}?", f"I don't know, {option}", f"{word}.",
                         f"I think it's {option}", f"the {nth} one", f"{word}, {option}"):
                assert read_answer(said, q.options) == number, (said, q.text)
                assert not is_pass(said)


def test_accents_apostrophes_and_numbers_inside_names():
    assert read_answer("beyonce", ("Rihanna", "Beyoncé", "Adele", "Sia")) == 2
    assert read_answer("Moes", ("Moe's", "Cheers", "MacLaren’s", "Arby's")) == 1
    films = ("Toy Story 3", "Cars", "Up", "Brave")
    assert read_answer("Toy Story 3", films) == 1 and read_answer("3", films) == 3


@pytest.mark.parametrize("said, passed", [
    ("pass", True), ("Um, I don't know.", True), ("No idea!", True), ("skip", True),
    ("I'll pass.", True), ("Not a clue.", True), ("Beats me!", True), ("Skip it.", True),
    ("I don't know, Titanic", False), ("Titanic", False), ("", False)])
def test_passing_out_loud(said, passed):
    assert is_pass(said) is passed


# ---- the packs ------------------------------------------------------------------------------------


def questions():
    return [q for pack in packs.PACKS.values() for q in pack]


def test_every_question_in_the_file_can_be_asked():
    raw = json.loads(packs.PACKS_FILE.read_text(encoding="utf-8"))
    assert list(packs.PACKS) == ["Pop Culture", "Music", "Movies", "Random Facts"]
    assert {pack: len(asked) for pack, asked in packs.PACKS.items()} \
        == {pack: len(entries) for pack, entries in raw.items()}  # none was skipped
    texts = [q.text for q in questions()]
    assert len(set(texts)) == len(texts)
    for pack in packs.PACKS.values():
        assert Counter(q.points for q in pack) == dict.fromkeys(TIERS, 8)


def test_no_question_gives_its_own_answer_away():
    for q in questions():
        assert read_answer(q.text, [q.answer]) is None or q.answer.casefold() not in q.text.casefold()


def test_an_echo_of_the_host_never_eats_an_answer():
    """The call drops the end of the host's last line from the start of an answer."""
    lines = [script.your_answer("Ana"), script.nudge("Ana"), script.nudge("Ana", False),
             script.steal("Ana", "Ben", None), script.steal("Ana", "Ben", "Titanic")]
    answers = {option for q in questions() for option in q.options}
    for said in [*answers, "one", "two", "three", "four", "1", "the first one", "pass"]:
        for line in lines:
            assert without_echo(said, line) == said


@pytest.mark.parametrize("change, reason", [
    ({"points": 150}, "points"), ({"text": "Name it."}, "question"),
    ({"text": "W" * 70 + "?"}, "question"), ({"answer": "Jaws"}, "one of"),
    ({"options": ("A", "B", "C")}, "four"), ({"options": ("A", "a", "B", "C")}, "four"),
    ({"options": ("Titanic", "W" * 23, "B", "C")}, "letters"),
    ({"options": ("Titanic", "Two", "One", "Three")}, "something else")])
def test_a_bad_question_is_refused(change, reason):
    fields = {"category": "M", "points": 100, "text": "Which?", "options": OPTIONS,
              "answer": "Titanic"}
    assert packs.problem(Question(**fields)) is None
    assert reason in packs.problem(Question(**{**fields, **change}))


def test_bad_questions_are_skipped_and_an_empty_file_is_an_error(tmp_path):
    file = tmp_path / "packs.json"
    good = {"points": 100, "question": "Which?", "answer": "Jaws", "wrong": ["Up", "Cars", "Brave"]}
    file.write_text(json.dumps({"A": [good, {**good, "points": 7}], "B": []}))
    assert [len(pack) for pack in packs.load_packs(file).values()] == [1]
    file.write_text(json.dumps({"A": []}))
    with pytest.raises(ValueError):
        packs.load_packs(file)


@pytest.mark.parametrize("players, laps", [(2, 6), (3, 3), (4, 3), (2, 2), (4, 1)])
def test_a_deal_is_fair_gets_harder_and_repeats_nothing(players, laps):
    dealt = packs.Deck(random.Random(1)).deal(players, laps)
    assert len(dealt) == len({q.text for q in dealt}) == players * laps
    points = [q.points for q in dealt]
    assert points == sorted(points)
    for lap in range(laps):
        row = dealt[lap * players:(lap + 1) * players]
        assert len({q.points for q in row}) == 1 and len({q.category for q in row}) == players
    for seat in range(players):
        mine = [q.category for q in dealt[seat::players]]
        assert len(set(mine)) == min(4, laps)
    assert all(packs.problem(q) is None for q in dealt)  # shuffled options still work


def test_the_right_answer_is_not_always_in_the_same_place():
    dealt = packs.Deck(random.Random(1)).deal(4, 3)
    assert len({q.options.index(q.answer) for q in dealt}) > 1


def test_questions_do_not_come_back_for_eight_games(tmp_path):
    seen = []
    for seed in range(8):  # a new call each time
        seen += [q.text for q in packs.Deck(random.Random(seed), tmp_path / "a.json").deal(4, 3)]
    assert len(set(seen)) == len(questions()) == 96
    assert packs.Deck(random.Random(9), tmp_path / "a.json").deal(4, 3)[0].text in seen[:12]


def test_keeping_to_one_pack_and_a_broken_history(tmp_path, caplog):
    file = tmp_path / "a.json"
    file.write_text('{"not": "a list"}')
    dealt = packs.Deck(random.Random(1), file, packs.find_pack("pop culture")).deal(4, 3)
    assert {q.category for q in dealt} == {"Pop Culture"} and len({q.text for q in dealt}) == 12
    assert "unreadable" in caplog.text and packs.find_pack("sports") is None
    packs.Deck(random.Random(1), tmp_path / "no" / "such" / "a.json").deal(2, 1)
    assert "Could not save" in caplog.text


# ---- whole games with random play -----------------------------------------------------


@pytest.mark.parametrize("players, laps", [(2, 6), (3, 3), (4, 3)])
def test_random_games_always_end_and_add_up(players, laps, tmp_path):
    rng = random.Random(players)
    for number in range(60):
        game = Trivia()
        for name in ("Ana", "Ben", "Cy", "Dee")[:players]:
            game.add_player(name)
        game.start_game(packs.Deck(rng, tmp_path / f"{number}.json").deal(players, laps))
        for _ in range(200):
            if game.phase is Phase.RESULT:
                break
            game = Trivia.from_dict(json.loads(json.dumps(game.to_dict())))  # a restart
            if rng.random() < 0.03:
                game.remove_player(rng.choice(game.players))
            elif game.phase is Phase.ANSWERED:
                game.next_question()
            elif rng.random() < 0.2:
                game.pass_turn(game.answering)
            else:
                game.record_answer(game.answering, rng.choice(game.open_options)[0])
        result = game.result
        assert game.phase is Phase.RESULT
        for player, points in result.scores.items():
            assert points == sum(q["points"] for q in result.questions if q["winner"] == player)
        assert all(len(q["tries"]) <= 2 for q in result.questions)
        best = max(result.scores.values())
        assert result.winners == ([] if result.stopped or not best else
                                  [p for p, n in result.scores.items() if n == best])
        if len(game.players) == players:  # nobody left: a full and fair game
            asked = [q["player"] for q in result.questions]
            assert {asked.count(p) for p in game.players} == {laps}
