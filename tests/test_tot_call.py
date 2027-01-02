"""This or That on the call and by text (CHE-63)."""
import asyncio
import io
import random
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from app.session import GameSession
from facetime import host_agent, mascots, this_or_that as tot, visualizer
from facetime.voice import VoiceCall
from game import script as shared
from game.this_or_that import ROUNDS, Phase, Prompt, ThisOrThat, script
from game.this_or_that.machine import sides
from imessage import this_or_that as texts
from imessage.client import ChertError, Inbound
from imessage.play import ACK, LEFT_REPLY, poll_once
from tests.test_tot_game import DEBATE, MILK, PIZZA, answer, finished, table

pytestmark = pytest.mark.asyncio
EIGHT = ("Ana", "Ben", "Cy", "Dee", "Eli", "Fay", "Gus", "Hal")
PHONES = {name: f"+1555000000{n}" for n, name in enumerate(EIGHT, 1)}
DECK = [Prompt(f"This {n}", f"That {n}", "Food") for n in range(1, ROUNDS + 1)]


def deal(rounds):
    return list(DECK[:rounds])


class Table:
    """A call. `answers[player]` is what they shout when called (None: nothing; a function of
    the table for anything cleverer), `spoken[kind]` what is said to other questions, and
    time passes only while the host waits."""

    def __init__(self, names=("Ana", "Ben", "Cy"), answers=None, spoken=None, game=None):
        self.session = GameSession(game or ThisOrThat())
        self.names, self.answers = names, answers or {}
        self.spoken = {"again": "we're done", **(spoken or {})}
        self.said, self.effects, self.asked, self.now = [], [], [], 0.0
        self.messenger = AsyncMock()
        self.call = SimpleNamespace(say=self.say, effect=self.effect, receive=self.receive)

    @property
    def game(self):
        return self.session.game

    async def say(self, line):
        self.said.append(line)
        self.now += len(line.split()) / 2.6
        if line == script.greeting():
            for name in self.names:
                await self.session.join(name, PHONES[name])
        await asyncio.sleep(0)

    async def effect(self, name):
        self.effects.append(name)
        self.now += 1

    async def receive(self, player, kind, source):
        self.asked.append((player, kind))
        if kind == "choice":
            answer = self.answers.get(player, "1")
            if callable(answer):
                answer = answer(self)
            if not answer:
                await asyncio.Event().wait()  # silence: the host gives up on the turn
            self.now += 1
            return answer
        answer = self.spoken.get(kind)
        self.now += 10 if answer is None else 3
        return answer(player) if callable(answer) else answer

    async def sleep(self, seconds):
        self.now += seconds
        await asyncio.sleep(0)

    async def run(self, **options):
        options = {"deal": deal, "checkin": True, "by_text": True, "call_limit": 900,
                   "recap": lambda: texts.send_recap(self.session, self.messenger), **options}
        return await asyncio.wait_for(tot.host_session(
            self.game, self.call, act=self.session.run, sleep=self.sleep, rng=random.Random(0),
            clock=lambda: self.now, **options), 10)


# ---- a whole call --------------------------------------------------------------------


async def test_a_call_from_hello_to_goodbye():
    t = Table(answers={"Cy": "2"})
    result = await t.run()
    assert t.game.phase is Phase.ENDED and len(result.rounds) == ROUNDS
    assert t.said[0] == script.greeting() and script.RULES in t.said
    assert script.pack_intro("Food") in t.said
    asked = [script.ask(p, n, ROUNDS) for n, p in enumerate(DECK, 1)]
    assert [line for line in t.said if line in asked] == asked
    assert sum(line.startswith("The order is ") for line in t.said) == 1  # the first only
    split = script.split(DECK[0], {"This 1": ["Ana", "Ben"], "That 1": ["Cy"]}, 3)
    assert sum("Defend yourself" in line for line in t.said) == ROUNDS
    assert split.endswith("Defend yourself.") and t.said.count(script.moving_on()) == ROUNDS
    order = [t.said.index(line) for line in (
        script.result_start(result), "Ana and Ben!", script.result_rest(result), script.goodbye())]
    assert order == sorted(order)
    assert result.lone_wolf == "Cy" and "lone wolf: Cy" in script.result_rest(result)
    assert [kind for _, kind in t.asked] == ["choice"] * 3 * ROUNDS + ["again"]
    assert t.effects.count("votes_done") == ROUNDS and t.effects[-1] == "bye"
    assert t.messenger.send_card.await_count == 3  # only the recap: picks are shouted


async def test_the_host_never_says_who_picked_what_before_everyone_is_in():
    t = Table(answers={"Cy": "2"})
    await t.run(deal=lambda _: [PIZZA])
    asked = t.said.index(script.ask(PIZZA, 1, 1))
    told = next(i for i, line in enumerate(t.said) if "Defend yourself" in line)
    calls = {script.order_is(t.game.order), "Ana?", "Ben?", "Cy?"}
    between = [line for line in t.said[asked:told] if line not in calls]
    assert between == [script.ask(PIZZA, 1, 1)]  # only names being called, never a pick


async def test_unanimous_prompts_move_straight_on():
    t = Table()
    await t.run(deal=lambda _: [PIZZA])
    assert "Unanimous! Everyone's with Pizza." in t.said and script.moving_on() not in t.said


async def test_someone_silent_gets_one_more_try_then_is_left_out():
    t = Table(answers={"Cy": None})
    result = await t.run(deal=lambda _: [PIZZA], call_limit=None)
    assert t.asked.count(("Cy", "choice")) == 2
    assert script.ask_again("Cy", PIZZA) == "Pizza or Tacos, Cy?"
    assert t.said.count(script.ask_again("Cy", PIZZA)) == 1
    assert sorted(result.rounds[0]["answers"]) == ["Ana", "Ben"]
    assert "You both picked Pizza. Cute." not in t.said  # three were asked


async def test_the_second_try_counts():
    again = lambda t: "tacos" if t.said[-1].startswith("Pizza or Tacos,") else None
    result = await Table(answers={"Cy": again}).run(deal=lambda _: [PIZZA])
    assert result.rounds[0]["answers"]["Cy"] == "Tacos"


async def test_chatter_on_a_turn_records_nothing():
    result = await Table(answers={"Cy": "lol what"}).run(deal=lambda _: [PIZZA])
    assert "Cy" not in result.rounds[0]["answers"]


async def test_a_text_on_your_turn_counts_and_the_host_moves_on():
    session_text = []

    def texting(t):
        session_text.append(asyncio.ensure_future(
            texts.handle_text(t.session, PHONES["Cy"][-4:], "tacos")))
    t = Table(answers={"Cy": texting})
    result = await t.run(deal=lambda _: [PIZZA])
    assert result.rounds[0]["answers"]["Cy"] == "Tacos" and t.asked.count(("Cy", "choice")) == 1


async def test_players_are_called_in_the_announced_order_which_moves_on_each_prompt():
    t = Table(names=("Ana", "Ben", "Cy"))
    await t.run(deal=lambda _: [PIZZA, DEBATE, MILK])
    order = t.game.order
    assert script.order_is(order) in t.said
    called = [player for player, kind in t.asked if kind == "choice"]
    assert called == order + order[1:] + order[:1] + order[2:] + order[:2]
    assert "Ana?" in t.said


async def test_eight_players_play_a_whole_game():
    t = Table(names=EIGHT, answers={"Hal": "2", "Gus": "2", "Fay": "2"})
    result = await t.run()
    assert len(result.rounds) == ROUNDS and all(len(r["answers"]) == 8 for r in result.rounds)
    assert "5 for This 1, 3 for That 1." in t.said and t.now < 900


async def test_a_group_that_never_answers_still_gets_a_goodbye_and_no_recap():
    t = Table(answers=dict.fromkeys(PHONES))
    result = await t.run()
    assert not result.pairs and script.nothing_to_tell() in t.said
    assert "recap" not in t.said[-1] and t.messenger.send_card.await_count == 0


async def test_play_again_takes_the_next_pack_without_the_rules():
    again = iter(["play again", "no"])
    packs = iter(["Food", "Dating"])

    def two_packs(rounds):
        pack = next(packs)
        return [Prompt(p.this, p.that, pack) for p in DECK[:rounds]]
    t = Table(names=("Ana", "Ben"), spoken={"again": lambda _: next(again)})
    result = await t.run(deal=two_packs, call_limit=None)
    assert result.game_number == 2 and result.pack == "Dating"
    assert t.said.count(script.RULES) == 1 and script.next_game(2, "Dating") in t.said


async def test_veterans_skip_the_rules():
    t = Table()
    await t.run(veterans=("Ana", "Ben", "Cy"), deal=lambda _: [PIZZA])
    assert script.RULES not in t.said and script.rules_known() in t.said


async def test_too_few_players_at_the_start():
    t = Table(names=("Ana",))
    assert await t.run() is None
    assert shared.too_few_checked_in(1, 2) in t.said and t.game.phase is Phase.ENDED


async def test_a_duo_that_loses_one_wraps_up():
    def leave(t):
        if t.game.round != 2:
            return "1"
        asyncio.ensure_future(texts.handle_text(t.session, PHONES["Ben"][-4:], "LEAVE GAME"))
        return None
    t = Table(names=("Ana", "Ben"), answers={"Ben": leave})
    result = await t.run()
    assert result.stopped and script.stopped() in t.said
    assert "1 out of 1!" in t.said and len(result.rounds) == 1


async def test_a_rehearsal_needs_no_texts():
    names = iter(["I'm Ana", "Ben"])
    t = Table(answers={"Ana": "the first one", "Ben": "two"},
              spoken={"count": "two", "name": lambda _: next(names), "confirmation": "yes"})
    result = await t.run(checkin=False, by_text=False, recap=None, call_limit=None)
    assert sorted(t.game.players) == ["Ana", "Ben"] and result.pairs[0]["matches"] == 0
    assert sum(kind == "choice" for _, kind in t.asked) == 2 * ROUNDS
    assert "recap" not in t.said[-1] and "text" not in " ".join(t.said).lower().replace("next", "")


# ---- time ------------------------------------------------------------------------------


async def test_a_game_gets_only_the_prompts_that_fit():
    assert tot.rounds_that_fit(None, 4) == ROUNDS
    assert tot.rounds_that_fit(800, 8) == ROUNDS  # a first game, after a slow check-in
    assert [tot.rounds_that_fit(left) for left in (300, 200, 100, 0)] == [5, 2, 0, 0]
    assert tot.rounds_that_fit(300, 8) == 2


@pytest.mark.parametrize("names", [("Ana", "Ben"), EIGHT])
async def test_even_the_slowest_games_end_before_chert_ends_the_call(names):
    """Somebody never texts, everyone argues every time, and they always want another."""
    t = Table(names=names, answers={names[-1]: None}, spoken={"again": "play again"})
    await t.run()
    assert t.now < 900 and t.game.phase is Phase.ENDED
    assert t.said[-1].startswith(("That's a wrap", shared.call_back(False)[:12]))


# ---- a restarted host -------------------------------------------------------------------


@pytest.mark.parametrize("saved", ["answers", "answered", "result"])
async def test_a_restarted_host_goes_on_where_it_was(saved, tmp_path):
    session = GameSession(table("Ana", "Ben"), store=tmp_path / "game.json")
    session.phones = {name: PHONES[name] for name in ("Ana", "Ben")}
    if saved != "answers":
        answer(session.game, "1", "2")
    if saved == "result":
        for _ in range(2):
            session.game.next_round()
            answer(session.game, "1", "1")
        session.game.next_round()
    await session.run(lambda g: None)
    t = Table()
    t.session = GameSession.load(tmp_path / "game.json")
    assert isinstance(t.game, ThisOrThat) and t.session.phones == session.phones
    result = await t.run()
    assert len(result.rounds) == 3 and script.greeting() not in t.said
    assert t.said[0] == (script.back_for_result() if saved == "result" else script.back_mid_round())
    asked = sum(line in [script.ask(p, n, 3) for n, p in enumerate(t.game.deck, 1)]
                for line in t.said)
    assert asked == {"answers": 3, "answered": 2, "result": 0}[saved]


# ---- texts ---------------------------------------------------------------------------------


@pytest.fixture
def session():
    session = GameSession(table("Ana", "Ben", "Cy"))
    session.phones = dict(PHONES)
    return session


async def test_an_answer_by_text_gets_a_thumbs_up(session):
    assert await texts.handle_text(session, "0001", "tacos") == ACK
    assert session.game.answers["Ana"] == "Tacos"
    assert await texts.handle_text(session, "0001", "1") == ACK  # changed her mind
    assert session.game.answers["Ana"] == "Pizza"


async def test_an_unclear_text_is_answered_with_how_to_do_it(session):
    assert await texts.handle_text(session, "0001", "both??") == texts.unclear_text(PIZZA)
    assert session.game.answers == {}
    await texts.handle_text(session, "0001", "1")
    assert await texts.handle_text(session, "0001", "lol") is None  # just chatting


async def test_late_strangers_and_leavers(session):
    assert await texts.handle_text(session, "9999", "1") is None
    session.game.record_answer("Ben", "Pizza")
    session.game.close_answers()
    assert await texts.handle_text(session, "0001", "2") == texts.TOO_LATE
    assert await texts.handle_text(session, "0002", "2") is None  # already counted
    assert await texts.handle_text(session, "0003", "LEAVE GAME") == LEFT_REPLY
    assert "Cy" not in session.game.players


async def test_someone_waiting_for_the_next_game(session):
    session.game.remove_player("Cy")
    await session.join("Cy", PHONES["Cy"])
    assert await texts.handle_text(session, "0003", "1") == "You're in from the next game."


async def test_the_shared_poller_signs_people_up_then_reads_their_answers(tmp_path):
    session = GameSession(table("Ana", "Ben"))
    session.phones = {"Ana": PHONES["Ana"], "Ben": PHONES["Ben"]}
    messenger = AsyncMock()
    messenger.new_inbound.return_value = [
        Inbound(id="m1", sender_last4="0001", text="tacos", created_at="2027-01-01T00:00:00Z")]
    await poll_once(session, messenger, {}, tmp_path / "players.json", texts.handle_text)
    assert session.game.answers == {"Ana": "Tacos"}


@pytest.mark.parametrize("on_tile, name", [(None, "Dewey"), ("shrimp", "Scampi")])
async def test_the_cards_have_whoever_is_on_the_tile(session, on_tile, name, monkeypatch):
    seen = []
    for kind in ("result_card",):
        monkeypatch.setattr(texts.cards, kind,
                            lambda *_, who, kind=kind, **__: seen.append((kind, who.name)) or b"card")
    session.mascot = on_tile
    for _ in range(3):
        answer(session.game, "1", "1", "2")
        session.game.next_round()
    await texts.send_recap(session, AsyncMock())
    assert set(seen) == {("result_card", name)}


async def test_a_failed_card_or_recap_never_stops_the_game():
    t = Table()
    t.messenger.send_card.side_effect = RuntimeError("broken")
    assert (await t.run(deal=lambda _: [PIZZA])).pairs


LONG = Prompt("Breakfast for dinner", "Dinner for breakfast")


@pytest.mark.parametrize("result", [
    finished(("1", "1"), ("2", "1"), ("1", "1"), names=("Ana", "Ben")),
    finished(("1", "1", "2"), ("2", "2", "1"), ("1", "1", "1")),
    finished(("1", "2", "1"), ("2", "1", "1"), ("1", "1", "2")),
    finished((None, None, None), (None, None, None), (None, None, None)),
    finished(("1", "1", "2", "2"), ("2", "1", "1", "1"), ("1", "2", "1", "1"),
             names=("Maximiliano Alejandr", "Bartholomew Jones II", "Wilhelmina", "Ana-Sofia"))])
async def test_the_recap_and_the_last_card_draw_for_every_ending(result):
    assert Image.open(io.BytesIO(texts.recap_card(result))).width == 900
    text = texts.recap_text(result)
    assert script.caption(result) in text and script.subtitle(result) in text
    for label, value in script.facts(result):
        assert f"{label}: {value}" in text
    for done in result.rounds:  # everyone's answer
        for name in done["answers"]:
            assert name in text
    image = tot.card_image(result, visualizer.CORNER_ROOM)
    assert image.size == (visualizer.WIDTH, visualizer.HEIGHT)


# ---- the tile ---------------------------------------------------------------------------------


async def test_the_tile_follows_a_whole_call():
    t = Table(answers={"Cy": "2"})
    director, scenes = tot.ThisOrThatDirector(t.game), []
    for name in ("say", "effect", "receive"):
        inner = getattr(t.call, name)

        async def spy(*args, inner=inner):
            scenes.append((args, director.scene()))
            return await inner(*args)
        setattr(t.call, name, spy)
    t.call = director.watch(t.call)
    result = await t.run(deal=lambda _: [PIZZA, DEBATE])
    seen = {args[0]: scene for args, scene in scenes if len(args) == 1}
    assert seen[script.ask(PIZZA, 1, 2)].clues == (("1", "Pizza"), ("2", "Tacos"))
    assert seen[script.greeting()].icon == "phone"
    told = next(line for line in seen if "Defend yourself" in str(line))
    assert seen[told].face == "surprised"
    assert seen["drumroll"].hold and seen[script.result_answer(result)].icon == "exclamation"
    assert seen[script.result_rest(result)].hop
    painter = visualizer.Painter()
    for _, scene in scenes:
        card = ((scene.name, scene.label) if scene.name else
                (scene.clues, scene.title) if scene.clues else None)
        painter.picture(visualizer.Mascot(480, 270), scene=scene, card=card, tuck=1.0)


async def test_while_answering_the_tile_counts_and_never_tells_who_or_what():
    game = table("Ana", "Ben", "Cy")
    director = tot.ThisOrThatDirector(game)
    before = director.scene()
    game.record_answer("Ana", "Tacos")
    after = director.scene()
    assert after.dots == (1, 3) and after.clues == before.clues and not after.title


@pytest.mark.parametrize("prompt", [PIZZA, DEBATE, LONG])
async def test_the_board_draws(prompt):
    game = table("Ana", "Ben", deck=(prompt,))
    assert visualizer.clue_board(tot.board(game)).size == (visualizer.HEIGHT, visualizer.HEIGHT)


async def test_the_last_card_is_shown(monkeypatch):
    held = []

    class Stage:
        who = mascots.pick("this or that")

        async def hold_card(self, image, seconds, scene):
            held.append(scene)
    monkeypatch.setattr(visualizer, "stage_of", lambda room: Stage())
    await tot.show_card(object(), finished(("1", "1", "2"), ("2", "2", "1"), ("1", "1", "1")))
    await tot.show_card(object(), finished(("1", "2"), ("2", "1"), ("1", "2"), names=("Ana", "Ben")))
    assert [scene.hop for scene in held] == [True, False]


# ---- the worker ----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["tot", "This or That", "this-or-that", "THISORTHAT"])
async def test_choosing_the_game(name):
    assert host_agent.chosen_game(name) == "this or that"


async def test_dewey_hosts_it():
    assert mascots.pick("this or that").name == "Dewey"


async def test_a_saved_game_of_another_kind_is_not_resumed(tmp_path):
    store = tmp_path / "game.json"
    await GameSession(table("Ana", "Ben"), store=store).run(lambda g: None)
    assert host_agent.open_session(store, kind="this or that").game.round == 1
    assert host_agent.open_session(store, kind="kiss marry kill").game.players == []


async def test_the_helpers_work_without_texts(tmp_path, monkeypatch):
    monkeypatch.setenv("TOT_HISTORY", str(tmp_path / "prompts.json"))
    monkeypatch.setenv("TOT_PACK", "hot takes")
    kit = host_agent.this_or_that(GameSession(table("Ana", "Ben")), None, random.Random(1))
    assert {p.pack for p in kit["deal"](4)} == {"Hot Takes"}
    assert (tmp_path / "prompts.json").exists()
    assert kit["recap"] is None and kit["by_text"] is False


async def test_the_worker_runs_this_or_that(monkeypatch, tmp_path):
    from tests.test_host_agent import FakeAgentSession, FakeJob

    for name in ("PLAYERS_FILE", "GAME_STORE", "ANTHROPIC_API_KEY", "TOT_PACK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TOT_HISTORY", str(tmp_path / "prompts.json"))
    monkeypatch.setattr(host_agent, "GAME", "tot")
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
    names = iter(["Ana", "Ben"])

    async def receive(self, player, kind, source):
        return {"count": "two", "name": next(names) if kind == "name" else "",
                "confirmation": "yes", "choice": "one", "again": "no"}[kind]
    monkeypatch.setattr("facetime.turns.TurnCall.receive", receive)
    job = FakeJob([])
    await asyncio.wait_for(host_agent.run_call(job), 10)
    assert tile.await_args.args[2].name == "Dewey" and voices == ["Dewey"]
    assert f"{ROUNDS} out of {ROUNDS}!" in said and job.events[-1] == "shutdown"


async def test_the_game_and_its_prompts_are_in_the_package_that_gets_installed():
    text = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    assert '"game.this_or_that", ' in text and '"game.this_or_that" = ["packs.json"]' in text


# ---- catching a shout -------------------------------------------------------------------------


class Speech:
    """A voice session: `state` is voice activity, `hear` speech-to-text."""

    def __init__(self):
        self.handlers = {}

    def on(self, name, handler):
        self.handlers[name] = handler

    def off(self, name, handler):
        pass

    def say(self, text, **_):
        return SimpleNamespace(wait_for_playout=AsyncMock())

    def state(self, new, old):
        self.handlers["user_state_changed"](SimpleNamespace(new_state=new, old_state=old))

    def hear(self, text, final=False):
        self.handlers["user_input_transcribed"](
            SimpleNamespace(transcript=text, is_final=final))


async def turn(voice, player, prompt=None):
    await voice.call.say(prompt or f"{player}?")
    waiting = asyncio.ensure_future(voice.call.receive(player, "choice", "voice"))
    await asyncio.sleep(0)
    return waiting


def shouting():
    speech = Speech()
    return speech, VoiceCall(speech, accepts={"choice": host_agent.picks(table("Ana", "Ben"))})


async def test_a_pick_is_caught_while_it_is_still_being_said():
    speech, voice = shouting()
    waiting = await turn(voice, "Ana")
    speech.state("speaking", "listening")
    speech.hear("um")
    assert not waiting.done()
    speech.hear("um tacos")
    await asyncio.sleep(0)
    assert waiting.done() and waiting.result() == "um tacos"


async def test_the_rest_of_one_shout_never_answers_the_next_turn():
    speech, voice = shouting()
    first = await turn(voice, "Ana")
    speech.state("speaking", "listening")
    speech.hear("tacos")
    assert await first == "tacos"
    speech.state("listening", "speaking")
    second = await turn(voice, "Ben")
    speech.hear("Tacos.", final=True)  # Ana's, arriving late
    await asyncio.sleep(0)
    assert not second.done()
    speech.state("speaking", "listening")
    speech.hear("tacos", final=True)  # Ben agrees
    assert await second == "tacos"


async def test_two_players_in_one_piece_of_speech_are_taken_in_turn():
    speech, voice = shouting()
    first = await turn(voice, "Ana")
    speech.state("speaking", "listening")
    speech.hear("tacos")
    await first
    second = await turn(voice, "Ben")
    speech.state("listening", "speaking")
    speech.state("speaking", "listening")
    speech.hear("tacos pizza")
    assert await second == "pizza"


async def test_an_echo_of_the_second_try_is_not_a_pick():
    speech, voice = shouting()
    await voice.call.say("x")
    speech.state("speaking", "listening")
    waiting = await turn(voice, "Ana", "Pizza or Tacos, Ana?")
    speech.hear("Ana", final=True)
    await asyncio.sleep(0)
    assert not waiting.done()
    waiting.cancel()


async def test_a_game_without_eager_turns_still_waits_for_the_final_words():
    speech = Speech()
    voice = VoiceCall(speech, settle=0)
    waiting = await turn(voice, "Ana")
    speech.state("speaking", "listening")
    speech.hear("tacos")
    await asyncio.sleep(0.01)
    assert not waiting.done()
    speech.hear("tacos", final=True)
    speech.state("listening", "speaking")
    assert await waiting == "tacos"
