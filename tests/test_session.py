"""Tests for the single owner of a running game (CHE-19)."""

import asyncio
import json
import random
import stat

import pytest

from app.session import GameSession
from game import Game, GameError, Phase, WordPair

PAIR = WordPair(category="Candy", common="Sour Patch Kids", odd="Swedish Fish")
PHONES = {
    "Ana": "+1 (555) 123-0001",
    "Ben": "+15551230002",
    "Cy": "+15551230003",
    "Di": "+15551230004",
}


def started(store=None) -> GameSession:
    session = GameSession(Game(random.Random(7)), store=store)

    async def setup() -> None:
        for name, phone in PHONES.items():
            await session.join(name, phone)
        await session.run(lambda game: game.start_game(PAIR))

    asyncio.run(setup())
    return session


def test_join_adds_the_player_and_remembers_the_phone():
    session = GameSession()

    name = asyncio.run(session.join("  Ana ", PHONES["Ana"]))

    assert name == "Ana"
    assert session.game.players == ["Ana"]
    assert session.phone_of("ana") == PHONES["Ana"]


def test_join_needs_a_phone_number():
    session = GameSession()

    with pytest.raises(ValueError):
        asyncio.run(session.join("Ana", "no number"))

    assert session.game.players == []


def test_a_rejected_join_leaves_no_phone_behind():
    session = GameSession()
    asyncio.run(session.join("Ana", PHONES["Ana"]))

    with pytest.raises(GameError):
        asyncio.run(session.join("ana", "+15559990000"))

    assert session.phones == {"Ana": PHONES["Ana"]}


def test_leave_removes_the_player_and_the_phone():
    session = GameSession()
    asyncio.run(session.join("Ana", PHONES["Ana"]))

    asyncio.run(session.leave("ANA"))

    assert session.game.players == []
    assert session.phones == {}


def test_run_returns_what_the_action_returns():
    session = started()

    words = {asyncio.run(session.run(lambda game, n=n: game.word_for(n))) for n in PHONES}

    assert words == {PAIR.common, PAIR.odd}


def test_run_passes_a_game_error_through_and_keeps_the_state():
    session = started()

    with pytest.raises(GameError):
        asyncio.run(session.run(lambda game: game.end_discussion()))

    assert session.game.phase is Phase.WORDS


def test_actions_are_applied_one_at_a_time():
    session = started()
    seen: list[str] = []

    def confirm(name: str):
        def action(game: Game) -> None:
            seen.append(f"start {name}")
            game.confirm_word(name)
            seen.append(f"end {name}")

        return action

    async def everyone() -> None:
        await asyncio.gather(*(session.run(confirm(name)) for name in PHONES))

    asyncio.run(everyone())

    assert [entry.split()[0] for entry in seen] == ["start", "end"] * len(PHONES)
    assert session.game.phase is Phase.CLUES


@pytest.mark.parametrize("sender", ["+15551230002", "0002", "(555) 123-0002", "***-***-0002"])
def test_a_sender_is_matched_by_trailing_digits(sender):
    assert started().player_for_phone(sender) == "Ben"


@pytest.mark.parametrize("sender", ["+15559999999", "02", "", "unknown"])
def test_an_unknown_sender_matches_nobody(sender):
    assert started().player_for_phone(sender) is None


def test_two_players_with_the_same_last_four_digits_are_not_guessed():
    session = GameSession()
    asyncio.run(session.join("Ana", "+15551230001"))
    asyncio.run(session.join("Ben", "+15559990001"))

    assert session.player_for_phone("0001") is None
    assert session.player_for_phone("+15559990001") == "Ben"


def test_the_session_is_saved_after_every_action(tmp_path):
    store = tmp_path / "game.json"
    session = started(store)

    saved = json.loads(store.read_text())

    assert saved["game"]["phase"] == "words"
    assert saved["phones"] == PHONES
    assert stat.S_IMODE(store.stat().st_mode) == 0o600
    assert list(tmp_path.iterdir()) == [store]
    assert session.to_dict() == saved


def test_a_saved_session_is_restored_mid_game(tmp_path):
    store = tmp_path / "game.json"
    before = started(store)
    asyncio.run(before.run(lambda game: game.confirm_word("Ana")))

    after = GameSession.load(store)

    assert after.to_dict() == before.to_dict()
    assert after.game.confirmed == {"Ana"}
    asyncio.run(after.run(lambda game: game.confirm_word("Ben")))
    assert json.loads(store.read_text())["game"]["confirmed"] == ["Ana", "Ben"]


def test_loading_with_nothing_saved_starts_a_new_session(tmp_path):
    session = GameSession.load(tmp_path / "game.json")

    assert session.game.phase is Phase.LOBBY
    assert session.phones == {}


def test_names_match_the_way_the_game_matches_them():
    session = GameSession()
    asyncio.run(session.join("Mary Jane", PHONES["Ana"]))

    assert session.phone_of("maryjane") == PHONES["Ana"]
    asyncio.run(session.leave("MARY  JANE"))
    assert session.phones == {}
    assert session.game.players == []
