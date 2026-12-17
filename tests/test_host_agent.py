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
