"""Trivia in the host worker: `GAME=trivia`, saves, and a whole rehearsal through `run_call`."""
import asyncio
import random
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.session import GameSession
from facetime import host_agent, mascots
from facetime.voice import VoiceCall
from game import Game
from game.trivia import Phase, Trivia, script
from tests.test_trivia_game import table

pytestmark = pytest.mark.asyncio


async def test_choosing_trivia_brings_professor_egg():
    assert host_agent.chosen_game("Trivia") == "trivia" == Trivia.kind
    assert host_agent.chosen_game("impostor") == "impostor"
    assert mascots.pick("trivia").name == "Professor Egg"


async def test_a_saved_game_is_resumed_and_never_as_another_game(tmp_path):
    store = tmp_path / "game.json"
    session = GameSession(table("Ana", "Ben"), store=store)
    await session.run(lambda g: g.record_answer("Ana", 2))
    resumed = host_agent.open_session(store, kind="trivia").game
    assert resumed.phase is Phase.STEAL and resumed.answering == "Ben"
    assert type(host_agent.open_session(store).game) is Game
    assert host_agent.open_session(None, kind="trivia").game.phase is Phase.LOBBY


async def test_the_helpers_work_without_texts(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIVIA_HISTORY", str(tmp_path / "asked.json"))
    monkeypatch.setenv("TRIVIA_PACK", "music")
    kit = host_agent.trivia_kit(GameSession(table("Ana", "Ben")), None, random.Random(1))
    assert {q.category for q in kit["deal"](2, 3)} == {"Music"}
    assert (tmp_path / "asked.json").exists()
    assert kit["card"] is None and kit["recap"] is None and kit["by_text"] is False


@pytest.mark.parametrize("count, names, questions", [
    ("two", ["Ana", "Ben"], 12), ("three", ["Ana", "Ben", "Cy"], 9),
    ("four", ["Ana", "Ben", "Cy", "Dee"], 12)])
async def test_the_worker_runs_trivia(monkeypatch, tmp_path, count, names, questions):
    from tests.test_host_agent import FakeAgentSession, FakeJob

    for name in ("PLAYERS_FILE", "GAME_STORE", "ANTHROPIC_API_KEY", "TRIVIA_PACK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TRIVIA_HISTORY", str(tmp_path / "asked.json"))
    monkeypatch.setattr(host_agent, "GAME", "trivia")
    monkeypatch.setattr(host_agent, "MASCOT", None)
    monkeypatch.setattr(host_agent, "host_stt", lambda: None)
    voices = []
    monkeypatch.setattr(host_agent, "host_tts", lambda who: voices.append(who.name))
    monkeypatch.setattr(host_agent, "AgentSession", FakeAgentSession)
    monkeypatch.setattr(host_agent, "observe", lambda *_: AsyncMock())
    monkeypatch.setattr(host_agent, "wait_for_bridge",
                        AsyncMock(return_value=SimpleNamespace(identity="chert-bridge-1")))
    tile = AsyncMock(return_value=None)
    monkeypatch.setattr(host_agent.visualizer, "start", tile)
    monkeypatch.setattr(host_agent, "greet_on_bridge_ready",
                        lambda _room, greet: (greet(), lambda: None)[1])
    said = []

    async def say(self, line):
        said.append(line)
    monkeypatch.setattr(VoiceCall, "say", say)
    joining = iter(names)

    async def receive(self, player, kind, source):
        return {"count": count, "name": next(joining) if kind == "name" else "",
                "confirmation": "yes", "picks": "pass", "again": "no"}[kind]
    monkeypatch.setattr("facetime.turns.TurnCall.receive", receive)
    job = FakeJob([])
    await asyncio.wait_for(host_agent.run_call(job), 10)
    assert tile.await_args.args[2].name == "Professor Egg" and voices == ["Professor Egg"]
    assert sum(line.startswith("Nobody got it.") for line in said) == questions
    assert script.goodbye(False) in said and job.events[-1] == "shutdown"


async def test_the_questions_are_in_the_package_that_gets_installed():
    text = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    assert '"game.trivia", ' in text and '"game.trivia" = ["packs.json"]' in text
