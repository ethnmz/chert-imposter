"""Trivia on a call: the host, the texts and the tile."""
import asyncio
import io
import random
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from app.session import GameSession
from facetime import mascots, trivia, visualizer
from facetime.voice import VoiceCall
from game import script as shared
from game.trivia import Phase, Trivia, packs, script
from imessage import trivia as texts
from imessage.client import ChertError, Inbound
from imessage.play import ACK, poll_once
from tests.test_trivia_game import OPTIONS, ask, finished, table

pytestmark = pytest.mark.asyncio
PHONES = {"Ana": "+15550000001", "Ben": "+15550000002", "Cy": "+15550000003",
          "Dee": "+15550000004"}


def deal(players, laps):
    """The right answer is always number 1."""
    return [ask(packs.tier_of(lap, laps), text=f"Lap {lap}, seat {seat}?")
            for lap in range(laps) for seat in range(players)]


class Table:
    """A call. `voice[player]` is what they say when asked: text, None (silence), or a
    function of the table. `text[player]`: the same for what they text instead. Time passes
    only while the host talks or waits."""

    def __init__(self, names=("Ana", "Ben"), voice=None, text=None, again="we're done", game=None):
        self.session = GameSession(game or Trivia())
        self.names, self.voice, self.text = names, voice or {}, text or {}
        self.again = again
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

    def _answer(self, answers, player, default):
        answer = answers.get(player, default)
        return answer(self) if callable(answer) else answer

    async def receive(self, player, kind, source):
        self.asked.append((player, kind))
        if kind == "again":
            return self.again(self) if callable(self.again) else self.again
        if kind != "picks":
            return self.voice[kind](self)
        answer = self._answer(self.voice, player, "one")
        if answer is None:
            await asyncio.Event().wait()
        self.now += 2
        return answer

    async def sleep(self, seconds):
        self.now += seconds
        await asyncio.sleep(0)
        player = self.game.phase in (Phase.QUESTION, Phase.STEAL) and self.game.answering
        if player and (answer := self._answer(self.text, player, None)):
            await texts.handle_text(self.session, PHONES[player][-4:], answer)

    async def run(self, **options):
        options = {"deal": deal, "checkin": True, "by_text": True, "call_limit": 900,
                   "card": lambda: texts.send_question(self.session, self.messenger),
                   "recap": lambda: texts.send_recap(self.session, self.messenger), **options}
        return await asyncio.wait_for(trivia.host_session(
            self.game, self.call, act=self.session.run, sleep=self.sleep,
            clock=lambda: self.now, **options), 30)


# ---- a whole call --------------------------------------------------------------------


@pytest.mark.parametrize("names, count", [
    (("Ana", "Ben"), 12), (("Ana", "Ben", "Cy"), 9), (("Ana", "Ben", "Cy", "Dee"), 12)])
async def test_a_call_from_hello_to_goodbye(names, count):
    t = Table(names, voice={"Ana": "I think it's Titanic", "Ben": "two"})
    result = await t.run()
    assert t.game.phase is Phase.ENDED and len(result.questions) == count
    assert t.said[0] == script.greeting() and any(script.RULES in line for line in t.said)
    asked = [done["player"] for done in result.questions]
    assert all(asked.count(name) == count // len(names) for name in names)
    each = 100 + 200 + 300
    laps = trivia.full_laps(len(names)) // 3
    assert result.scores["Ben"] == 0 and result.scores["Ana"] >= each * laps
    order = [t.said.index(line) for line in (
        script.result_start(result), script.result_answer(result), script.result_rest(result),
        script.goodbye())]
    assert order == sorted(order) and t.effects[-1] == "bye"


async def test_one_question_line_by_line():
    t = Table(voice={"Ana": "Taylor Swift", "Ben": "one"})
    await t.run()
    first = t.said.index("Ana, Movies for 100.")
    assert t.said[first:first + 6] == [
        "Ana, Movies for 100.", "Lap 0, seat 0?",
        "One, Titanic. Two, Taylor Swift. Three, Billie Eilish. Four, The Who.",
        "Ana, your answer?", "Not Taylor Swift. Ben, can you steal it?",
        "Stolen! 100 to Ben."]


async def test_silence_gets_one_nudge_then_a_steal_then_the_answer():
    t = Table(voice=dict.fromkeys(PHONES))
    result = await t.run(deal=lambda players, _: deal(players, 1))
    assert t.said.count(script.nudge("Ana")) == t.said.count(script.nudge("Ben")) == 1
    assert "Nothing from Ana. Ben, can you steal it?" in t.said
    assert t.said.count("Nobody got it. It was Titanic.") == 2
    assert not result.winners and "Nobody!" in t.said


async def test_an_unclear_answer_is_asked_again_and_not_marked_wrong():
    said = iter(["hmm, tough one", "Titanic"])
    t = Table(voice={"Ana": lambda _: next(said, "one")})
    result = await t.run()
    assert t.said.count(script.nudge("Ana")) == 1
    assert result.questions[0]["winner"] == "Ana"


async def test_endless_chatter_does_not_hang_the_game():
    t = Table(voice=dict.fromkeys(PHONES, "blah blah"))
    result = await t.run(deal=lambda players, _: deal(players, 1))
    assert not result.winners and t.now < 300


async def test_i_dont_know_moves_on_at_once():
    t = Table(voice={"Ana": "I don't know"})
    await t.run()
    assert script.nudge("Ana") not in t.said and "Nothing from Ana. Ben, can you steal it?" in t.said


async def test_the_stealer_repeating_the_wrong_answer_gets_another_go():
    said = iter(["two", "one"])
    t = Table(voice={"Ana": "two", "Ben": lambda _: next(said, "one")})
    result = await t.run()
    assert result.questions[0]["winner"] == "Ben" and script.nudge("Ben") in t.said


async def test_a_texted_answer_ends_the_wait_for_a_voice():
    t = Table(voice=dict.fromkeys(PHONES), text={"Ana": "Titanic", "Ben": "1"})
    result = await t.run()
    assert result.right == 12 and not any("Nothing from" in line for line in t.said)
    assert script.nudge("Ana") not in t.said


async def test_a_text_that_arrives_while_the_question_is_read():
    t = Table()
    say = t.call.say

    async def early(line):
        await say(line)
        if line == "Lap 0, seat 0?":
            await texts.handle_text(t.session, "0001", "3")
    t.call.say = early
    result = await t.run()
    assert result.questions[0]["tries"][0] == {"player": "Ana", "choice": "Billie Eilish"}
    assert result.questions[0]["winner"] == "Ben" and script.your_answer("Ben") in t.said


async def test_the_scores_are_read_before_each_step_up():
    t = Table()
    await t.run()
    assert [line for line in t.said if line.startswith("So far")] == [
        "So far: Ana 200, Ben 200. Now they get harder.",
        "So far: Ana 600, Ben 600. Now they get harder."]
    assert "It's a tie!" in t.said


async def test_play_again_has_new_questions_and_no_rules():
    again = iter(["play again", "no"])
    t = Table(again=lambda _: next(again))
    result = await t.run(call_limit=None)
    assert result.game_number == 2 and script.next_game(2) in t.said
    assert sum(script.RULES in line for line in t.said) == 1
    assert result.questions[0]["player"] == "Ben"


async def test_veterans_skip_the_rules():
    t = Table()
    await t.run(veterans=("Ana", "Ben"))
    assert script.rules_known() in t.said and not any(script.RULES in line for line in t.said)


async def test_too_few_players_at_the_start():
    t = Table(names=("Ana",))
    assert await t.run() is None
    assert shared.too_few_checked_in(1, 2) in t.said and t.game.phase is Phase.ENDED


async def test_a_duo_that_loses_one_stops_and_still_gets_the_scores():
    t = Table(voice={"Ben": None},
              text={"Ben": lambda t: "LEAVE GAME" if t.game.index == 3 else "1"})
    result = await t.run()
    assert result.stopped and script.stopped() in t.said and len(result.questions) == 3
    assert "drumroll" not in t.effects and t.game.phase is Phase.ENDED


async def test_a_trio_goes_on_without_whoever_leaves():
    t = Table(("Ana", "Ben", "Cy"), voice={"Cy": None}, text={"Cy": "leave game"})
    result = await t.run()
    assert not result.stopped and set(result.scores) == {"Ana", "Ben"}


async def test_a_rehearsal_needs_no_texts():
    names = iter(["I'm Ana", "Ben"])
    t = Table(voice={"count": lambda _: "two", "name": lambda _: next(names),
                     "confirmation": lambda _: "yes", "Ana": None})
    result = await t.run(checkin=False, by_text=False, card=None, recap=None)
    assert result.winners == ["Ben"] and "text" not in " ".join(t.said).lower()


async def test_failed_cards_never_stop_the_game():
    t = Table()
    t.messenger.send_card.side_effect = RuntimeError("broken")
    assert (await t.run()).right == 12


# ---- time ------------------------------------------------------------------------------


async def test_a_game_gets_only_the_laps_that_fit():
    assert [trivia.laps_that_fit(None, n) for n in (2, 3, 4)] == [6, 3, 3]
    assert [trivia.laps_that_fit(780, n) for n in (2, 3, 4)] == [6, 3, 3]  # a slow check-in
    assert [trivia.laps_that_fit(left, 2) for left in (300, 200, 100, 0)] == [2, 1, 0, 0]


@pytest.mark.parametrize("names", [("Ana", "Ben"), ("Ana", "Ben", "Cy"), tuple(PHONES)])
@pytest.mark.parametrize("voice", [None, "blah blah", "one"])
@pytest.mark.parametrize("limit", [900, 300])
async def test_every_game_ends_before_chert_ends_the_call(names, voice, limit):
    """The slowest groups, who always want another. 300: Chert's limit until Dec 27."""
    t = Table(names, voice=dict.fromkeys(names, voice), again="play again")
    await t.run(call_limit=limit)
    assert t.now < limit and t.game.phase is Phase.ENDED and t.effects[-1] == "bye"


async def test_when_time_runs_out_everyone_has_had_as_many_questions():
    t = Table(tuple(PHONES), voice=dict.fromkeys(PHONES))
    result = await t.run(call_limit=700)
    assert script.out_of_time() in t.said
    asked = [done["player"] for done in result.questions]
    assert len({asked.count(name) for name in PHONES}) == 1 and t.now < 700


# ---- a restarted host -------------------------------------------------------------------


@pytest.mark.parametrize("saved", ["question", "steal", "answered", "result"])
async def test_a_restarted_host_goes_on_where_it_was(saved):
    game = table("Ana", "Ben", laps=2)
    if saved == "steal":
        game.record_answer("Ana", 2)
    elif saved != "question":
        game.record_answer("Ana", 1)
    if saved == "result":
        game.finish_early()
    t = Table(game=Trivia.from_dict(game.to_dict()))
    t.session.phones = {name: PHONES[name] for name in ("Ana", "Ben")}
    result = await t.run()
    assert script.greeting() not in t.said
    assert t.said[0] == (script.back_for_result() if saved == "result" else script.back_mid_game())
    assert len(result.questions) == (1 if saved == "result" else 4)
    if saved == "steal":
        assert result.questions[0]["winner"] == "Ben" and "Ben, Movies for 100." not in t.said[:4]


# ---- heard through the real listener ---------------------------------------------------------


class Voice:
    """The parts of LiveKit's session that `VoiceCall` uses."""

    def __init__(self):
        self.on_event, self.said = {}, []

    def on(self, name, handler):
        self.on_event[name] = handler

    def off(self, name, handler):
        pass

    def say(self, text, **_):
        self.said.append(text)
        return SimpleNamespace(wait_for_playout=AsyncMock())

    def hears(self, text):
        self.on_event["user_state_changed"](
            SimpleNamespace(old_state="listening", new_state="speaking"))
        self.on_event["user_input_transcribed"](SimpleNamespace(is_final=True, transcript=text))
        self.on_event["user_state_changed"](
            SimpleNamespace(old_state="speaking", new_state="listening"))


@pytest.mark.parametrize("heard, scored", [
    ("Your answer? Titanic.", True), ("One.", True), ("Um, the first one.", True),
    ("Taylor Swift.", False)])
async def test_an_answer_through_the_real_voice_call(heard, scored):
    voice, game = Voice(), table("Ana", "Ben")
    call = VoiceCall(voice, settle=0.01).call
    asking = asyncio.ensure_future(
        trivia.take_answer(game, call, GameSession(game).run, asyncio.sleep))
    await asyncio.sleep(0.05)
    voice.hears(heard)
    await asyncio.wait_for(asking, 5)
    assert (game.scores["Ana"] == 100) is scored
    assert game.phase is (Phase.ANSWERED if scored else Phase.STEAL)


async def test_a_text_frees_the_real_listener_for_the_next_turn():
    voice, game = Voice(), table("Ana", "Ben")
    session = GameSession(game)
    session.phones = {name: PHONES[name] for name in ("Ana", "Ben")}
    call = VoiceCall(voice, settle=0.01).call
    asking = asyncio.ensure_future(trivia.take_answer(game, call, session.run, asyncio.sleep))
    await asyncio.sleep(0.05)
    assert await texts.handle_text(session, "0001", "2") == ACK
    await asyncio.wait_for(asking, 5)
    asking = asyncio.ensure_future(trivia.take_answer(game, call, session.run, asyncio.sleep))
    await asyncio.sleep(0.05)
    voice.hears("one")
    await asyncio.wait_for(asking, 5)
    assert game.scores == {"Ana": 0, "Ben": 100}


async def test_hanging_up_mid_question_leaves_nothing_running():
    game = table("Ana", "Ben")
    call = SimpleNamespace(say=AsyncMock(), receive=lambda *_: asyncio.Event().wait())
    before = asyncio.all_tasks()
    asking = asyncio.ensure_future(
        trivia.take_answer(game, call, GameSession(game).run, asyncio.sleep))
    await asyncio.sleep(0.05)
    asking.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asking
    assert asyncio.all_tasks() == before and game.phase is Phase.QUESTION


# ---- texts ---------------------------------------------------------------------------------


@pytest.fixture
def session():
    session = GameSession(table("Ana", "Ben", "Cy"))
    session.phones = {name: PHONES[name] for name in ("Ana", "Ben", "Cy")}
    return session


async def test_an_answer_by_text_gets_a_thumbs_up_right_or_wrong(session):
    assert await texts.handle_text(session, "0001", "Taylor Swift") == ACK
    assert session.game.phase is Phase.STEAL
    assert "already wrong" in await texts.handle_text(session, "0002", "2")
    assert await texts.handle_text(session, "0002", "1") == ACK
    assert session.game.scores["Ben"] == 100


async def test_passing_by_text(session):
    assert await texts.handle_text(session, "0001", "no idea") == ACK
    assert session.game.answering == "Ben"


async def test_an_answer_out_of_turn_is_told_so_and_chat_is_not(session):
    assert await texts.handle_text(session, "0002", "1") == "It's Ana's turn."
    assert await texts.handle_text(session, "0002", "haha") is None
    assert session.game.tries == []


async def test_an_unclear_text_is_answered_with_what_is_left(session):
    session.game.record_answer("Ana", 2)
    assert await texts.handle_text(session, "0002", "hmm") == texts.unclear_text(
        [(1, "Titanic"), (3, "Billie Eilish"), (4, "The Who")])


async def test_late_strangers_and_leavers(session):
    session.game.pass_turn("Ana"), session.game.pass_turn("Ben")
    assert await texts.handle_text(session, "0001", "1") == texts.TOO_LATE
    assert await texts.handle_text(session, "0001", "haha") is None
    assert await texts.handle_text(session, "0003", "1") is None  # was never asked
    assert await texts.handle_text(session, "9999", "1") is None
    await session.join("Dee", PHONES["Dee"])
    assert await texts.handle_text(session, "0004", "1") == "You're in from the next game."
    assert await texts.handle_text(session, "0003", "LEAVE GAME") == texts.LEFT_REPLY
    assert session.game.players == ["Ana", "Ben"] and "Cy" not in session.phones


async def test_the_shared_poller_signs_people_up_then_reads_their_answers(tmp_path):
    session = GameSession(Trivia())
    messenger, roster = AsyncMock(), {"Ana": PHONES["Ana"]}

    async def arrive(*inbound):
        messenger.new_inbound.return_value = [
            Inbound(str(i), last4, text, "") for i, (last4, text) in enumerate(inbound)]
        await poll_once(session, messenger, roster, tmp_path / "players.json", texts.handle_text)
    await arrive(("0001", "hi"), ("0002", "Ben 555 000 0002"))
    assert session.game.players == ["Ana", "Ben"]
    await session.run(lambda g: g.start_game(deal(2, 1)))
    await arrive(("0001", "2"), ("0002", "1"))
    assert session.game.scores["Ben"] == 100 and messenger.react.await_count == 2


async def test_everyone_gets_the_question_and_one_failure_stops_nobody(session):
    messenger = AsyncMock()
    messenger.send_card.side_effect = [ChertError(500, "x", "x"), None, None]
    await texts.send_question(session, messenger)
    assert {c.args[0] for c in messenger.send_card.await_args_list} == set(session.phones.values())


@pytest.mark.parametrize("on_tile, name", [(None, "Professor Egg"), ("shrimp", "Scampi")])
async def test_the_cards_have_whoever_is_on_the_tile(session, on_tile, name, monkeypatch):
    seen = []
    for kind in ("choice_card", "result_card"):
        monkeypatch.setattr(texts.cards, kind,
                            lambda *_, who, kind=kind, **__: seen.append((kind, who.name)) or b"card")
    session.mascot = on_tile
    await texts.send_question(session, AsyncMock())
    session.game.record_answer("Ana", 1)
    session.game.finish_early()
    assert await texts.send_recap(session, AsyncMock()) == "private"
    assert seen == [("choice_card", name), ("result_card", name)]


async def test_every_question_has_a_card_and_a_text_that_says_the_same():
    """Drawn with the longest name a player can have. The answer isn't marked."""
    longest = sorted((q for pack in packs.PACKS.values() for q in pack),
                     key=lambda q: -len(q.text) - max(map(len, q.options)))
    for question in longest[:6]:
        picture = texts.question_card(question, "Maximiliano Alejandr")
        assert Image.open(io.BytesIO(picture)).width == 900
    for question in longest:
        texts.cards.drawable(question.text)
        text = texts.question_text(question, "Ana")
        assert question.text in text and "Ana, for" in text
        assert all(f"{n}. {option}\n" in text for n, option in enumerate(question.options, 1))


LONG = ("Maximiliano Alejandr", "Bartholomew Jones II", "Wilhelmina", "Ana-Sofia")


def endings():
    stopped = table("Ana", "Ben")
    stopped.record_answer("Ana", 1)
    stopped.remove_player("Ben")
    return [finished("Ana", None), finished("Ben", "Ben"), finished("Ana", "Ben"),
            finished(None, None), finished(*LONG, names=LONG), stopped.result]


@pytest.mark.parametrize("result", endings())
async def test_the_recap_and_the_last_card_draw_for_every_ending(result):
    assert Image.open(io.BytesIO(texts.recap_card(result))).width == 900
    text = texts.recap_text(result)
    assert script.caption(result) in text and script.subtitle(result) in text
    assert all(f"{name}: {points}" in text for name, points in result.scores.items())
    assert all(f"{label}: {value}" in text for label, value in script.facts(result))
    image = trivia.card_image(result, visualizer.CORNER_ROOM)
    assert image.size == (visualizer.WIDTH, visualizer.HEIGHT)


# ---- the tile ---------------------------------------------------------------------------------


async def test_the_tile_follows_a_whole_call():
    t = Table(voice={"Ana": "two"})
    director, scenes = trivia.TriviaDirector(t.game), []
    for name in ("say", "effect", "receive"):
        inner = getattr(t.call, name)

        async def spy(*args, inner=inner):
            scenes.append((args, director.scene()))
            return await inner(*args)
        setattr(t.call, name, spy)
    t.call = director.watch(t.call)
    result = await t.run()
    seen = {}
    for args, scene in scenes:
        seen.setdefault(args[0], scene)
    assert seen[script.greeting()].icon == "phone"
    assert (seen["Lap 0, seat 0?"].name, seen["Lap 0, seat 0?"].label) == ("Ana", "Movies 100")
    board = tuple((str(n), option) for n, option in enumerate(OPTIONS, 1))
    assert seen[script.your_answer("Ana")].clues == board
    assert seen[script.steal("Ben", "Ana", "Taylor Swift")].name == "Ben"
    assert seen["Ben"].clues == (board[0], *board[2:])  # listening to the steal
    assert seen["Ben"].face == "listening"
    assert seen["Stolen! 100 to Ben."].icon == "tick"
    assert seen["scores"].clues == (("Ben", "400"), ("Ana", "0"))
    assert seen["drumroll"].hold and seen[script.result_answer(result)].icon == "exclamation"
    assert seen[script.result_rest(result)].hop
    painter = visualizer.Painter()
    for scene in {scene for _, scene in scenes}:
        card = (scene.name, scene.label) if scene.name else (scene.clues, "") if scene.clues else None
        painter.picture(visualizer.Mascot(480, 270), scene=scene, card=card, tuck=1.0)


async def test_the_tile_never_shows_which_answer_is_right():
    game = table("Ana", "Ben")
    scene = trivia.TriviaDirector(game).scene()
    assert scene.clues == tuple((str(n), o) for n, o in enumerate(OPTIONS, 1))


async def test_the_last_card_dances_only_for_a_winner(monkeypatch):
    held = []

    class Stage:
        who = mascots.pick("trivia")

        async def hold_card(self, image, seconds, scene):
            held.append(scene.hop)
    monkeypatch.setattr(visualizer, "stage_of", lambda room: Stage())
    await trivia.show_card(object(), finished("Ana", None))
    await trivia.show_card(object(), finished(None, None))
    assert held == [True, False]
