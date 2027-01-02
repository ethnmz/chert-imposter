"""Would You Rather: the state machine, the commands and the dilemmas."""
import json
import random

import pytest

from game import GameError
from game.would_you_rather import Dilemma, Phase, WouldYouRather
from game.would_you_rather.commands import read_command
from game.would_you_rather.packs import MAX_OPTION, Deck, find_pack, load_packs

DECK = [Dilemma("fly", "be invisible"), Dilemma("sing", "dance"), Dilemma("nap", "snack")]


def at(phase, deck=DECK):
    game = WouldYouRather()
    if phase is not Phase.LOBBY:
        game.start_game(deck)
    if phase is Phase.TALKING:
        game.finish_reading()
    if phase is Phase.AGAIN:
        for _ in deck:
            game.finish_reading()
            game.next_card()
    if phase is Phase.ENDED:
        game.end_session()
    assert game.phase is phase
    return game


# ---- the machine ----------------------------------------------------------------------


def test_a_whole_game_then_another():
    game = WouldYouRather()
    assert game.dilemma is None
    game.start_game(DECK)
    for dilemma in DECK:
        assert (game.phase, game.dilemma) == (Phase.READING, dilemma)
        game.finish_reading()
        assert (game.phase, game.dilemma) == (Phase.TALKING, dilemma)
        game.next_card()
    assert (game.phase, game.dilemma) == (Phase.AGAIN, None)
    game.play_again()
    assert game.phase is Phase.LOBBY
    game.start_game(DECK[:1])
    assert (game.game_number, game.dilemma) == (2, DECK[0])


@pytest.mark.parametrize("phase", Phase)
def test_each_step_only_happens_in_its_own_phase(phase):
    for step, allowed in ((lambda g: g.start_game(DECK), Phase.LOBBY),
                          (WouldYouRather.finish_reading, Phase.READING),
                          (WouldYouRather.next_card, Phase.TALKING),
                          (WouldYouRather.play_again, Phase.AGAIN)):
        game = at(phase)
        if phase is allowed:
            step(game)
            continue
        before = game.to_dict()
        with pytest.raises(GameError):
            step(game)
        assert game.to_dict() == before


@pytest.mark.parametrize("phase", Phase)
@pytest.mark.parametrize("command", ["next", "again", "done", None])
def test_a_command_counts_only_when_it_means_something(phase, command):
    game = at(phase)
    before = game.to_dict()
    means_something = {"next": phase is Phase.TALKING, "again": phase is Phase.AGAIN,
                       "done": phase is not Phase.ENDED, None: False}[command]
    assert game.obey(command) is means_something
    assert (game.to_dict() != before) is means_something


def test_two_people_asking_at_once_get_one_card():
    game = at(Phase.TALKING)
    assert game.obey("next") and not game.obey("next")
    assert game.card == 1


def test_a_game_needs_a_dilemma():
    with pytest.raises(GameError):
        WouldYouRather().start_game([])


@pytest.mark.parametrize("phase", Phase)
def test_a_save_comes_back_the_same(phase):
    game = at(phase)
    back = WouldYouRather.from_dict(json.loads(json.dumps(game.to_dict())))
    assert back.to_dict() == game.to_dict() and back.dilemma == game.dilemma


@pytest.mark.parametrize("phase, after", [
    (Phase.LOBBY, Phase.LOBBY), (Phase.READING, Phase.READING), (Phase.TALKING, Phase.READING),
    (Phase.AGAIN, Phase.LOBBY), (Phase.ENDED, Phase.ENDED)])
def test_a_restarted_host_always_has_something_to_read(phase, after):
    game = at(phase)
    card = game.card
    game.resume()
    assert (game.phase, game.card) == (after, card)


# ---- the commands ------------------------------------------------------------------------


@pytest.mark.parametrize("said", [
    "next", "Next.", "NEXT!", "next one", "Next card, please.", "Okay, next one.", "Next, next!",
    "next next", "the next one", "Let's go to the next one.", "Can we do the next one?",
    "Move on.", "let\u2019s move on", "skip", "Skip this one.", "I'd take the goose. Next!"])
def test_next(said):
    assert read_command(said, Phase.TALKING) == "next"


@pytest.mark.parametrize("said", [
    "The guy next to me would lose to a goose.", "Who's next?", "next time I'd pick the bear",
    "What would you do next?", "I'd skip breakfast", "You can't just move on from that",
    "He did it again.", "again", "play again", "yes", "no", "Done.", "stop", "I'm done with bears",
    "We're done for if it's a bear", "", None, "um", "..."])
def test_chatter_never_skips_a_card(said):
    assert read_command(said, Phase.TALKING) is None


@pytest.mark.parametrize("said", ["we're done", "Okay, we\u2019re done.", "We are all done",
                                  "I think we're done", "end the game", "Let's stop the game."])
@pytest.mark.parametrize("phase", [Phase.TALKING, Phase.AGAIN])
def test_done_at_any_point(said, phase):
    assert read_command(said, phase) == "done"


@pytest.mark.parametrize("said, command", [
    ("play again", "again"), ("Let's play again!", "again"), ("again", "again"),
    ("yes", "again"), ("Yeah, one more round.", "again"), ("another one", "again"),
    ("no", "done"), ("No thanks.", "done"), ("done", "done"), ("No, we're good.", "done"),
    ("next", None), ("that was fun", None), ("I'd never play that again with you", None)])
def test_play_again(said, command):
    assert read_command(said, Phase.AGAIN) == command


@pytest.mark.parametrize("text, phase, command", [
    ("NEXT", Phase.TALKING, "next"), ("Next ", Phase.TALKING, "next"),
    ("DONE", Phase.TALKING, "done"), ("done", Phase.READING, "done"),
    ("AGAIN", Phase.AGAIN, "again"), ("DONE", Phase.AGAIN, "done"),
    ("AGAIN", Phase.TALKING, None), ("lol the goose", Phase.TALKING, None)])
def test_texted_commands(text, phase, command):
    assert read_command(text, phase, typed=True) == command


# ---- the dilemmas --------------------------------------------------------------------------


def test_four_packs_of_twenty_with_nothing_twice():
    packs = load_packs()
    assert list(packs) == ["Chaotic", "Deep", "School/Life", "Hot Takes"]
    assert all(len(cards) == 20 for cards in packs.values())
    options = [o.casefold() for cards in packs.values() for d in cards for o in (d.this, d.that)]
    assert len(set(options)) == 160


@pytest.mark.parametrize("dilemma", [d for cards in load_packs().values() for d in cards], ids=str)
def test_a_dilemma_can_be_read_out_and_fits_the_card(dilemma):
    assert str(dilemma) == f"Would you rather {dilemma.this}, or {dilemma.that}?"
    for option in (dilemma.this, dilemma.that):
        assert option == option.strip() and option[0].islower() and option[-1] not in "?,"
        assert len(option) <= MAX_OPTION


@pytest.mark.parametrize("wanted, pack", [
    ("chaotic", "Chaotic"), ("DEEP", "Deep"), ("school", "School/Life"), ("hot takes", "Hot Takes"),
    ("", None), (None, None), ("spicy", None)])
def test_finding_a_pack(wanted, pack):
    assert find_pack(wanted) == pack


def test_nothing_repeats_for_four_games_even_across_calls(tmp_path):
    path = tmp_path / "packs.json"
    for seed in range(5):  # a new call each time, and a new round of packs after four
        games = [Deck(random.Random(seed * 10 + n), path).deal() for n in range(4)]
        assert all(len(game) == 20 for game in games)
        assert len({card for game in games for card in game}) == 80


def test_one_pack_only_is_shuffled_again():
    deck = Deck(random.Random(1), pack="Deep")
    first, second = deck.deal(), deck.deal()
    assert set(first) == set(second) == set(load_packs()["Deep"]) and first != second


@pytest.mark.parametrize("content", ["nonsense", '{"a": 1}', "[1]"])
def test_a_bad_history_is_ignored(tmp_path, content):
    path = tmp_path / "packs.json"
    path.write_text(content)
    assert len(Deck(random.Random(1), path).deal()) == 20
    assert len(json.loads(path.read_text())) == 1


def test_a_history_that_cannot_be_saved_does_not_stop_the_game(tmp_path):
    assert len(Deck(random.Random(1), tmp_path / "missing" / "packs.json").deal()) == 20
