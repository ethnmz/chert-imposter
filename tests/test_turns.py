import asyncio
from unittest.mock import AsyncMock

import pytest

from facetime.host import ask
from facetime.turns import TurnCall


@pytest.mark.asyncio
async def test_wrong_speaker_duplicate_and_late_transcript():
    turns = asyncio.Queue()

    async def listen(turn):
        turns.put_nowait(turn)
        return True

    call = TurnCall(AsyncMock(), listen)
    task = asyncio.create_task(call.receive("Ben", "vote", "voice"))
    voice = await turns.get()
    assert not call.submit(voice, None, "Cy")
    assert not call.submit(voice, "Ana", "Cy")
    with pytest.raises(RuntimeError):
        await call.receive("Ana", "vote", "voice")
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    task = asyncio.create_task(call.receive("Ben", "vote", "text"))
    text = await turns.get()
    assert not call.submit(voice, "Ben", "Cy")
    assert not call.submit(text, "Ben", " ")
    assert call.submit(text, "Ben", " Ana ")
    assert not call.submit(text, "Ben", "Cy")
    assert await task == "Ana"
    assert not call.submit(text, "Ben", "Cy")


@pytest.mark.asyncio
async def test_unattributed_voice_can_fall_back_to_verified_text():
    async def listen(turn):
        if turn.source == "voice":
            return False
        return call.submit(turn, "Ana", "crunchy")

    call = TurnCall(AsyncMock(), listen)
    assert await ask(call, "Ana", "clue", "Your clue?", True) == ("crunchy", "text")


@pytest.mark.asyncio
async def test_anyone_can_speak_during_the_discussion_but_not_during_a_vote():
    turns = asyncio.Queue()

    async def listen(turn):
        turns.put_nowait(turn)
        return True

    call = TurnCall(AsyncMock(), listen)
    task = asyncio.create_task(call.receive(None, "discussion", "voice"))
    turn = await turns.get()
    assert call.submit(turn, None, " let's vote ")
    assert await task == "let's vote"

    task = asyncio.create_task(call.receive(None, "vote", "voice"))
    turn = await turns.get()
    assert not call.submit(turn, None, "Ana")  # a vote needs a named voter
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
