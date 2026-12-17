from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

import game
from facetime import camera
from facetime.host import ask, play, welcome
from facetime.question import interrogator


@pytest.mark.asyncio
async def test_fallback():
    call = AsyncMock()
    call.receive.side_effect = [TimeoutError, "  chewy "]
    assert await ask(call, "A", "clue", "Ready?", True) == ("chewy", "text")
    call.receive.assert_awaited_with("A", "clue", "text")


@pytest.mark.asyncio
@pytest.mark.parametrize("content,player", [
    ('{"clue":1,"question":2}', "Ben"),
    ('{"clue":-1,"question":0}', "Ana"),
    ('{"clue":true,"question":1}', "Ana"),
    ('{"clue":1,"question":99}', "Ana"),
    ('{}', "Ana"), ("invalid", "Ana"),
])
async def test_neutral_question(content, player):
    reply = NS(stop_reason="end_turn", content=[NS(type="text", text=content)])
    create = AsyncMock(return_value=reply)
    choose = interrogator(NS(messages=NS(create=create)), "test")
    name, prompt = await choose([("Ana", "red"), ("Ben", "crunchy")])
    assert name == player and prompt.endswith("?")
    assert "Ana" not in str(create.call_args)


@pytest.mark.asyncio
@pytest.mark.parametrize("reply,player", [
    # Thinking precedes the answer on current models.
    (NS(stop_reason="end_turn", content=[NS(type="thinking", thinking=""),
                                         NS(type="text", text='{"clue":1,"question":0}')]), "Ben"),
    # Thinking used the whole budget: no text block, fall back.
    (NS(stop_reason="max_tokens", content=[NS(type="thinking", thinking="")]), "Ana"),
    (NS(stop_reason="refusal", content=[]), "Ana"),
])
async def test_question_skips_thinking(reply, player):
    create = AsyncMock(return_value=reply)
    choose = interrogator(NS(messages=NS(create=create)), "test")
    name, prompt = await choose([("Ana", "red"), ("Ben", "crunchy")])
    assert name == player and prompt.startswith(f"{player}, ") and prompt[len(player) + 2].islower()
    kwargs = create.call_args.kwargs
    assert kwargs["max_tokens"] >= 1024 and kwargs["output_config"]["effort"] == "low"


@pytest.mark.asyncio
async def test_camera_cleanup(monkeypatch):
    result = NS(outcome="crew_wins", game_number=2, accused=["Ben"], impostor="Ben",
                common_word="Candy", odd_word="Mint", scores={"Ana": 1, "Ben": 0, "Cy": 1})
    frame = camera.card(result)
    assert (frame.width, frame.height) == (960, 540)
    participant = AsyncMock()
    participant.publish_track.return_value = NS(sid="camera")
    monkeypatch.setattr(camera.asyncio, "sleep", AsyncMock(side_effect=RuntimeError))
    with pytest.raises(RuntimeError):
        await camera.show_winner(NS(local_participant=participant), result)
    participant.unpublish_track.assert_awaited_once_with("camera")


@pytest.mark.skipif(not hasattr(game, "Game"), reason="requires CHE-17 draft or merged Game")
@pytest.mark.asyncio
async def test_two_rounds():
    state = game.Game()
    call = AsyncMock()
    call.receive.side_effect = ["Ana", "yes", "Ben", "yes", "Cy", "yes"]
    assert await welcome(state, call, 3)
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    for name in state.players:
        state.confirm_word(name)
    first = list(state.order)

    def reply(player, kind, source):
        if kind == "decision":
            return "Another round" if state.round == 1 else "Guess the Impostor"
        if kind == "vote":
            return "Ana" if player != "Ana" else "Ben"
        return "cool" if kind == "clue" else "summer"

    call.receive.side_effect = reply
    timer = AsyncMock()
    choose = AsyncMock(return_value=("Ana", "Why cool?"))
    result = await play(state, call, choose, sleep=timer)
    timer.assert_awaited_once_with(30)
    assert state.order == first[1:] + first[:1]
    assert len(result.votes) == 3 and len(result.interrogations) == 2
    assert len(result.clues) == 6
    assert "summer" in call.say.await_args.args[0]
    assert "Mint" in call.say.await_args.args[0]


@pytest.mark.skipif(not hasattr(game, "Game"), reason="requires CHE-17")
@pytest.mark.asyncio
async def test_all_voice_and_text_missing():
    state = game.Game()
    for name in ["Ana", "Ben", "Cy"]:
        state.add_player(name)
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    state.close_confirmations()
    call = AsyncMock()
    call.receive.return_value = None
    choose = AsyncMock()
    result = await play(state, call, choose, sleep=AsyncMock())
    choose.assert_not_awaited()
    assert result.votes == {}
    assert all(c["source"] == "skipped" for c in result.clues)


@pytest.mark.asyncio
async def test_timeout_question():
    create = AsyncMock(side_effect=TimeoutError)
    choose = interrogator(NS(messages=NS(create=create)), "test")
    name, prompt = await choose([("Ana", "crunchy"), ("Ben", "red")])
    assert name == "Ben" and "red" not in prompt


@pytest.mark.skipif(not hasattr(game, "Game"), reason="requires CHE-17")
@pytest.mark.asyncio
async def test_drop_while_waiting_for_clue():
    state = game.Game()
    for name in ("Ana", "Ben", "Cy"):
        state.add_player(name)
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    state.close_confirmations()
    call = AsyncMock()

    def drop(player, kind, source):
        state.remove_player(player)
        return "late"

    call.receive.side_effect = drop
    result = await play(state, call, AsyncMock())
    assert result.clues == []
    assert result.outcome in ("impostor_left", "not_enough_players")
    call.receive.assert_awaited_once()


def test_reveal_reads_scores_highest_first():
    from facetime.host import reveal
    result = NS(clues=[], interrogations=[], accused=["Ben"], impostor="Ben", odd_word="Mint",
                common_word="Candy", outcome="crew_wins", scores={"Cy": 1, "Ana": 2, "Ben": 0})
    assert reveal(result).endswith("Scores, Ana 2, Cy 1, Ben 0.")

def test_reveal_quotes_without_doubled_punctuation():
    from facetime.host import reveal
    result = NS(clues=[{"player": "Sai", "text": "Sweet and chewy."}],
                interrogations=[{"player": "Ana", "answer": "It's sugary!"}], accused=["Ben"],
                impostor="Ben", odd_word="Mint", common_word="Candy", outcome="crew_wins",
                scores={"Ana": 1})
    text = reveal(result)
    assert "Sai said “Sweet and chewy”" in text and "explained, “It's sugary”." in text
    assert ".”." not in text
