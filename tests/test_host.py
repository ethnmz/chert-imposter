from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

import game
from facetime import camera
from facetime.host import ask, play, welcome


@pytest.mark.asyncio
async def test_fallback():
    call = AsyncMock()
    call.receive.side_effect = [TimeoutError, "  chewy "]
    assert await ask(call, "A", "clue", "Ready?", True) == ("chewy", "text")
    call.receive.assert_awaited_with("A", "clue", "text")


@pytest.mark.asyncio
async def test_camera_cleanup(monkeypatch):
    result = NS(outcome=game.Outcome.CREW_WINS, game_number=2, accused=["Ben"], impostor="Ben",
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
    choose = AsyncMock(return_value=[{"player": "Ana", "question": "Ana, why cool?"}])
    result = await play(state, call, choose, sleep=timer, story=AsyncMock(return_value=""))
    assert [c.args[0] for c in timer.await_args_list] == [50, 10]
    assert state.order == first[1:] + first[:1]
    assert len(result.votes) == 3 and len(result.interrogations) == 2
    assert len(result.clues) == 6
    said = [c.args[0] for c in call.say.await_args_list]
    assert any("Mint" in line and "Gum" in line for line in said)  # reveal_facts
    assert said[-1].startswith("Scores:")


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
    choose = AsyncMock(return_value=[])
    result = await play(state, call, choose, sleep=AsyncMock())
    # Nobody answers anything, not even "still here?": the call is empty.
    assert result.votes == {} and result.clues == []
    assert result.outcome in ("impostor_left", "not_enough_players")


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
    result = await play(state, call, AsyncMock(return_value=[]))
    assert result.clues == []
    assert result.outcome in ("impostor_left", "not_enough_players")
    call.receive.assert_awaited_once()


@pytest.mark.asyncio
async def test_camera_card_uses_the_script_caption():
    from game.script import winner_caption
    result = NS(outcome=game.Outcome.CREW_WINS, game_number=1, accused=["Ben"], impostor="Ben",
                odd_word="Mint", common_word="Candy", scores={})
    assert winner_caption(result)
    frame = camera.card(result)
    assert (frame.width, frame.height) == (960, 540)


@pytest.mark.asyncio
async def test_interrogation_skips_a_player_who_left():
    state = game.Game()
    for name in ("Ana", "Ben", "Cy", "Dee"):
        state.add_player(name)
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    state.close_confirmations()
    gone, asked_next = [p for p in state.players if p != state.impostor][:2]
    call = AsyncMock()

    def reply(player, kind, source):
        if kind == "decision":
            return "guess"
        if kind == "vote":
            return next(p for p in state.players if p != player)
        return "cool"
    call.receive.side_effect = reply

    async def questions(g):
        g.remove_player(gone)  # hangs up while Claude is drafting
        return [{"player": gone, "question": "Why?"}, {"player": asked_next, "question": "Why?"}]
    await play(state, call, questions, sleep=AsyncMock())
    asked = [c.args[0] for c in call.receive.await_args_list if c.args[1] == "explanation"]
    assert asked == [asked_next]


def test_card_fits_long_names_and_words():
    from PIL import Image, ImageDraw
    draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    text, font = camera.fit(draw, "Bartholomew-Maximilian " * 4, 76)
    assert draw.textlength(text, font=font) <= 800 and text.endswith("…")


def test_card_lists_tied_scores_like_the_spoken_scoreboard(monkeypatch):
    drawn = []
    real = camera.ImageDraw.ImageDraw.text
    monkeypatch.setattr(camera.ImageDraw.ImageDraw, "text",
                        lambda self, xy, text, **kw: (drawn.append(text), real(self, xy, text, **kw)))
    result = NS(outcome=game.Outcome.CREW_WINS, game_number=1, accused=["Cy"], impostor="Cy",
                common_word="Mint", odd_word="Gum", scores={"Cy": 1, "ben": 1, "Ana": 0})
    camera.card(result)
    assert "ben 1   Cy 1   Ana 0" in drawn and "Group: Mint   ·   Impostor: Gum" in drawn
