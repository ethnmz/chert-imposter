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
    choose = AsyncMock(return_value=("Ana", "Ana, what made you think of that clue?"))

    result = await host_session(state, call, choose_question=choose, pick_pair=pair,
                                deliver_words=words, act=act, sleep=AsyncMock())
    assert state.players == ["Ana", "Ben", "Cy"]
    assert result.votes and result.outcome in ("crew_wins", "impostor_wins")
    assert state.phase == game.Phase.ENDED
    assert len(calls) > 10
    assert "leaving" in call.say.await_args.args[0]


@needs_game
async def test_host_session_play_again_starts_second_game():
    state = game.Game()
    answers = iter(["yes", "no"])
    call = AsyncMock()
    base = script(state)
    call.receive.side_effect = lambda p, k, s: next(answers) if k == "again" else base(p, k, s)

    async def words(g, c, a):
        await a(lambda x: x.close_confirmations())
    pair = AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum"))
    result = await host_session(state, call, choose_question=AsyncMock(return_value=("Ana", "Q?")),
                                pick_pair=pair, deliver_words=words, sleep=AsyncMock())
    assert result.game_number == 2 and pair.await_count == 2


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
    await play(state, call, AsyncMock(return_value=(first, "Q?")), AsyncMock(), act=act)
    round1 = [c for c in state.result.clues if c["round"] == 1]
    assert [c["player"] for c in round1].count(first) == 1
    assert next(c for c in round1 if c["player"] == first)["source"] == "text"


@needs_game
async def test_onboarding_reads_back_roster_and_gives_rules_after_words():
    state = game.Game()
    call = AsyncMock()
    call.receive.side_effect = script(state)
    order = []

    async def words(g, c, a):
        order.append("words")
        await a(lambda x: x.close_confirmations())
    call.say.side_effect = lambda text: order.append(text)
    await host_session(state, call, choose_question=AsyncMock(return_value=("Ana", "Q?")),
                       pick_pair=AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum")),
                       deliver_words=words, sleep=AsyncMock())
    assert "Great, that's everyone: Ana, Ben and Cy." in order
    rules = next(i for i, t in enumerate(order) if t.startswith("One of you has a different word"))
    assert order.index("words") < rules
