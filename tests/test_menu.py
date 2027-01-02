"""The menu (CHE-77): picking a game on the call, and going from one to the next."""
import asyncio
import json
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image, ImageDraw

from app.session import GAMES as SAVED_GAMES, GameSession
from facetime import host_agent, mascots, menu as host_menu, pages, visualizer
from facetime.voice import VoiceCall
from game import Game, GameError, script as shared
from game.kmk import KissMarryKill
from game.menu import GAMES, Listing, Menu, Phase, script
from game.menu.choices import read_choice, wants_menu
from game.would_you_rather import Phase as Card, WouldYouRather
from imessage.client import Inbound
from imessage.menu import handle_text
from imessage.play import LEFT_REPLY, poll_current
from tests.test_wyr_call import Voices

IMPOSTOR, KMK, WYR = GAMES
ROSTER = {"Ana": "+15550000001", "Ben": "+15550000002", "Cy": "+15550000003"}


# ---- the menu itself ----------------------------------------------------------------------


def test_every_game_on_the_menu_can_be_started_and_saved():
    kinds = {game.kind for game in GAMES}
    assert kinds == set(host_agent.STARTS) == set(SAVED_GAMES)
    assert host_agent.SIGN_UP <= kinds
    assert [game.players for game in GAMES] == ["3 to 8 players", "2 to 4 players",
                                                "2 or more players"]


def test_picking_closes_the_menu():
    menu = Menu()
    assert menu.obey((KMK,)) and (menu.phase, menu.picked) == (Phase.PICKED, KMK)
    assert not menu.obey((WYR,)) and menu.picked is KMK  # the first answer wins
    with pytest.raises(GameError):
        menu.pick(WYR)


def test_done_and_torn_and_nothing():
    menu = Menu()
    assert not menu.obey(None) and menu.phase is Phase.OPEN
    assert menu.obey((IMPOSTOR, WYR)) and menu.phase is Phase.OPEN
    assert menu.asked() == (IMPOSTOR, WYR) and menu.asked() == ()  # asked about once
    assert menu.obey("done") and menu.phase is Phase.ENDED and menu.picked is None
    assert not menu.obey((WYR,))


def test_a_game_that_is_not_offered_cannot_be_picked():
    with pytest.raises(GameError):
        Menu((WYR,)).pick(IMPOSTOR)


@pytest.mark.parametrize("said, games", [
    ("Impostor", (IMPOSTOR,)), ("imposter!", (IMPOSTOR,)), ("Let's play Impostor.", (IMPOSTOR,)),
    ("The impostor one.", (IMPOSTOR,)), ("Impostor, Impostor!", (IMPOSTOR,)),
    ("Kiss, marry, kill.", (KMK,)), ("kiss Mary kill", (KMK,)), ("KMK", (KMK,)),
    ("Can we play Kiss, Marry, Kill?", (KMK,)), ("How about would you rather?", (WYR,)),
    ("Would You Rather", (WYR,)), ("I want to play would you rather, please.", (WYR,)),
    ("number two", (KMK,)), ("2", (KMK,)), ("Option 3", (WYR,)), ("The first one.", (IMPOSTOR,)),
    ("One.", (IMPOSTOR,)), ("Um, okay, so the second one", (KMK,)),
    ("No, impostor.", (IMPOSTOR,)), ("That was fun! Let's do Impostor again.", (IMPOSTOR,)),
    ("Impostor! Would you rather!", (IMPOSTOR, WYR)), ("Impostor or Kiss, Marry, Kill", (IMPOSTOR, KMK))])
def test_hearing_a_pick(said, games):
    assert read_choice(said, GAMES) == games


@pytest.mark.parametrize("said", [
    "Impostor was so good last time", "I was the impostor twice", "not impostor", "two of us are late",
    "Would you rather play impostor or kiss marry kill?", "I don't know, what do you want?", "four",
    "give me one second", "first we need Ana", "I'd kill for a pizza", "", None, "...", "menu"])
def test_chatter_picks_nothing(said):
    assert read_choice(said, GAMES) is None


@pytest.mark.parametrize("said", ["We're done.", "DONE", "Okay, we\u2019re good.", "Bye!",
                                  "that's all for tonight"])
def test_done(said):
    assert read_choice(said, GAMES) == "done"


def test_numbers_are_the_ones_on_screen():
    assert read_choice("two", (KMK, WYR)) == (WYR,)
    assert read_choice("three", (KMK, WYR)) is None


@pytest.mark.parametrize("said, back", [
    ("go back", True), ("Let's go back to the menu.", True), ("Menu!", True), ("Wrong game.", True),
    ("Oh no, wrong game!", True), ("Can we play a different game?", True), ("back to the menu", True),
    ("I'd go back in time", False), ("go back to sleep", False), ("another game", False),
    ("what's on the menu tonight", False), ("Ana 5550000001", False), (None, False)])
def test_asking_for_the_menu(said, back):
    assert wants_menu(said) is back


# ---- asking -----------------------------------------------------------------------------------


class Call:
    """The group says `talk`, one piece at a time, then keeps silent."""

    def __init__(self, *talk):
        self.talk, self.said = list(talk), []

    async def say(self, line):
        self.said.append(line)

    async def receive(self, player, kind, source):
        assert (player, kind, source) == (None, "discussion", "voice")
        if self.talk:
            return self.talk.pop(0)
        await asyncio.Event().wait()


def choose(call, menu=None, **options):
    return asyncio.run(asyncio.wait_for(host_menu.choose(
        menu or Menu(), call, script.WELCOME, **{"poll": 0.001, "remind": 60, **options}), 5))


def test_a_pick_out_loud():
    call = Call("What do we want?", "Impostor was fun last time", None, "Let's play Kiss, Marry, Kill!")
    assert choose(call) is KMK and call.said == [script.WELCOME]


def test_two_at_once_are_asked_about():
    call = Call("Impostor! Would you rather!", "would you rather")
    assert choose(call) is WYR
    assert call.said == [script.WELCOME, "I heard Impostor and Would You Rather. Which one?"]


def test_done_at_the_menu():
    assert choose(Call("we're done")) is None


def test_one_reminder_then_the_menu_just_stays_up():
    async def quiet():
        menu, call = Menu(), Call()
        asking = asyncio.ensure_future(
            host_menu.choose(menu, call, script.WELCOME, poll=0.001, remind=0.01))
        await asyncio.sleep(0.15)
        assert not asking.done()
        session = GameSession(menu)
        await handle_text(session, "0009", "3")
        return await asyncio.wait_for(asking, 2), call.said
    assert asyncio.run(quiet()) == (WYR, [script.WELCOME, script.REMINDER])


def test_leaving_by_text_at_the_menu():
    async def leave():
        session = GameSession(Menu())
        session.phones = dict(ROSTER)
        assert await handle_text(session, "0002", "LEAVE GAME") == LEFT_REPLY
        assert await handle_text(session, "0009", "LEAVE GAME") is None
        return session.phones
    assert list(asyncio.run(leave())) == ["Ana", "Cy"]


# ---- the screen ----------------------------------------------------------------------------------


@pytest.mark.parametrize("by_text", [True, False])
def test_the_screen_says_how_to_leave_in_one_line(by_text):
    foot = host_menu.screen(Menu(), by_text).page.foot
    assert "we're done" in foot and ("text" in foot) is by_text
    assert len(pages.fitted(ImageDraw.Draw(Image.new("RGB", (9, 9))), foot, 480, 40, 32)[1]) == 1
    assert not any("done" in line for line in (script.WELCOME, script.NEXT, script.REMINDER))


@pytest.mark.parametrize("count", [1, 2, 3, 5])
def test_the_menu_draws_inside_the_square_a_group_call_shows(count):
    games = (GAMES + GAMES)[:count]
    page = host_menu.screen(Menu(games), by_text=True).page
    blank, image = visualizer.backdrop(), pages.draw_page(visualizer.backdrop(), page)
    side = (visualizer.WIDTH - visualizer.HEIGHT) // 2
    for box in ((0, 0, side, 540), (960 - side, 0, 960, 540)):
        assert image.crop(box).tobytes() == blank.crop(box).tobytes()
    assert [row[0] for row in page.rows] == [str(n + 1) for n in range(count)]


def test_the_tile_goes_from_the_menu_to_a_mascot_and_back(monkeypatch):
    drawn = []
    real = visualizer.draw_mascot
    monkeypatch.setattr(visualizer, "draw_mascot",
                        lambda mascot, *a: (drawn.append(mascot.who.name), real(mascot, *a))[1])
    now = [0.0]
    stage = visualizer.Stage(None, visualizer.Meter(), clock=lambda: now[0])

    def frames(count=20):
        drawn.clear()
        for _ in range(count):
            now[0] += 1 / 30
            frame = stage.frame()
        return bytes(frame.data), set(drawn)
    mood = lambda: host_menu.screen(Menu())  # noqa: E731
    stage.become(mascots.MELLOW, mood)
    menu, seen = frames()
    assert seen == set()
    stage.become(mascots.pick("kiss marry kill"), lambda: visualizer.Scene())
    assert frames()[1] == {"Smooch"}
    stage.become(mascots.MELLOW, mood)
    assert frames() == (menu, set())


# ---- a whole evening: the real host, texts and voice handling, and three phones ---------------------


class Evening:
    """Players who sign up, play and answer by themselves. `picks` is what they say at each
    menu, and then they are done. `habits[kind]` replaces what they do in that game."""

    def __init__(self, monkeypatch, tmp_path, picks, *, names=("Ana", "Ben", "Cy"), habits=None,
                 store=None, left=lambda: 900):
        for name in ("ANTHROPIC_API_KEY", "HOST_VOICE", "WYR_PACK", "KMK_FIELD"):
            monkeypatch.delenv(name, raising=False)
        for name in ("PAIR_HISTORY", "KMK_HISTORY"):
            monkeypatch.setenv(name, str(tmp_path / name))
        monkeypatch.setattr(host_agent, "MASCOT", None)
        monkeypatch.setattr(host_agent, "ELEVEN_VOICE_ID", None)
        monkeypatch.setattr(host_agent, "VoiceCall", partial(VoiceCall, settle=0.001))
        monkeypatch.setattr(host_agent, "line_direction", lambda: None)
        monkeypatch.setattr(host_menu, "POLL", 0.001)
        monkeypatch.setattr("facetime.would_you_rather.SPLIT_SECONDS", 0.001)
        monkeypatch.setattr(host_menu, "EAR", 0.002)

        async def nap(_seconds):
            await asyncio.sleep(0.0005)
        starts = host_agent.STARTS
        monkeypatch.setattr(host_agent, "STARTS", {
            "impostor": lambda *a, **o: starts["impostor"](*a, sleep=nap, **o),
            "kiss marry kill": lambda *a, **o: starts["kiss marry kill"](*a, sleep=nap, **o),
            "would you rather": starts["would you rather"]})
        monkeypatch.setattr("facetime.host.WORD_PAUSE", 0.001)
        monkeypatch.setattr(host_agent, "WORD_PAUSE", 0.001)
        self.voices = Voices()
        self.voices.tts = SimpleNamespace(update_options=self.voice_changed)
        self.voice_of, self.looks, self.texts = [], [], []
        self.stage = SimpleNamespace(become=self.became, follow=lambda mood: None)
        self.messenger = AsyncMock()
        self.messenger.new_inbound.side_effect = self.inbox
        self.names, self.picks, self.habits = names, list(picks), habits or {}
        self.table = host_agent.Table(
            None, self.voices, SimpleNamespace(volume=0.0),
            SimpleNamespace(update_options=lambda **_: None), self.stage, self.messenger,
            dict(ROSTER), None, store, left=left, who=mascots.MELLOW,
            speaker=mascots.MELLOW)
        self.count, self.played, self.joins, self.asked = 0, [], [], None

    def voice_changed(self, voice_id):
        self.voice_of.append(voice_id)

    def became(self, who, mood):
        self.looks.append(who)

    @property
    def said(self):
        return self.voices.said

    async def inbox(self):
        texts, self.texts = self.texts, []
        return texts

    def text(self, name, words):
        self.count += 1
        self.texts.append(Inbound(str(self.count), ROSTER[name][-4:], words, f"{self.count:09}"))

    async def live(self):
        """What the players do, over and over, until the call is over."""
        menu = None
        while True:
            await asyncio.sleep(0.002)
            if self.texts or "user_state_changed" not in self.voices.heard:
                continue
            table, game = self.table, self.table.session.game
            if table.kind == "menu":
                if game is not menu and game.phase is Phase.OPEN and self.listening:
                    menu = game
                    self.voices.speak(self.picks.pop(0) if self.picks else "We're done.")
                continue
            if not self.played or self.played[-1] is not game:
                self.played.append(game)
            self.habits.get(table.kind, getattr(self, table.kind.replace(" ", "_")))(game)

    @property
    def listening(self):
        """The host has finished its line and is waiting for a voice."""
        handler = self.voices.heard["user_state_changed"].__self__
        return not handler._prompting and bool(handler._open or handler._discussion)

    def sign_up(self, game):
        for name in self.names:
            if name not in game.players:
                self.joins.append((self.table.kind, name))
                self.text(name, "hi")

    def no_thanks(self):
        if self.listening:
            self.voices.speak("No, we're done.")

    def impostor(self, game):
        phase = game.phase.value
        if phase == "lobby":
            self.sign_up(game)
        elif phase == "clues" and game.current_speaker:
            self.text(game.current_speaker, "sunny")
        elif phase == "interrogation" and self.listening:
            self.voices.speak("It just felt right to me.")
        elif phase == "decision":
            for name in game.players:
                if name not in game.decisions:
                    self.text(name, "vote")
        elif phase == "discussion":
            self.text(game.players[0], "VOTE")
        elif phase == "voting":
            for name in game.players:
                if name not in game.votes:
                    self.text(name, next(p for p in ("Ben", "Ana") if p != name))
        elif phase == "reveal":
            self.no_thanks()

    def kiss_marry_kill(self, game):
        phase = game.phase.value
        if phase == "lobby":
            self.sign_up(game)
        elif phase == "picks":
            for name in game.pending:
                self.text(name, "1 2 3")
        elif phase == "result":
            self.no_thanks()

    def would_you_rather(self, game):
        if self.listening and game.menu is not None and game.menu is not self.asked:
            self.asked = game.menu
            self.voices.speak("Deep.")
        if self.listening and game.phase is Card.TALKING:
            self.voices.speak("Next." if game.card < 2 else "We're done.")

    async def run(self, seconds=25):
        polling = asyncio.ensure_future(poll_current(self.table.texts, self.messenger, 0.001))
        living = asyncio.ensure_future(self.live())
        try:
            return await asyncio.wait_for(self.table.evening(), seconds)
        finally:
            for task in (polling, living):
                task.cancel()
            gone = await asyncio.gather(polling, living, return_exceptions=True)
            assert all(isinstance(g, asyncio.CancelledError) for g in gone), gone


def kinds(evening):
    return [type(game) for game in evening.played]


def test_three_games_in_a_row(monkeypatch, tmp_path):
    store = tmp_path / "game.json"
    evening = Evening(monkeypatch, tmp_path, store=store,
                      picks=["Let's play Impostor.", "number two", "Would you rather!"])
    asyncio.run(evening.run())
    said = evening.said
    assert kinds(evening) == [Game, KissMarryKill, WouldYouRather]
    assert evening.played[0].result and evening.played[1].result and evening.played[2].card == 2
    assert said[0] == script.WELCOME and said[-1] == script.GOODBYE
    assert said.count(script.NEXT) == 3
    for game in GAMES:
        assert script.starting(game) in said
    # Nobody signs up twice, and no game says goodbye.
    assert evening.joins == [("impostor", name) for name in ("Ana", "Ben", "Cy")]
    assert shared.still_here(["Ana", "Ben", "Cy"]) in said
    assert shared.goodbye() not in said and said.count(shared.back_to_menu()) == 2
    # Every game has its own mascot and voice, and the menu gets the plain ones back.
    assert [who.name for who in evening.looks] == ["Smooch", "Mellow", "Scampi", "Mellow"]
    # Would You Rather is in the menu's own voice.
    assert evening.voice_of == [mascots.pick("kiss marry kill").voice, mascots.MELLOW.voice]
    assert "Which pack?" in said and "Deep it is!" in said
    assert json.loads(store.read_text())["game"]["phase"] == "ended"


def test_the_same_game_twice_starts_from_zero_and_skips_the_rules(monkeypatch, tmp_path):
    from game.kmk import script as kmk_script
    evening = Evening(monkeypatch, tmp_path, ["Kiss, marry, kill.", "Kiss, marry, kill."])
    evening.table.veterans = ()
    asyncio.run(evening.run())
    first, second = evening.played
    assert first.game_number == second.game_number == 1
    assert evening.said.count(kmk_script.RULES) == evening.said.count(kmk_script.rules_known()) == 1


@pytest.mark.parametrize("by", ["text", "voice"])
def test_going_back_during_the_sign_up_keeps_who_is_in(by, monkeypatch, tmp_path):
    def regret(game):
        if "Ana" not in game.players:
            return evening.text("Ana", "hi")
        if by == "text":
            evening.text("Ben", "go back")
        elif evening.listening:
            evening.voices.speak("Wait.")
            evening.voices.speak("Wrong game!")
    evening = Evening(monkeypatch, tmp_path, ["Impostor", "Kiss, marry, kill"],
                      habits={"impostor": regret})
    asyncio.run(evening.run())
    assert kinds(evening) == [Game, KissMarryKill]
    assert evening.played[0].result is None and evening.played[1].result
    assert script.ANOTHER in evening.said and shared.still_here(["Ana"]) in evening.said
    assert ("kiss marry kill", "Ana") not in evening.joins


@pytest.mark.parametrize("by", ["text", "voice"])
def test_going_back_from_a_card_to_the_packs_and_from_there_to_the_games(by, monkeypatch, tmp_path):
    def leave(game):
        if game.phase is Card.TALKING and evening.listening:
            evening.voices.speak("Next." if game.card == 0 else "Go back.")
        elif game.card == 0:
            evening.would_you_rather(game)
        elif game.menu is not None and evening.listening:
            if by == "text":
                evening.text("Ana", "go back")
            else:
                evening.voices.speak("Go back.")
    evening = Evening(monkeypatch, tmp_path, ["three"], habits={"would you rather": leave})
    asyncio.run(evening.run())
    assert evening.said.count("Which pack?") == 2
    assert evening.played[0].card == 1 and evening.said[-2:] == [script.ANOTHER, script.GOODBYE]


def test_go_back_means_nothing_once_the_game_is_on(monkeypatch, tmp_path):
    def stubborn(game):
        if game.phase.value == "picks":
            evening.text("Ana", "go back")
        evening.kiss_marry_kill(game)
    evening = Evening(monkeypatch, tmp_path, ["two"], habits={"kiss marry kill": stubborn})
    asyncio.run(evening.run())
    assert evening.played[0].result and script.ANOTHER not in evening.said


def test_too_few_players_go_back_to_the_menu(monkeypatch, tmp_path):
    evening = Evening(monkeypatch, tmp_path, ["Impostor", "Would you rather"], names=("Ana", "Ben"))
    asyncio.run(evening.run())
    assert kinds(evening) == [Game, WouldYouRather]
    assert "I have only 2, and we need at least 3 to play. Back to the menu!" in evening.said
    assert not any("call me back" in line for line in evening.said)


def test_too_many_players_are_told_and_pick_again(monkeypatch, tmp_path):
    evening = Evening(monkeypatch, tmp_path, ["Kiss, marry, kill", "three"])
    evening.table.signed_up = {f"Player {n}": f"+1555000100{n}" for n in range(5)}
    asyncio.run(evening.run())
    assert kinds(evening) == [WouldYouRather] and script.too_many(KMK, 5) in evening.said


@pytest.mark.parametrize("left, offered", [
    (900, [IMPOSTOR, KMK, WYR]), (400, [KMK, WYR]), (120, [WYR]), (30, [])])
def test_only_games_that_still_fit_are_offered(left, offered, monkeypatch, tmp_path):
    evening = Evening(monkeypatch, tmp_path, [], left=lambda: left)
    assert [game for game in GAMES if evening.table.fits(game.kind)] == offered


def test_running_out_of_time(monkeypatch, tmp_path):
    left = [900]
    evening = Evening(monkeypatch, tmp_path, ["Impostor", "Would you rather"], left=lambda: left[0])
    play = evening.would_you_rather

    def slowly(game):
        left[0] = 30
        play(game)
    evening.habits["would you rather"] = slowly

    def too_late(line, *_, real=evening.voices.say, **options):
        if line == script.WELCOME:
            left[0] = 300  # they talked for ten minutes before picking
        return real(line, **options)
    evening.voices.say = too_late
    asyncio.run(evening.run())
    assert script.too_late(IMPOSTOR) in evening.said
    assert kinds(evening) == [WouldYouRather] and evening.said[-1] == script.NO_TIME


def test_a_restarted_host_goes_on_with_the_game_then_shows_the_menu(monkeypatch, tmp_path):
    from tests.test_kmk_game import table
    from game.kmk import script as kmk_script
    store = tmp_path / "game.json"
    session = GameSession(table("Ana", "Ben", "Cy"), store=store)
    session.phones = dict(ROSTER)
    asyncio.run(session.run(lambda g: None))
    evening = Evening(monkeypatch, tmp_path, ["Impostor"], store=store)
    asyncio.run(evening.run())
    assert evening.said[0] == kmk_script.back_mid_round() and script.WELCOME not in evening.said
    assert kinds(evening) == [KissMarryKill, Game] and evening.joins == []


def test_a_host_that_restarted_during_the_sign_up_shows_the_menu(monkeypatch, tmp_path):
    store = tmp_path / "game.json"
    asyncio.run(GameSession(Game(), store=store).join("Ana", ROSTER["Ana"]))
    evening = Evening(monkeypatch, tmp_path, [], store=store)
    asyncio.run(evening.run())
    assert evening.said == [script.WELCOME, script.GOODBYE]
    assert evening.table.signed_up == {"Ana": ROSTER["Ana"]}


def test_a_voice_that_cannot_change_does_not_stop_the_game(monkeypatch, tmp_path, caplog):
    evening = Evening(monkeypatch, tmp_path, ["two"])
    evening.voices.tts = None
    asyncio.run(evening.run())
    assert kinds(evening) == [KissMarryKill] and "could not change" in caplog.text


# ---- the worker ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("game, first, menu", [
    ("menu", script.WELCOME, True), ("wyr", "Would you rather ", False)])
def test_the_worker_opens_on_the_menu_unless_told_which_game(game, first, menu, monkeypatch, tmp_path):
    from tests.test_host_agent import FakeAgentSession, FakeJob

    for name in ("PLAYERS_FILE", "GAME_STORE", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("WYR_PACK", "deep")
    monkeypatch.setattr(host_agent, "GAME", game)
    monkeypatch.setattr(host_agent, "MASCOT", None)
    monkeypatch.setattr(host_agent, "host_stt", lambda: None)
    monkeypatch.setattr(host_agent, "host_tts", lambda who: None)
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
    monkeypatch.setattr("facetime.turns.TurnCall.receive", AsyncMock(return_value="we're done"))
    job = FakeJob([])

    async def call():
        await asyncio.wait_for(host_agent.run_call(job), 10)
        await job.finish()
    asyncio.run(call())
    assert said[0].startswith(first) and (script.GOODBYE in said) is menu
    assert bool(tile.await_args.kwargs["mood"]().page.rows) is menu


def test_menu_is_what_you_get_without_choosing_and_it_is_installed():
    assert host_agent.chosen_game("menu") == "menu"
    assert '"game.menu", ' in (Path(__file__).parent.parent / "pyproject.toml").read_text()


def test_a_long_name_still_fits_a_row():
    draw = ImageDraw.Draw(Image.new("RGB", (9, 9)))
    assert pages.fitted(draw, "How Well Do You Know Me", 340, 58, 46)[0] >= 26
    long = Listing("x", "How Well Do You Know Me", 2, 2, "x")
    pages.draw_page(visualizer.backdrop(), host_menu.screen(Menu((*GAMES, long))).page)
