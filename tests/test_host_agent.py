import asyncio
import random
from unittest.mock import AsyncMock

import pytest

import game
from app.session import GameSession
from facetime import host_agent

pytestmark = pytest.mark.asyncio
PHONES = {"Ana": "+15550000001", "Ben": "+15550000002", "Cy": "+15550000003"}


async def started():
    session = GameSession()
    for name, phone in PHONES.items():
        await session.join(name, phone)
    await session.run(lambda g: g.start_game(game.WordPair("Candy", "Mint", "Gum")))
    return session


async def test_texted_words_reminds_then_starts_without_late_players():
    session = await started()
    messenger = AsyncMock()
    await session.run(lambda g: g.confirm_word("Ana"))
    call = AsyncMock()
    deliver = host_agent.texted_words(session, messenger, wait=0.04, poll=0.01)
    await deliver(session.game, call, session.run)
    assert messenger.send_private.await_count == 3
    said = [c.args[0] for c in call.say.await_args_list]
    assert said[0] == game.script.words_sent()
    assert any("Ben" in line and "Cy" in line and "Ana" not in line for line in said[1:])
    assert session.game.phase == game.Phase.CLUES


async def test_texted_words_returns_once_everyone_replied():
    session = await started()
    for name in PHONES:
        await session.run(lambda g, n=name: g.confirm_word(n))
    call = AsyncMock()
    await host_agent.texted_words(session, AsyncMock(), wait=5, poll=0.01)(
        session.game, call, session.run)
    assert call.say.await_count == 1  # no reminder
    assert session.game.phase == game.Phase.CLUES


async def test_claude_helpers_work_without_a_client():
    session = await started()
    pick_pair, questions, story = host_agent.claude_helpers(None, random.Random(1))
    first, second = await pick_pair(), await pick_pair()
    assert first != second  # the used set avoids repeats
    await session.run(lambda g: g.close_confirmations())
    for name in list(session.game.order):
        await session.run(lambda g, n=name: g.record_clue(n, "sweet"))
    asked = await questions(session.game)
    assert asked and all(set(q) >= {"player", "question"} for q in asked)


async def test_a_finished_saved_game_starts_fresh_on_the_next_call(tmp_path):
    store = tmp_path / "game.json"
    old = GameSession(store=store)
    for name, phone in PHONES.items():
        await old.join(name, phone)
    await old.run(lambda g: g.end_session())  # the last call ended
    session = host_agent.open_session(store)
    assert session.game.phase == game.Phase.LOBBY and session.game.players == []


async def test_a_saved_game_in_progress_is_resumed(tmp_path):
    store = tmp_path / "game.json"
    old = GameSession(store=store)
    for name, phone in PHONES.items():
        await old.join(name, phone)
    await old.run(lambda g: g.start_game(game.WordPair("Candy", "Mint", "Gum")))
    session = host_agent.open_session(store)
    assert session.game.phase == game.Phase.WORDS and session.phone_of("Ana")


def test_claude_calls_are_bounded_for_a_live_call(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    client = host_agent.claude()
    assert client.timeout <= 10 and client.max_retries <= 1


class FakeVoiceSession:
    def __init__(self):
        self.handlers = {}

    def on(self, name, fn):
        self.handlers[name] = fn

    def off(self, name, fn):
        self.handlers.pop(name, None)

    def close(self):
        self.handlers["close"](object())


async def test_a_hang_up_mid_game_stops_the_host_quietly():
    voice = FakeVoiceSession()
    reached = []

    async def game_forever():
        await asyncio.sleep(3600)
        reached.append(True)

    run = asyncio.ensure_future(host_agent.until_closed(voice, game_forever()))
    await asyncio.sleep(0)
    voice.close()
    assert await run is None and not reached
    assert voice.handlers == {}


async def test_a_finished_game_returns_its_result():
    async def done():
        return "result"
    assert await host_agent.until_closed(FakeVoiceSession(), done()) == "result"


async def test_job_shutdown_still_cancels_the_host():
    voice = FakeVoiceSession()
    run = asyncio.ensure_future(host_agent.until_closed(voice, asyncio.sleep(3600)))
    await asyncio.sleep(0)
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run


def refusing(*phones):
    """A messenger whose private texts to these numbers fail."""
    from imessage.client import ChertError

    async def send_private(phone, text):
        if phone in phones:
            raise ChertError(422, "recipient_not_joined", "not joined")
    messenger = AsyncMock()
    messenger.send_private.side_effect = send_private
    return messenger


async def test_a_player_who_cannot_be_texted_sits_out_and_the_host_says_so():
    session = GameSession()
    for name, phone in {**PHONES, "Dee": "+15550000004"}.items():
        await session.join(name, phone)
    await session.run(lambda g: g.start_game(game.WordPair("Candy", "Mint", "Gum")))
    crew = next(p for p in session.game.players if p != session.game.impostor)
    call = AsyncMock()
    deliver = host_agent.texted_words(session, refusing(session.phone_of(crew)),
                                      wait=0.02, poll=0.01)
    await deliver(session.game, call, session.run)
    said = [c.args[0] for c in call.say.await_args_list]
    assert said[0] == game.script.sat_out([crew])
    assert said[1] == game.script.words_sent()
    assert crew not in session.game.players and len(session.game.players) == 3
    assert session.game.phase == game.Phase.CLUES
    assert session.phone_of(crew)  # still in the session for the next game


async def test_when_the_impostor_cannot_be_texted_the_host_does_not_wait_for_replies():
    session = await started()
    impostor = session.game.impostor
    call = AsyncMock()
    deliver = host_agent.texted_words(session, refusing(session.phone_of(impostor)),
                                      wait=5, poll=0.01)
    await deliver(session.game, call, session.run)
    assert [c.args[0] for c in call.say.await_args_list] == [game.script.sat_out([impostor])]
    assert session.game.phase == game.Phase.REVEAL


async def test_turn_time_claude_calls_do_not_retry(monkeypatch):
    """Questions and the story are waited on in silence: one timeout, no retry."""
    from game import script, words
    seen = {}
    monkeypatch.setattr(words, "choose_pair",
                        lambda rng, client, used=None: seen.setdefault("pair", client) and game.WordPair("Candy", "Mint", "Gum"))
    monkeypatch.setattr(script, "interrogation_questions",
                        lambda g, client: seen.setdefault("questions", client) and [])
    monkeypatch.setattr(script, "reveal_story", lambda r, client: seen.setdefault("story", client) and "")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    pick_pair, questions, story = host_agent.claude_helpers(host_agent.claude(), random.Random(1))
    session = await started()
    await pick_pair(); await questions(session.game); await story(None)
    assert seen["pair"].max_retries == host_agent.CLAUDE_RETRIES
    assert seen["questions"].max_retries == 0 and seen["story"].max_retries == 0
    assert seen["questions"].timeout == host_agent.CLAUDE_TIMEOUT


def test_a_new_session_uses_the_quick_game_by_default(tmp_path, monkeypatch):
    monkeypatch.setattr(host_agent, "GAME_FORMAT", "quick")
    assert host_agent.open_session(None).game.format == game.QUICK
    assert host_agent.open_session(tmp_path / "game.json").game.format == game.QUICK


def test_game_format_picks_full_and_falls_back_to_quick():
    assert host_agent.game_format("full") == game.FULL
    assert host_agent.game_format(" Quick ") == game.QUICK
    assert host_agent.game_format("marathon") == game.QUICK


async def test_a_finished_saved_game_starts_fresh_in_the_chosen_format(tmp_path):
    store = tmp_path / "game.json"
    old = GameSession(store=store)  # a full game from an earlier call
    await old.run(lambda g: g.end_session())
    session = host_agent.open_session(store, game.QUICK)
    assert session.game.format == game.QUICK and session.game.phase == game.Phase.LOBBY


async def test_a_resumed_game_keeps_its_saved_format(tmp_path):
    store = tmp_path / "game.json"
    old = GameSession(game.Game(format=game.FULL), store=store)
    for name, phone in PHONES.items():
        await old.join(name, phone)
    await old.run(lambda g: g.start_game(game.WordPair("Candy", "Mint", "Gum")))
    session = host_agent.open_session(store, game.QUICK)
    assert session.game.format == game.FULL and session.game.phase == game.Phase.WORDS
