"""Would You Rather on a call: the host, the texts, the tile, and the worker's wiring."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image, ImageColor, ImageDraw

from app.session import GameSession
from facetime import host_agent, mascots, pages, visualizer, would_you_rather as wyr
from facetime.turns import TurnCall
from facetime.voice import VoiceCall
from game.would_you_rather import Phase, WouldYouRather
from game.menu import Menu
from game.would_you_rather.packs import listings, load_packs
from imessage.client import Inbound
from imessage.play import poll_once
from imessage.would_you_rather import handle_text
from tests.test_wyr_game import DECK, at

pytestmark = pytest.mark.asyncio


class Call:
    """A call where the group says `talk`, one piece at a time, then keeps silent. A piece
    that is a function runs instead: someone texts, say."""

    def __init__(self, *talk, game=None, store=None):
        self.session = GameSession(game or WouldYouRather(), store=store)
        self.talk, self.said, self.shown, self.reading = list(talk), [], [], None
        self.silent = asyncio.Event()

    @property
    def game(self):
        return self.session.game

    async def say(self, line):
        self.said.append(line)
        self.shown.append(wyr.screen(self.game).page)
        if self.reading:
            await self.reading()

    async def receive(self, player, kind, source):
        assert (player, kind, source) == (None, "discussion", "voice")
        while self.talk:
            piece = self.talk.pop(0)
            if not callable(piece):
                return piece
            if (said := await piece()) is not None:
                return said
            await asyncio.sleep(0.02)  # the host stops listening here if the text counted
        self.silent.set()
        await asyncio.Event().wait()

    async def text(self, words):
        await handle_text(self.session, "0001", words)

    def texts(self, words):
        return lambda: self.text(words)

    def run(self, pack="Deep", split_seconds=0):
        """`pack=None`: the group is asked."""
        self.dealt = []
        return asyncio.wait_for(wyr.host_session(
            self.game, self, deal=lambda name: (self.dealt.append(name), DECK)[1], pack=pack,
            act=self.session.run, poll=0.001, split_seconds=split_seconds), 5)


LINES = [str(dilemma) for dilemma in DECK]


# ---- a whole call ------------------------------------------------------------------------


async def test_a_call_and_the_host_says_nothing_but_the_dilemmas():
    call = Call("The goose, easily.", "next", "Okay, next one.", "Next!", "play again", "We're done.")
    assert await call.run() is call.game
    assert call.said == LINES + LINES[:1]
    assert call.game.phase is Phase.ENDED and call.game.game_number == 2


async def test_a_whole_call_by_text():
    call = Call()
    call.talk = [call.texts(words) for words in ("lol", "NEXT", "NEXT", "NEXT", "AGAIN", "DONE")]
    await call.run()
    assert call.said == LINES + LINES[:1]


async def test_the_card_stays_up_until_someone_moves_on():
    call = Call("The guy next to me is wrong.", "Who's next?", "He did it again.")
    playing = asyncio.ensure_future(call.run())
    await asyncio.wait_for(call.silent.wait(), 2)
    await asyncio.sleep(0.05)  # many polls later
    assert call.said == LINES[:1] and call.game.phase is Phase.TALKING
    await call.text("NEXT")
    await asyncio.sleep(0.05)
    assert call.said == LINES[:2]
    playing.cancel()
    await asyncio.gather(playing, return_exceptions=True)


async def test_next_while_the_host_is_reading_does_not_skip_a_card():
    call = Call("we're done")
    call.reading = call.texts("NEXT")
    await call.run()
    assert call.said == LINES[:1]


async def test_done_while_the_host_is_reading():
    call = Call("next")
    call.reading = call.texts("DONE")
    await call.run()
    assert call.said == LINES[:1] and call.game.phase is Phase.ENDED


async def test_a_text_and_a_voice_at_once_are_one_card():
    call = Call()

    async def both():
        await call.text("NEXT")
        return "next"
    call.talk = [both, "we're done"]
    await call.run()
    assert call.said == LINES[:2]


async def test_texts_still_work_when_voice_cannot_be_heard():
    call = Call(None, None)
    call.talk.append(call.texts("DONE"))
    await call.run()
    assert call.said == LINES[:1]


async def test_picking_a_pack_then_another():
    call = Call("That's deep.", "Let's do Chaotic.", "next", "Go back to the packs.", "three",
                "next", "next", "next", "play again", "Hot takes", "we're done")
    await call.run(pack=None)
    assert call.dealt == ["Chaotic", "Deep", "Hot Takes"]
    assert call.said == ["Which pack?", "Chaotic it is!", *LINES[:2], "Which pack?",
                         "Deep it is!", *LINES, "Which pack?", "Hot Takes it is!", LINES[0]]


async def test_picking_a_pack_by_text():
    call = Call()
    call.talk = [call.texts(words) for words in ("lol", "general", "GO BACK", "4", "DONE")]
    await call.run(pack=None)
    assert call.dealt == ["General", "School/Life"] and call.game.menu is None


async def test_two_packs_at_once_are_asked_about():
    call = Call("Deep! Chaotic!", "deep", "we're done")
    await call.run(pack=None)
    assert "I heard Chaotic and Deep. Which one?" in call.said and call.dealt == ["Deep"]


@pytest.mark.parametrize("by_text", [True, False])
async def test_done_at_the_packs(by_text):
    call = Call("we're done")
    if by_text:
        call.talk = [call.texts("DONE")]
    await call.run(pack=None)
    assert call.said == ["Which pack?"] and call.game.phase is Phase.ENDED


async def test_the_percentages_stay_up_for_their_moment_and_next_does_not_skip_them():
    call = Call("next")
    playing = asyncio.ensure_future(call.run(split_seconds=0.2))
    for _ in range(100):
        await asyncio.sleep(0.001)
        if call.game.phase is Phase.SPLIT:
            break
    await call.text("NEXT")
    await asyncio.sleep(0.05)
    assert call.game.phase is Phase.SPLIT and call.said == LINES[:1]  # and nothing is read out
    await asyncio.sleep(0.25)
    assert call.said == LINES[:2] and call.game.card == 1
    playing.cancel()
    await asyncio.gather(playing, return_exceptions=True)


@pytest.mark.parametrize("words, phase, said", [
    ("DONE", Phase.ENDED, 1), ("GO BACK", Phase.TALKING, 2)])
async def test_leaving_while_the_percentages_are_up(words, phase, said):
    call = Call("next")
    playing = asyncio.ensure_future(call.run(split_seconds=0.05))
    while call.game.phase is not Phase.SPLIT:
        await asyncio.sleep(0.001)
    await call.text(words)
    await asyncio.sleep(0.15)
    assert call.game.phase is phase and call.game.card == 0 and len(call.said) == said
    playing.cancel()
    await asyncio.gather(playing, return_exceptions=True)


async def test_the_percentages_are_up_for_one_second():
    assert wyr.SPLIT_SECONDS == 1.0


@pytest.mark.parametrize("phase, first", [
    (Phase.SPLIT, LINES[0]), (Phase.READING, LINES[0]), (Phase.TALKING, LINES[0]), (Phase.AGAIN, LINES[0])])
async def test_a_restarted_host_speaks_right_away(phase, first, tmp_path):
    store = tmp_path / "game.json"
    await GameSession(at(phase), store=store).run(lambda g: None)
    call = Call("we're done", game=GameSession.load(store).game)
    await call.run()
    assert call.said == [first]


async def test_a_restart_goes_on_at_the_same_card():
    game = at(Phase.TALKING)
    game.show_split()
    game.next_card()
    game.finish_reading()
    call = Call("next", "we're done", game=game)
    await call.run()
    assert call.said == LINES[1:]


async def test_an_ended_game_says_nothing():
    call = Call(game=at(Phase.ENDED))
    assert await call.run() is None and call.said == []


async def test_hanging_up_stops_the_host_and_closes_the_turn():
    opened = asyncio.Event()

    async def listening(turn):
        opened.set()
        return True
    call = TurnCall(AsyncMock(), listening)
    playing = asyncio.ensure_future(wyr.host_session(WouldYouRather(), call, deal=lambda pack: DECK,
                                                     pack="Deep"))
    await asyncio.wait_for(opened.wait(), 2)
    playing.cancel()
    await asyncio.gather(playing, return_exceptions=True)
    assert playing.cancelled() and call._pending is None


class Voices:
    """Just enough of an AgentSession for the real VoiceCall."""

    def __init__(self):
        self.heard, self.said = {}, []

    def on(self, event, callback):
        self.heard[event] = callback

    def off(self, event, callback):
        del self.heard[event]

    def say(self, text, **_):
        self.said.append(text)
        return SimpleNamespace(wait_for_playout=AsyncMock())

    def speak(self, words):
        self.heard["user_state_changed"](SimpleNamespace(old_state="listening", new_state="speaking"))
        self.heard["user_input_transcribed"](SimpleNamespace(is_final=True, transcript=words))
        self.heard["user_state_changed"](SimpleNamespace(old_state="speaking", new_state="listening"))


async def test_with_the_real_voice_handling():
    session, game = Voices(), WouldYouRather()
    voice = VoiceCall(session, direct=wyr.read_out)
    playing = asyncio.ensure_future(wyr.host_session(game, voice.call, deal=lambda pack: DECK,
                                                     pack="Deep", poll=0.001, split_seconds=0))

    async def until(check):
        for _ in range(1000):
            if check():
                return
            await asyncio.sleep(0.001)
        raise AssertionError("nothing happened")
    await until(lambda: game.phase is Phase.TALKING and voice._discussion)
    session.speak("The guy next to me")
    session.speak("Okay. Next one!")
    await until(lambda: game.card == 1 and game.phase is Phase.TALKING and voice.call._pending)
    session.speak("We're done.")
    await asyncio.wait_for(playing, 2)
    voice.close()
    assert session.said == [wyr.read_out(line) for line in LINES[:2]]


# ---- texts ------------------------------------------------------------------------------------


async def test_the_shared_poller_reads_commands_from_anyone_and_answers_nobody():
    session, messenger = GameSession(at(Phase.TALKING)), AsyncMock()
    messenger.new_inbound.return_value = [
        Inbound(id=str(n), sender_last4=f"000{n}", text=text, created_at=str(n))
        for n, text in enumerate(("NEXT", "next", "haha"))]
    assert await poll_once(session, messenger, None, None, handle_text) == 3
    assert session.game.phase is Phase.SPLIT
    messenger.react.assert_not_called()
    messenger.send_private.assert_not_called()


# ---- the tile -----------------------------------------------------------------------------------


async def test_the_screen_in_every_phase():
    assert wyr.screen(at(Phase.PACK)) == wyr.screen(at(Phase.ENDED)) == wyr.OPENING
    picking = at(Phase.PACK)
    picking.menu = Menu(listings())
    page = wyr.screen(picking, by_text=True, from_menu=True).page
    assert [row[1] for row in page.rows] == ["General", *load_packs()] and "go back" in page.foot
    assert "we're done" in wyr.screen(picking).page.foot
    page = wyr.screen(at(Phase.SPLIT)).page
    assert page.options == ("Fly", "Be invisible") and page.shares == (64, 36)
    for phase in (Phase.READING, Phase.TALKING):
        page = wyr.screen(at(phase), by_text=True).page
        assert page.options == ("Fly", "Be invisible") and "NEXT" in page.foot
        assert "text" not in wyr.screen(at(phase)).page.foot
    assert wyr.screen(at(Phase.AGAIN), by_text=True).page.title == "Play again?"
    assert wyr.screen(at(Phase.AGAIN)).page.foot == ""


async def test_the_percentages_leave_every_dilemma_readable():
    draw = ImageDraw.Draw(Image.new("RGB", (9, 9)))
    for dilemma in (card for cards in load_packs().values() for card in cards):
        page = wyr.split(dilemma)
        assert sum(page.shares) == 100
        for option in page.options:
            size, lines = pages.fitted(draw, option, 430, 84)
            assert size >= 34 and len(lines) <= 2 and " ".join(lines) == option


async def test_the_bars_grow_to_their_share():
    page = wyr.split(DECK[0])

    def blue(grown):
        image = pages.draw_page(Image.new("RGB", (960, 540)), page, grown)
        row = [image.getpixel((x, 100)) for x in range(240, 720)]  # above the words
        return sum(pixel == ImageColor.getrgb(pages.MOST) for pixel in row) / 480
    assert blue(0) == 0 and 0.2 < blue(0.5) < 0.34 and 0.54 < blue(1) < 0.65


async def test_every_dilemma_is_readable_on_the_card():
    draw = ImageDraw.Draw(Image.new("RGB", (9, 9)))
    for cards in load_packs().values():
        for dilemma in cards:
            for option in wyr.card(dilemma, True).options:
                size, lines = pages.fitted(draw, option, 430, 128)
                assert size >= 34 and " ".join(lines) == option


async def test_no_word_is_left_alone_on_the_last_line():
    draw = ImageDraw.Draw(Image.new("RGB", (9, 9)))
    lines = pages.evened(draw, "Have every chair you sit in spin", 36, 430)
    assert lines == ["Have every chair", "you sit in spin"]
    assert pages.evened(draw, "Fly", 50, 430) == ["Fly"]


async def test_a_page_stays_inside_the_square_a_group_call_shows():
    who = mascots.pick("would you rather")
    for page in (wyr.OPENING.page, wyr.card(DECK[0], True), wyr.again(True)):
        blank, image = visualizer.backdrop(who), pages.draw_page(visualizer.backdrop(who), page)
        side = (visualizer.WIDTH - visualizer.HEIGHT) // 2
        for box in ((0, 0, side, visualizer.HEIGHT),
                    (visualizer.WIDTH - side, 0, visualizer.WIDTH, visualizer.HEIGHT)):
            assert image.crop(box).tobytes() == blank.crop(box).tobytes()
        assert image.tobytes() != blank.tobytes()


async def test_the_tile_shows_the_page_and_never_the_mascot(monkeypatch):
    def no_mascot(*_):
        raise AssertionError("the mascot was drawn")
    monkeypatch.setattr(visualizer, "draw_mascot", no_mascot)
    now, scene = [0.0], [wyr.OPENING]
    who = mascots.pick("would you rather")
    stage = visualizer.Stage(None, visualizer.Meter(), clock=lambda: now[0], who=who)
    stage.follow(lambda: scene[0])

    def frames(count):
        for _ in range(count):
            now[0] += 1 / 30
            frame = stage.frame()
        return frame

    def drawn(page):
        return pages.draw_page(visualizer.backdrop(who), page).convert("RGBA").tobytes()
    opening = frames(20)
    assert bytes(opening.data) == drawn(wyr.OPENING.page)
    assert frames(1) is opening  # not drawn again while it stays up
    scene[0] = wyr.screen(at(Phase.TALKING))
    assert bytes(frames(2).data) not in (bytes(opening.data), drawn(scene[0].page))  # fading
    assert bytes(frames(20).data) == drawn(scene[0].page)
    scene[0] = wyr.screen(at(Phase.SPLIT))
    assert bytes(frames(2).data) != drawn(scene[0].page)  # growing
    assert bytes(frames(20).data) == drawn(scene[0].page)


# ---- the worker -----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["wyr", "Would You Rather", "WYR"])
async def test_choosing_the_game(name):
    assert host_agent.chosen_game(name) == "would you rather"


async def test_a_saved_game_is_picked_up_only_by_its_own_host(tmp_path):
    store = tmp_path / "game.json"
    await GameSession(at(Phase.TALKING), store=store).run(lambda g: None)
    assert host_agent.open_session(store, kind="would you rather").game.dilemma == DECK[0]
    assert host_agent.open_session(store, kind="kiss marry kill").game.players == []


@pytest.mark.parametrize("wanted, pack", [("deep", "Deep"), ("general", "General"), ("spicy", None)])
async def test_the_pack_can_be_set(wanted, pack, monkeypatch):
    import random
    monkeypatch.setenv("WYR_PACK", wanted)
    kit = host_agent.dilemmas(random.Random(1))
    assert kit["pack"] == pack and len(kit["deal"]("Chaotic")) == 20


@pytest.mark.parametrize("texting", [False, True])
async def test_the_worker_runs_would_you_rather(texting, monkeypatch, tmp_path):
    from tests.test_host_agent import FakeAgentSession, FakeJob

    for name in ("PLAYERS_FILE", "GAME_STORE", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("WYR_PACK", "deep")
    monkeypatch.setattr(wyr, "SPLIT_SECONDS", 0)
    players = tmp_path / "players.json"
    messenger, polled = AsyncMock(), []
    if texting:
        monkeypatch.setenv("PLAYERS_FILE", str(players))
        monkeypatch.setattr("app.config.Settings.from_env", lambda: None)
        monkeypatch.setattr("imessage.client.ChertMessenger.from_settings", lambda _: messenger)

        async def poll(current, _messenger):
            polled.append(current())
        monkeypatch.setattr("imessage.play.poll_current", poll)
    monkeypatch.setattr(host_agent, "GAME", "wyr")
    monkeypatch.setattr(host_agent, "MASCOT", None)
    monkeypatch.setattr(host_agent, "host_stt", lambda: None)
    voices = []
    monkeypatch.setattr(host_agent, "host_tts", lambda who: voices.append(who.name))
    monkeypatch.setattr(host_agent, "AgentSession", FakeAgentSession)
    monkeypatch.setattr(host_agent, "observe", lambda *_: AsyncMock())
    monkeypatch.setattr(host_agent, "wait_for_bridge",
                        AsyncMock(return_value=SimpleNamespace(identity="chert-bridge-1")))
    scenes = []
    stage = SimpleNamespace(aclose=AsyncMock(), follow=scenes.append)
    tile = AsyncMock(return_value=stage)
    monkeypatch.setattr(host_agent.visualizer, "start", tile)
    monkeypatch.setattr(host_agent, "greet_on_bridge_ready",
                        lambda _room, greet: (greet(), lambda: None)[1])
    said = []

    async def say(self, line):
        said.append(line)
        assert ("text NEXT" in scenes[0]().page.foot) is texting
    monkeypatch.setattr(VoiceCall, "say", say)
    heard = iter(["next"] * 20 + ["no thanks"])

    async def receive(self, player, kind, source):
        return next(heard)
    monkeypatch.setattr("facetime.turns.TurnCall.receive", receive)
    job = FakeJob([])
    await asyncio.wait_for(host_agent.run_call(job), 10)
    assert len(said) == len(set(said)) == 20
    assert all(line.startswith("Would you rather ") for line in said)
    assert tile.await_args.kwargs["mood"]() == wyr.OPENING  # no mascot from the first frame
    assert voices == ["Mellow"]  # but she is not on the tile
    assert job.events[-1] == "shutdown"
    if texting:
        assert polled[0]["handle"] is handle_text and polled[0]["roster"] is None
        assert not players.exists()


async def test_the_dilemmas_are_in_the_package_that_gets_installed():
    text = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    assert '"game.would_you_rather", ' in text and '"game.would_you_rather" = ["packs.json"]' in text
