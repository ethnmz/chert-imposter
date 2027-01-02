"""Would You Rather: the state machine, the commands and the dilemmas."""
import json
import random

import pytest

from game import GameError
from game.would_you_rather import Dilemma, Phase, WouldYouRather
from game.would_you_rather.commands import read_command
from game.menu.choices import read_choice
from game.would_you_rather import packs as packs_module
from game.would_you_rather.packs import GENERAL, MAX_OPTION, deal, find_pack, listings, load_packs

DECK = [Dilemma("fly", "be invisible", 64), Dilemma("sing", "dance"), Dilemma("nap", "snack")]


def at(phase, deck=DECK):
    game = WouldYouRather()
    if phase is not Phase.PACK:
        game.start_game(deck)
    if phase in (Phase.TALKING, Phase.SPLIT):
        game.finish_reading()
    if phase is Phase.SPLIT:
        game.show_split()
    if phase is Phase.AGAIN:
        for _ in deck:
            game.finish_reading()
            game.show_split()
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
        game.show_split()
        assert (game.phase, game.dilemma) == (Phase.SPLIT, dilemma)
        game.next_card()
    assert (game.phase, game.dilemma) == (Phase.AGAIN, None)
    game.play_again()
    assert game.phase is Phase.PACK
    game.start_game(DECK[:1])
    assert (game.game_number, game.dilemma) == (2, DECK[0])


@pytest.mark.parametrize("phase", Phase)
def test_each_step_only_happens_in_its_own_phase(phase):
    for step, allowed in ((lambda g: g.start_game(DECK), Phase.PACK),
                          (WouldYouRather.finish_reading, Phase.READING),
                          (WouldYouRather.show_split, Phase.TALKING),
                          (WouldYouRather.next_card, Phase.SPLIT),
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
@pytest.mark.parametrize("command", ["next", "again", "back", "done", None])
def test_a_command_counts_only_when_it_means_something(phase, command):
    game = at(phase)
    before = game.to_dict()
    means_something = {"next": phase is Phase.TALKING, "again": phase is Phase.AGAIN,
                       "back": phase not in (Phase.PACK, Phase.ENDED),
                       "done": phase is not Phase.ENDED, None: False}[command]
    assert game.obey(command) is means_something
    assert (game.to_dict() != before) is means_something


def test_two_people_asking_at_once_get_one_card():
    game = at(Phase.TALKING)
    assert game.obey("next") and not game.obey("next")
    game.next_card()
    assert game.card == 1 and not game.obey("next")


def test_a_game_needs_a_dilemma():
    with pytest.raises(GameError):
        WouldYouRather().start_game([])


@pytest.mark.parametrize("phase", Phase)
def test_a_save_comes_back_the_same(phase):
    game = at(phase)
    back = WouldYouRather.from_dict(json.loads(json.dumps(game.to_dict())))
    assert back.to_dict() == game.to_dict() and back.dilemma == game.dilemma


@pytest.mark.parametrize("phase, after", [
    (Phase.PACK, Phase.PACK), (Phase.READING, Phase.READING), (Phase.TALKING, Phase.READING),
    (Phase.SPLIT, Phase.READING), (Phase.AGAIN, Phase.PACK), (Phase.ENDED, Phase.ENDED)])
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


@pytest.mark.parametrize("said", ["Go back.", "go back to the packs", "back to the menu",
                                  "Let's pick another pack!", "a different pack", "Change packs."])
@pytest.mark.parametrize("phase", [Phase.TALKING, Phase.AGAIN])
def test_back_to_the_packs(said, phase):
    assert read_command(said, phase) == read_command(said, phase, typed=True) == "back"


def test_a_save_from_before_the_percentages_still_opens():
    data = at(Phase.TALKING).to_dict()
    for card in data["deck"]:
        del card["share"]
    assert WouldYouRather.from_dict(data).dilemma.share == 50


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
    assert isinstance(dilemma.share, int) and 0 < dilemma.share < 100


@pytest.mark.parametrize("wanted, pack", [
    ("chaotic", "Chaotic"), ("DEEP", "Deep"), ("school", "School/Life"), ("hot takes", "Hot Takes"),
    ("general", "General"), ("", None), (None, None), ("spicy", None)])
def test_finding_a_pack(wanted, pack):
    assert find_pack(wanted) == pack


@pytest.mark.parametrize("pack", ["Chaotic", "Deep", "School/Life", "Hot Takes", GENERAL])
def test_a_game_is_twenty_different_cards_of_its_pack(pack):
    cards = deal(pack, random.Random(1))
    assert len(cards) == len(set(cards)) == 20
    packs = load_packs()
    assert set(cards) <= {card for name in packs for card in packs[name] if pack in (name, GENERAL)}
    assert deal(pack, random.Random(2)) != cards


def test_general_mixes_the_packs():
    cards = set(deal(GENERAL, random.Random(1)))
    assert all(cards & set(pack) for pack in load_packs().values())


def test_a_small_pack_is_played_whole_and_a_big_one_is_not(monkeypatch):
    big = {"Few": tuple(DECK), "Many": tuple(Dilemma(f"a{n}", f"b{n}") for n in range(300))}
    monkeypatch.setattr(packs_module, "load_packs", lambda: big)
    assert set(deal("Few", random.Random(1))) == set(DECK)
    assert len(deal("Many", random.Random(1))) == len(deal(GENERAL, random.Random(1))) == 20


PACKS = {pack.name: pack for pack in listings()}


@pytest.mark.parametrize("said, pack", [
    ("General", "General"), ("one", "General"), ("A mix of everything.", "General"),
    ("Let's do Chaotic!", "Chaotic"), ("chaos", "Chaotic"), ("The deep one.", "Deep"),
    ("deep pack", "Deep"), ("pack number four", "School/Life"), ("School Life", "School/Life"),
    ("school slash life", "School/Life"), ("School/Life", "School/Life"), ("5", "Hot Takes"),
    ("Hot takes, please", "Hot Takes")])
def test_hearing_a_pack(said, pack):
    assert read_choice(said, listings()) == (PACKS[pack],)


@pytest.mark.parametrize("said", ["That's deep.", "My life is chaotic", "I'm done with school",
                                  "what's in general", "hot", None])
def test_chatter_picks_no_pack(said):
    assert read_choice(said, listings()) is None


def test_every_pack_is_on_the_menu():
    assert list(PACKS) == ["General", *load_packs()]
    assert all(pack.players == "" for pack in PACKS.values())
