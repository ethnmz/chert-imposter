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
from game.kmk import ACTIONS, ROUNDS, KissMarryKill, Phase, Trio, celebs, script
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
        if line in (script.how_to_answer(1), script.how_to_answer(2)) and self.messenger.send_card.side_effect is None:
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
    assert "one at a time" not in " ".join(t.said)  # talking over each other is the game
    shown = [script.reveal(trio, index) for trio in DECK for index in range(3)]
    assert [line for line in t.said if line in shown] == shown
    assert t.said.count(script.everyone_in()) == ROUNDS
    assert [kind for _, kind in t.asked] == ["again"]  # nobody is put on the spot
    order = [t.said.index(line) for line in (
        script.result_start(result), "Ana and Ben!", script.result_rest(result),
        script.goodbye())]
    assert order == sorted(order)
    assert t.effects.count("clue_in") == 2 * ROUNDS  # the last one gets "votes_done"
    assert t.effects.count("votes_done") == ROUNDS and t.effects[-1] == "bye"
    assert t.messenger.send_card.await_count == 3 * ROUNDS + 3  # the options, then the recap


async def test_the_host_never_says_what_anyone_picked_before_the_ending():
    t = Table(answers={"Cy": "3 1 2"})
    result = await t.run()
    before = t.said[t.said.index(script.RULES) + 1:t.said.index(script.result_start(result))]
    assert not any(name in line for line in before for name in t.names)


async def test_the_host_stays_quiet_while_the_group_talks():
    """Everyone takes a minute over it, and nobody is rushed."""
    began = {}

    def slowly(t):
        began.setdefault(t.game.round, t.now)
        return "1 2 3" if t.now > began[t.game.round] + 60 else None
    t = Table(answers=dict.fromkeys(PHONES, slowly))
    result = await t.run()
    assert all(len(done["picks"]) == 3 for done in result.rounds)
    assert not any(line.startswith(("No rush", "Last call")) for line in t.said)


@pytest.mark.parametrize("names, after", [(("Ana", "Ben"), 30), (("Ana", "Ben", "Cy"), 90)])
async def test_one_reminder_then_a_last_call_then_on_without_them(names, after):
    """`after`: sooner if everyone is waiting for one person."""
    t = Table(names=names, answers=dict.fromkeys(names[1:]))
    times = {}
    say = t.say

    async def timed(line):
        times.setdefault(line, t.now)
        await say(line)
    t.call.say = timed
    missing = list(names[1:])
    result = await t.run(deal=lambda _: [ONE], call_limit=None)
    asked = times[script.how_to_answer(1)]
    assert after <= times[script.still_waiting(missing)] - asked < after + 15
    assert times[script.last_call(missing)] - asked > kmk.LONGEST_TALK - 30
    assert t.said.count(script.still_waiting(missing)) == 1
    assert t.said.count(script.last_call(missing)) == 1
    assert script.no_picks(missing) in t.said and list(result.rounds[0]["picks"]) == ["Ana"]


async def test_picks_that_come_after_the_last_call_still_count():
    t = Table(names=("Ana", "Ben"), answers={
        "Ben": lambda t: "2 1 3" if t.said[-1].startswith("Last call") else None})
    result = await t.run(deal=lambda _: [ONE])
    assert result.rounds[0]["picks"]["Ben"] == picks(ONE, "213")
    assert script.everyone_in() in t.said


async def test_a_half_answer_in_a_rehearsal_is_finished_with_one_more_question():
    game, call = table("Ana", "Ben"), AsyncMock()
    session = GameSession(game)
    call.receive.side_effect = ["I'd kiss Batman", "Shrek"]
    await kmk.ask_aloud(game, call, "Ben", session.run)
    assert game.picks["Ben"] == picks(ONE, "213")
    assert call.say.await_args.args[0] == "Got it, kiss Batman. Ben, who do you marry?"


async def test_silence_in_a_rehearsal_skips_the_player():
    game, call = table("Ana", "Ben"), AsyncMock()
    call.receive.return_value = None
    await kmk.ask_aloud(game, call, "Ben", GameSession(game).run)
    assert game.pending == ["Ana", "Ben"] and call.say.await_count == 1


async def test_a_group_that_never_answers_still_gets_a_goodbye_and_no_recap():
    t = Table(answers=dict.fromkeys(PHONES))
    result = await t.run()
    assert t.said.count(script.nobody_picked()) == ROUNDS and not result.pairs
    assert script.nothing_to_tell() in t.said and "recap" not in t.said[-1]
    assert t.messenger.send_card.await_count == 3 * ROUNDS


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
    def leave(t):
        return "LEAVE GAME" if t.game.round == 2 else "1 2 3"
    t = Table(names=("Ana", "Ben"), answers={"Ben": leave})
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
    assert kmk.rounds_that_fit(700) == ROUNDS  # a first game, after a slow check-in
    assert [kmk.rounds_that_fit(left) for left in (300, 200, 100, 0)] == [2, 1, 0, 0]
    assert kmk.rounds_that_fit(300, asked=4) == 1


async def test_talking_gets_all_the_time_the_call_has():
    assert kmk.talk_seconds(None, 3) == kmk.LONGEST_TALK
    assert 180 < kmk.talk_seconds(800, 3) < kmk.talk_seconds(800, 2) == kmk.LONGEST_TALK
    assert kmk.talk_seconds(100, 3) == kmk.SHORTEST_TALK


@pytest.mark.parametrize("names", [("Ana", "Ben"), ("Ana", "Ben", "Cy")])
async def test_even_the_slowest_games_end_before_chert_ends_the_call(names):
    """Somebody never texts, and they always want another."""
    t = Table(names=names, answers={names[-1]: None}, spoken={"again": "play again"})
    await t.run()
    assert t.now < 900 and t.game.phase is Phase.ENDED
    assert t.said[-1].startswith(("That's a wrap", shared.call_back(False)[:12]))


# ---- a restarted host -------------------------------------------------------------------


@pytest.mark.parametrize("saved", ["picks", "picked", "result"])
async def test_a_restarted_host_goes_on_where_it_was(saved, tmp_path):
    session = GameSession(table("Ana", "Ben"), store=tmp_path / "game.json")
    session.phones = {name: PHONES[name] for name in ("Ana", "Ben")}
    if saved != "picks":
        play_round(session.game, "123", "213")
    if saved == "result":
        for _ in range(2):
            session.game.next_round()
            play_round(session.game, "123", "123")
        session.game.next_round()
    await session.run(lambda g: None)
    t = Table()
    t.session = GameSession.load(tmp_path / "game.json")
    assert isinstance(t.game, KissMarryKill) and t.session.phones == session.phones
    result = await t.run()
    assert len(result.rounds) == ROUNDS and script.greeting() not in t.said
    assert t.said[0] == (script.back_for_result() if saved == "result" else script.back_mid_round())
    shown = t.said.count(script.everyone_in())
    assert shown == {"picks": 3, "picked": 2, "result": 0}[saved]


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
    assert session.game.phase is Phase.PICKED and messenger.react.await_count == 2


async def test_the_options_go_to_whoever_still_has_to_pick(session):
    messenger = AsyncMock()
    session.game.record_picks("Ana", picks(ONE))
    messenger.send_card.side_effect = [ChertError(500, "x", "x"), None]
    await texts.send_options(session, messenger)
    sent = {c.args[0] for c in messenger.send_card.await_args_list}
    assert sent == {PHONES["Ben"], PHONES["Cy"]}


@pytest.mark.parametrize("on_tile, name", [(None, "Smooch"), ("shrimp", "Scampi")])
async def test_the_cards_have_whoever_is_on_the_tile(session, on_tile, name, monkeypatch):
    seen = []
    for kind in ("photo_card", "photo_result_card"):
        monkeypatch.setattr(texts.cards, kind,
                            lambda *_, who, kind=kind, **__: seen.append((kind, who.name)) or b"card")
    session.mascot = on_tile
    await texts.send_options(session, AsyncMock())
    for _ in range(ROUNDS):
        play_round(session.game, "123", "123", "231")
        session.game.next_round()
    await texts.send_recap(session, AsyncMock())
    assert set(seen) == {("photo_card", name), ("photo_result_card", name)}


async def test_a_failed_card_or_recap_never_stops_the_game():
    t = Table()
    t.messenger.send_card.side_effect = RuntimeError("broken")
    assert (await t.run()).pairs


REAL = Trio(("Timothée Chalamet", "Giannis", "Anya Taylor-Joy"))
LONG = Trio(("Bartholomew Montgomery-Smythe", "Al", "Christopher Alexander Worthington"))


@pytest.mark.parametrize("trio", [ONE, TWO, REAL, LONG])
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
    assert script.least_alike(result) in text
    for done in result.rounds:  # everything anyone picked
        for option in done["options"]:
            line = next(line for line in text.splitlines() if line.startswith(f"{option}: "))
            assert all(names in line for _, names in script.who_picked(done, option))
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
    for index, name in enumerate(ONE.options):
        assert seen[script.reveal(ONE, index)].photos == ((index + 1, name),)
    assert seen[script.how_to_answer(1)].photos == ((1, "Shrek"), (2, "Batman"), (3, "Dracula"))
    assert seen[script.everyone_in()].icon == "tick"
    assert seen[script.greeting()].icon == "phone"
    assert seen["drumroll"].hold and seen[script.result_answer(result)].icon == "exclamation"
    assert seen[script.result_rest(result)].hop
    painter = visualizer.Painter()
    for _, scene in scenes:
        card = ((scene.name, scene.label) if scene.name else
                (scene.photos, scene.title) if scene.photos else None)
        painter.picture(visualizer.Mascot(480, 270), scene=scene, card=card, tuck=1.0)


async def test_while_picking_the_tile_counts_and_never_tells_who_or_what():
    game = table("Ana", "Ben", "Cy")
    director = kmk.KissMarryKillDirector(game)
    before = director.scene()
    game.record_picks("Ana", picks(ONE, "321"))
    after = director.scene()
    assert after.title == "1 of 3 in" and after.photos == before.photos and not after.name


@pytest.mark.parametrize("trio", [REAL, LONG])
@pytest.mark.parametrize("title", ["", "Kiss, marry, kill?", "Maximiliano Alejandr"])
async def test_the_photo_board_draws(trio, title):
    three = tuple(enumerate(trio.options, 1))
    for photos in (three, three[:1]):
        assert visualizer.photo_board(photos, title).size == (540, 540)


async def test_the_last_card_is_shown_without_an_impostor(monkeypatch):
    held = []

    class Stage:
        who = mascots.pick("kiss marry kill")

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


async def test_the_helpers_work_without_texts(tmp_path, monkeypatch):
    monkeypatch.setenv("KMK_HISTORY", str(tmp_path / "celebs.json"))
    monkeypatch.setenv("KMK_FIELD", "music")
    kit = host_agent.kiss_marry_kill(GameSession(table("Ana", "Ben")), None, random.Random(1))
    names = [name for trio in kit["deal"](3) for name in trio.options]
    assert {p.field for p in celebs.everyone().values() if p.name in names} == {"Musicians"}
    assert (tmp_path / "celebs.json").exists()
    assert kit["options"] is None and kit["recap"] is None and kit["by_text"] is False


async def test_the_worker_runs_kiss_marry_kill(monkeypatch, tmp_path):
    from tests.test_host_agent import FakeAgentSession, FakeJob

    for name in ("PLAYERS_FILE", "GAME_STORE", "ANTHROPIC_API_KEY", "KMK_FIELD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KMK_HISTORY", str(tmp_path / "celebs.json"))
    monkeypatch.setattr(host_agent, "GAME", "kmk")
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
                "confirmation": "yes", "picks": "1 2 3",
                "again": "no"}[kind]
    monkeypatch.setattr("facetime.turns.TurnCall.receive", receive)
    job = FakeJob([])
    await asyncio.wait_for(host_agent.run_call(job), 10)
    assert tile.await_args.args[2].name == "Smooch"
    assert voices == ["Smooch"]  # and she speaks with her own voice
    assert "9 out of 9!" in said and job.events[-1] == "shutdown"


async def test_the_game_and_its_photos_are_in_the_package_that_gets_installed():
    text = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    assert '"game.kmk", ' in text and '"game.kmk" = ["people/*", "people/photos/*"]' in text
