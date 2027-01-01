"""Kiss, Marry, Kill on a call: the host, the texts, the tile, and the worker's wiring."""
import asyncio
import io
import random
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from app.session import GameSession
from facetime import host_agent, kmk, mascots, visualizer
from facetime.voice import VoiceCall
from game import Game, script as shared
from game.kmk import ACTIONS, ROUNDS, KissMarryKill, Phase, Trio, script
from imessage import kmk as texts
from imessage.client import ChertError, Inbound
from imessage.play import ACK, poll_once
from tests.test_kmk_game import ONE, THREE, TWO, finished, picks, play_round, table

pytestmark = pytest.mark.asyncio
PHONES = {"Ana": "+15550000001", "Ben": "+15550000002", "Cy": "+15550000003"}
DECK = (ONE, TWO, THREE)


def deal(rounds):
    return list(DECK[:rounds])


class Table:
    """A call with players who text. `answers[player]` is what they text each round (None:
    nothing), `spoken[kind]` what they say, and time passes only while the host waits."""

    def __init__(self, names=("Ana", "Ben", "Cy"), answers=None, spoken=None, game=None):
        self.session = GameSession(game or KissMarryKill())
        self.names, self.answers = names, answers or {}
        self.spoken = {"explanation": "It had to be done.", "again": "we're done", **(spoken or {})}
        self.said, self.effects, self.asked, self.now = [], [], [], 0.0
        self.messenger = AsyncMock()
        self.call = SimpleNamespace(say=self.say, effect=self.effect, receive=self.receive)

    @property
    def game(self):
        return self.session.game

    async def say(self, line):
        self.said.append(line)
        self.now += len(line.split()) / 2.6
        if line.endswith("Go!") and self.messenger.send_card.side_effect is None:
            sent = self.messenger.send_card.await_count  # drawn on a thread, in real time
            for _ in range(300):
                if self.messenger.send_card.await_count >= sent + len(self.game.pending):
                    break
                await asyncio.sleep(0.01)
        if line == script.greeting():
            for name in self.names:
                await self.session.join(name, PHONES[name])

        await asyncio.sleep(0)

    async def effect(self, name):
        self.effects.append(name)
        self.now += 1

    async def receive(self, player, kind, source):
        self.asked.append((player, kind))
        answer = self.spoken.get(kind)
        self.now += 15 if answer is None else 5
        return answer(player) if callable(answer) else answer

    async def sleep(self, seconds):
        self.now += seconds
        await asyncio.sleep(0)
        if self.game.phase is Phase.PICKS:
            for name in self.game.pending:  # one text at a time
                answer = self.answers.get(name, "1 2 3")
                if callable(answer):
                    answer = answer(self)
                if answer:
                    await texts.handle_text(self.session, PHONES[name][-4:], answer)
                    break

    async def run(self, **options):
        options = {"deal": deal, "checkin": True, "by_text": True, "call_limit": 900,
                   "options": lambda: texts.send_options(self.session, self.messenger),
                   "recap": lambda: texts.send_recap(self.session, self.messenger), **options}
        return await asyncio.wait_for(kmk.host_session(
            self.game, self.call, act=self.session.run, sleep=self.sleep,
            clock=lambda: self.now, **options), 10)


# ---- a whole call --------------------------------------------------------------------


async def test_a_call_from_hello_to_goodbye():
    t = Table(answers={"Cy": "3 1 2"})
    result = await t.run()
    assert t.game.phase is Phase.ENDED and len(result.rounds) == ROUNDS
    assert t.said[0] == script.greeting() and script.RULES in t.said
    for trio in DECK:
        assert script.options(trio) in t.said
    assert "Ana and Ben would kiss Shrek, marry Batman and kill Dracula." in t.said
    assert sum(kind == "explanation" for _, kind in t.asked) == 2 * ROUNDS
    order = [t.said.index(line) for line in (
        script.result_start(result), "Ana and Ben!", script.result_rest(result),
        script.goodbye())]
    assert order == sorted(order)
    assert t.effects.count("clue_in") == 2 * ROUNDS  # the last one gets "votes_done"
    assert t.effects.count("votes_done") == ROUNDS and t.effects[-1] == "bye"
    assert t.messenger.send_card.await_count == 3 * ROUNDS + 3  # the options, then the recap


async def test_nobody_s_picks_are_said_before_everyone_is_in():
    t = Table(names=("Ana", "Ben"), answers={
        "Ben": lambda t: "2 1 3" if t.said[-1].startswith("Still waiting on Ben.") else None})
    await t.run()
    first = next(i for i, line in enumerate(t.said) if "would kiss" in line)
    assert any(line.startswith("Still waiting on Ben.") for line in t.said[:first])
    assert "I didn't get your text" not in " ".join(t.said)


async def test_someone_who_never_texts_is_asked_out_loud():
    t = Table(answers={"Cy": None}, spoken={"picks": "kiss number two, marry one, kill three"})
    result = await t.run()
    assert ("Cy", "picks") in t.asked and ("Ana", "picks") not in t.asked
    assert script.ask_picks("Cy", late=True) in t.said
    assert all(done["picks"]["Cy"]["kiss"] == done["options"][1] for done in result.rounds)


async def test_a_half_answer_is_finished_with_one_more_question():
    replies = iter(["I'd kiss Batman", "Shrek"])
    t = Table(names=("Ana", "Ben"), answers={"Ben": None},
              spoken={"picks": lambda _: next(replies)})
    result = await t.run(deal=lambda _: [ONE])
    assert result.rounds[0]["picks"]["Ben"] == picks(ONE, "213")
    assert "Got it, kiss Batman. Ben, who do you marry?" in t.said


async def test_silence_skips_a_player_and_the_round_goes_on():
    t = Table(answers={"Cy": None}, spoken={"picks": None})
    result = await t.run()
    assert t.said.count(script.no_picks(["Cy"])) == ROUNDS
    assert all(set(done["picks"]) == {"Ana", "Ben"} for done in result.rounds)


async def test_a_group_that_never_answers_still_gets_a_goodbye_and_no_recap():
    t = Table(answers=dict.fromkeys(PHONES), spoken={"picks": None})
    result = await t.run()
    assert t.said.count(script.nobody_picked()) == ROUNDS and not result.pairs
    assert script.nothing_to_tell() in t.said and "recap" not in t.said[-1]
    assert t.messenger.send_card.await_count == 3 * ROUNDS


async def test_a_text_that_lands_while_someone_is_being_asked_ends_the_wait():
    session = GameSession(table("Ana", "Ben"))
    session.phones = dict(PHONES)
    session.game.record_picks("Ana", picks(ONE))
    call = AsyncMock()

    async def never(*_):
        await texts.handle_text(session, "0002", "3 2 1")
        await asyncio.Event().wait()
    call.receive.side_effect = never
    await asyncio.wait_for(kmk.ask_aloud(
        session.game, call, "Ben", session.run, late=True, poll=0), 1)
    assert session.game.history[0]["picks"]["Ben"] == picks(ONE, "321")
    assert call.say.await_count == 1


async def test_play_again_deals_new_names_without_the_rules():
    again = iter(["play again", "no"])
    t = Table(names=("Ana", "Ben"), spoken={"again": lambda _: next(again)})
    result = await t.run(call_limit=None)
    assert result.game_number == 2
    assert t.said.count(script.RULES) == 1 and script.next_game(2) in t.said


async def test_veterans_skip_the_rules():
    t = Table()
    await t.run(veterans=("Ana", "Ben", "Cy"))
    assert script.RULES not in t.said and script.rules_known() in t.said


async def test_too_few_players_at_the_start():
    t = Table(names=("Ana",))
    assert await t.run() is None
    assert shared.too_few_checked_in(1, 2) in t.said and t.game.phase is Phase.ENDED


async def test_a_duo_that_loses_one_wraps_up():
    async def leave(t):
        await texts.handle_text(t.session, "0002", "LEAVE GAME")
    t = Table(names=("Ana", "Ben"))
    usual = t.receive

    async def receive(player, kind, source):
        if kind == "explanation":
            await leave(t)
        return await usual(player, kind, source)
    t.call.receive = receive
    result = await t.run()
    assert result.stopped and script.stopped() in t.said
    assert "3 out of 3!" in t.said and len(result.rounds) == 1


async def test_a_rehearsal_needs_no_texts():
    names = iter(["I'm Ana", "Ben"])
    t = Table(spoken={"count": "two", "name": lambda _: next(names), "confirmation": "yes",
                      "picks": "kiss one marry two kill three"})
    result = await t.run(checkin=False, by_text=False, options=None, recap=None)
    assert t.game.players == ["Ana", "Ben"] and result.best[0]["matches"] == 9
    assert sum(kind == "picks" for _, kind in t.asked) == 2 * ROUNDS
    assert "recap" not in t.said[-1] and "text" not in " ".join(t.said).lower().replace("next", "")


# ---- time ------------------------------------------------------------------------------


async def test_a_game_gets_only_the_rounds_that_fit():
    assert kmk.rounds_that_fit(None, 4) == ROUNDS
    assert kmk.rounds_that_fit(800, 4) == ROUNDS  # a first game, after a slow check-in
    assert [kmk.rounds_that_fit(left, 4) for left in (500, 300, 100, 0)] == [2, 1, 0, 0]


@pytest.mark.parametrize("names", [("Ana", "Ben"), ("Ana", "Ben", "Cy")])
async def test_even_the_slowest_games_end_before_chert_ends_the_call(names):
    """Nobody ever texts, everyone half answers out loud, and they always want another."""
    def half(_):
        return "2" if t.said[-1].startswith("Got it") else "kiss 1"
    t = Table(names=names, answers=dict.fromkeys(PHONES), spoken={"picks": half,
              "again": "play again", "explanation": "x"})
    await t.run()
    assert t.now < 900 and t.game.phase is Phase.ENDED
    assert t.said[-1] == shared.call_back(True)


# ---- a restarted host -------------------------------------------------------------------


@pytest.mark.parametrize("saved", ["picks", "roasts", "result"])
async def test_a_restarted_host_goes_on_where_it_was(saved, tmp_path):
    session = GameSession(table("Ana", "Ben"), store=tmp_path / "game.json")
    session.phones = {name: PHONES[name] for name in ("Ana", "Ben")}
    if saved != "picks":
        play_round(session.game, "123", "213")
        session.game.record_defense("Ana", "Why?", "Because.")
    if saved == "result":
        for _ in range(2):
            session.game.end_roasts()
            play_round(session.game, "123", "123")
        session.game.end_roasts()
    await session.run(lambda g: None)
    t = Table()
    t.session = GameSession.load(tmp_path / "game.json")
    assert isinstance(t.game, KissMarryKill) and t.session.phones == session.phones
    result = await t.run()
    assert len(result.rounds) == ROUNDS and script.greeting() not in t.said
    assert t.said[0] == (script.back_for_result() if saved == "result" else script.back_mid_round())
    asked = [player for player, kind in t.asked if kind == "explanation"]
    assert len(asked) == {"picks": 6, "roasts": 5, "result": 0}[saved]


# ---- texts ---------------------------------------------------------------------------------


@pytest.fixture
def session():
    session = GameSession(table("Ana", "Ben", "Cy"))
    session.phones = dict(PHONES)
    return session


async def test_picks_by_text_get_a_thumbs_up(session):
    assert await texts.handle_text(session, "0001", "Batman, Shrek, Dracula") == ACK
    assert session.game.picks["Ana"] == picks(ONE, "213")
    assert await texts.handle_text(session, "0001", "1 2 3") == ACK  # changed their mind
    assert session.game.picks["Ana"] == picks(ONE)


async def test_an_unclear_text_is_answered_with_how_to_do_it(session):
    assert await texts.handle_text(session, "0001", "1 1 2") == texts.unclear_text(ONE)
    assert session.game.picks == {}
    await texts.handle_text(session, "0001", "1 2 3")
    assert await texts.handle_text(session, "0001", "lol") is None  # just chatting


async def test_the_example_in_the_reply_is_right():
    lines = texts.unclear_text(ONE).splitlines()
    assert [line.split()[1] for line in lines[-3:]] == [
        picks(ONE, "213")[action] for action in ACTIONS]


async def test_late_strangers_and_leavers(session):
    play_round(session.game, "123", "123")
    session.game.close_picks()
    assert await texts.handle_text(session, "0003", "1 2 3") == texts.TOO_LATE
    assert await texts.handle_text(session, "0003", "haha") is None
    assert await texts.handle_text(session, "0001", "3 2 1") is None  # theirs already counted
    assert await texts.handle_text(session, "9999", "1 2 3") is None
    assert await texts.handle_text(session, "0003", "leave game") == texts.LEFT_REPLY
    assert session.game.players == ["Ana", "Ben"] and "Cy" not in session.phones


async def test_someone_waiting_for_the_next_game(session):
    await session.join("Dee", "+15550000004")
    assert await texts.handle_text(session, "0004", "1 2 3") == "You're in from the next game."


async def test_the_shared_poller_signs_people_up_then_reads_their_picks(tmp_path):
    session = GameSession(KissMarryKill())
    messenger, roster = AsyncMock(), {"Ana": PHONES["Ana"]}

    async def arrive(*inbound):
        messenger.new_inbound.return_value = [
            Inbound(str(i), last4, text, "") for i, (last4, text) in enumerate(inbound)]
        await poll_once(session, messenger, roster, tmp_path / "players.json",
                        texts.handle_text)
    await arrive(("0001", "hi"), ("0002", "Ben 555 000 0002"))
    assert session.game.players == ["Ana", "Ben"]
    await session.run(lambda g: g.start_game([ONE]))
    await arrive(("0001", "1 2 3"), ("0002", "2 1 3"))
    assert session.game.phase is Phase.ROASTS and messenger.react.await_count == 2


async def test_the_options_go_to_whoever_still_has_to_pick(session):
    messenger = AsyncMock()
    session.game.record_picks("Ana", picks(ONE))
    messenger.send_card.side_effect = [ChertError(500, "x", "x"), None]
    await texts.send_options(session, messenger)
    sent = {c.args[0] for c in messenger.send_card.await_args_list}
    assert sent == {PHONES["Ben"], PHONES["Cy"]}


async def test_a_failed_card_or_recap_never_stops_the_game():
    t = Table()
    t.messenger.send_card.side_effect = RuntimeError("broken")
    assert (await t.run()).pairs


LONG = Trio("Campus", ("The friend with a van", "The library sleeper", "The deadline denier"))


@pytest.mark.parametrize("trio", [ONE, TWO, LONG])
async def test_the_options_card_draws_and_its_text_says_the_same(trio):
    assert Image.open(io.BytesIO(texts.options_card(trio))).width == 900
    text = texts.options_text(trio)
    assert all(f"{n}. {o}" in text for n, o in enumerate(trio.options, 1))
    assert texts.TITLE in text and texts.HINT in text


@pytest.mark.parametrize("result", [
    finished(["123", "123"], names=("Ana", "Ben")), finished(["123", "231", "312"]),
    finished(["123", "213", "321"]), finished(
        ["123", "123", "123", "321"], names=("Maximiliano Alejandr", "Bartholomew Jones II",
                                             "Wilhelmina", "Ana-Sofia")),
    finished(["123", "231"], names=("Ana", "Ben"))])
async def test_the_recap_and_the_last_card_draw_for_every_ending(result):
    assert Image.open(io.BytesIO(texts.recap_card(result))).width == 900
    text = texts.recap_text(result)
    assert script.caption(result) in text and script.subtitle(result) in text
    assert all(value in text for value in result.favorites.values())
    image = kmk.card_image(result, visualizer.CORNER_ROOM)
    assert image.size == (visualizer.WIDTH, visualizer.HEIGHT)


# ---- the tile ---------------------------------------------------------------------------------


async def test_the_tile_follows_a_whole_call():
    t = Table(answers={"Cy": "3 1 2"})
    director, scenes = kmk.KissMarryKillDirector(t.game), []
    for name in ("say", "effect", "receive"):
        inner = getattr(t.call, name)

        async def spy(*args, inner=inner):
            scenes.append((args, director.scene()))
            return await inner(*args)
        setattr(t.call, name, spy)
    t.call = director.watch(t.call)
    result = await t.run()
    seen = {args[0]: scene for args, scene in scenes if len(args) == 1}
    options = seen[script.options(ONE)]
    assert options.clues == (("1", "Shrek"), ("2", "Batman"), ("3", "Dracula"))
    told = seen["Ana and Ben would kiss Shrek, marry Batman and kill Dracula."]
    assert told.title == "Ana & Ben" and told.clues[0] == ("Kiss", "Shrek")
    assert seen[script.greeting()].icon == "phone"
    assert seen["drumroll"].hold and seen[script.result_answer(result)].icon == "exclamation"
    assert seen[script.result_rest(result)].hop
    turns = [scene for args, scene in scenes if args[1:2] == ("explanation",)]
    assert turns and all(scene.label == "Defend it" and scene.name for scene in turns)
    # No scene names what someone picked before it is read out.
    painter = visualizer.Painter()
    for _, scene in scenes:
        card = ((scene.name, scene.label) if scene.name else
                (scene.clues, scene.title) if scene.clues else None)
        painter.picture(visualizer.Mascot(480, 270), scene=scene, card=card, tuck=1.0)


async def test_while_picking_the_tile_counts_and_never_tells_who_or_what():
    game = table("Ana", "Ben", "Cy")
    director = kmk.KissMarryKillDirector(game)
    before = director.scene()
    game.record_picks("Ana", picks(ONE, "321"))
    after = director.scene()
    assert after.title == "1 of 3 picked" and after.clues == before.clues and not after.name


async def test_the_last_card_is_shown_without_an_impostor(monkeypatch):
    held = []

    class Stage:
        async def hold_card(self, image, seconds, scene):
            held.append(scene)
    monkeypatch.setattr(visualizer, "stage_of", lambda room: Stage())
    await kmk.show_card(object(), finished(["123", "123", "231"]))
    await kmk.show_card(object(), finished(["123", "231", "312"]))
    assert [scene.hop for scene in held] == [True, False]


# ---- the worker ----------------------------------------------------------------------------------


@pytest.mark.parametrize("name, kind", [
    ("kmk", "kiss marry kill"), ("Kiss, Marry, Kill", "kiss marry kill"),
    ("impostor", "impostor"), ("chess", "impostor")])
async def test_choosing_the_game(name, kind):
    assert host_agent.chosen_game(name) == kind


async def test_each_game_has_its_own_mascot():
    assert mascots.pick("kiss marry kill").name == "Smooch"
    assert mascots.pick("impostor").name == "Mellow"


async def test_a_saved_game_of_the_other_kind_is_not_resumed(tmp_path):
    store = tmp_path / "game.json"
    await GameSession(table("Ana", "Ben"), store=store).run(lambda g: None)
    kind = "kiss marry kill"
    assert host_agent.open_session(store, kind=kind).game.round == 1
    fresh = host_agent.open_session(store)
    assert type(fresh.game) is Game and fresh.game.players == []
    await fresh.run(lambda g: g.add_player("Ana"))
    assert host_agent.open_session(store, kind=kind).game.players == []


async def test_the_helpers_work_without_claude_or_texts(tmp_path, monkeypatch):
    monkeypatch.setenv("KMK_HISTORY", str(tmp_path / "prompts.json"))
    monkeypatch.setenv("KMK_PACK", "wildcard")
    game = table("Ana", "Ben")
    kit = host_agent.kiss_marry_kill(GameSession(game), None, None, random.Random(1))
    assert {trio.pack for trio in kit["deal"](3)} == {"Wildcard"}
    assert (tmp_path / "prompts.json").exists()
    assert kit["options"] is None and kit["recap"] is None and kit["by_text"] is False
    play_round(game, "123", "321")
    assert len(await kit["roasts"](game)) == 2


async def test_the_worker_runs_kiss_marry_kill(monkeypatch, tmp_path):
    from tests.test_host_agent import FakeAgentSession, FakeJob

    for name in ("PLAYERS_FILE", "GAME_STORE", "ANTHROPIC_API_KEY", "KMK_PACK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KMK_HISTORY", str(tmp_path / "prompts.json"))
    monkeypatch.setattr(host_agent, "GAME", "kmk")
    monkeypatch.setattr(host_agent, "MASCOT", None)
    monkeypatch.setattr(host_agent, "host_stt", lambda: None)
    monkeypatch.setattr(host_agent, "host_tts", lambda: None)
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
    names = iter(["Ana", "Ben"])

    async def receive(self, player, kind, source):
        return {"count": "two", "name": next(names) if kind == "name" else "",
                "confirmation": "yes", "picks": "1 2 3", "explanation": "Love.",
                "again": "no"}[kind]
    monkeypatch.setattr("facetime.turns.TurnCall.receive", receive)
    job = FakeJob([])
    await asyncio.wait_for(host_agent.run_call(job), 10)
    assert tile.await_args.args[2].name == "Smooch"
    assert "9 out of 9!" in said and job.events[-1] == "shutdown"


async def test_the_game_is_in_the_package_that_gets_installed():
    assert '"game.kmk"' in (Path(__file__).parent.parent / "pyproject.toml").read_text()
