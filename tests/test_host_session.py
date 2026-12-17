from unittest.mock import AsyncMock

import pytest

import game
from facetime.host import direct, host_session, play, welcome

needs_game = pytest.mark.skipif(not hasattr(game, "Game"), reason="requires CHE-17 Game")
pytestmark = pytest.mark.asyncio


def counting(state):
    """An act like GameSession.run that records how many changes it applied."""
    inner = direct(state)
    calls = []

    async def act(fn):
        calls.append(fn)
        return await inner(fn)
    return act, calls


def script(state, again="no"):
    names = iter(["Hey, I'm Ana", "Ben", "it's Cy"])

    def reply(player, kind, source):
        if kind == "count":
            return "three of us"
        if kind == "name":
            return next(names)
        if kind == "confirmation":
            return "Yeah"
        if kind == "decision":
            return "let's guess the imposter"
        if kind == "vote":
            return "I vote for Ana" if player != "Ana" else "Ben"
        if kind == "again":
            return again
        return "sweet" if kind == "clue" else "it's sugary"
    return reply


@needs_game
async def test_host_session_runs_one_game_through_act_and_ends():
    state = game.Game()
    act, calls = counting(state)
    call = AsyncMock()
    call.receive.side_effect = script(state)

    async def words(g, c, a):
        await a(lambda x: x.close_confirmations())
    pair = AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum"))
    questions = AsyncMock(return_value=[{"player": "Ana", "question": "Ana, why that clue?"}])

    result = await host_session(state, call, questions=questions, pick_pair=pair,
                                deliver_words=words, act=act, sleep=AsyncMock())
    assert state.players == ["Ana", "Ben", "Cy"]
    assert result.votes and result.outcome in ("crew_wins", "impostor_wins")
    assert state.phase == game.Phase.ENDED
    assert len(calls) > 10
    assert "heading out" in call.say.await_args.args[0]


@needs_game
async def test_host_session_play_again_starts_second_game():
    state = game.Game()
    answers = iter(["play again", "we're done"])
    call = AsyncMock()
    base = script(state)
    call.receive.side_effect = lambda p, k, s: next(answers) if k == "again" else base(p, k, s)

    async def words(g, c, a):
        await a(lambda x: x.close_confirmations())
    pair = AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum"))
    recap = AsyncMock()
    result = await host_session(state, call, questions=AsyncMock(return_value=[]),
                                pick_pair=pair, deliver_words=words, recap=recap,
                                sleep=AsyncMock())
    assert result.game_number == 2 and pair.await_count == 2
    assert recap.await_count == 2
    assert "recap" in call.say.await_args.args[0]


@needs_game
async def test_welcome_gives_up_without_a_count():
    state = game.Game()
    call = AsyncMock()
    call.receive.return_value = "lots"
    assert not await welcome(state, call)
    assert state.players == []


@needs_game
async def test_text_clue_landing_first_makes_late_voice_clue_a_no_op():
    state = game.Game()
    for name in ("Ana", "Ben", "Cy"):
        state.add_player(name)
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    state.close_confirmations()
    first = state.current_speaker
    inner = direct(state)
    raced = []

    async def act(fn):
        if not raced:
            # iMessage fallback for the same player is applied just before the voice clue.
            raced.append(True)
            state.record_clue(first, "texted", source="text")
        return await inner(fn)

    call = AsyncMock()
    call.receive.side_effect = script(state)
    await play(state, call, AsyncMock(return_value=[]), AsyncMock(), act=act)
    round1 = [c for c in state.result.clues if c["round"] == 1]
    assert [c["player"] for c in round1].count(first) == 1
    assert next(c for c in round1 if c["player"] == first)["source"] == "text"


@needs_game
async def test_roster_players_are_read_back_and_confirmed():
    state = game.Game()
    for name in ("Ana", "Ben", "Cy"):
        state.add_player(name)
    call = AsyncMock()
    call.receive.return_value = "yes"
    assert await welcome(state, call)
    prompt = call.receive.await_args_list[0]
    assert prompt.args[:2] == (None, "again")
    assert "Did I get everyone?" in call.say.await_args_list[0].args[0]


@needs_game
async def test_wrong_roster_ends_the_session_without_a_game():
    state = game.Game()
    for name in ("Ana", "Ben", "Cy"):
        state.add_player(name)
    call = AsyncMock()
    call.receive.return_value = "no"
    pair = AsyncMock()
    assert await host_session(state, call, pick_pair=pair, deliver_words=AsyncMock()) is None
    pair.assert_not_awaited()
    assert state.phase == game.Phase.ENDED


@needs_game
async def test_resume_in_words_phase_closes_confirmations_and_plays():
    state = game.Game()
    for name in ("Ana", "Ben", "Cy"):
        state.add_player(name)
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    call = AsyncMock()
    call.receive.side_effect = script(state)
    pair, words = AsyncMock(), AsyncMock()
    result = await host_session(state, call, pick_pair=pair, deliver_words=words,
                                questions=AsyncMock(return_value=[]), sleep=AsyncMock())
    pair.assert_not_awaited() and words.assert_not_awaited()
    assert result.game_number == 1 and state.phase == game.Phase.ENDED


@needs_game
async def test_ended_game_is_not_replayed():
    state = game.Game()
    state.end_session()
    call = AsyncMock()
    await host_session(state, call, pick_pair=AsyncMock(), deliver_words=AsyncMock())
    call.say.assert_not_awaited()
