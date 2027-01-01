import asyncio
import random
from unittest.mock import AsyncMock

import pytest
from livekit import rtc

import game
from app.session import GameSession
from facetime import host_agent, mascots

pytestmark = pytest.mark.asyncio
PHONES = {"Ana": "+15550000001", "Ben": "+15550000002", "Cy": "+15550000003"}


async def started():
    session = GameSession()
    for name, phone in PHONES.items():
        await session.join(name, phone)
    await session.run(lambda g: g.start_game(game.WordPair("Candy", "Mint", "Gum")))
    return session


async def test_the_clues_start_after_a_short_pause_with_no_replies():
    session, messenger, call, pause = await started(), AsyncMock(), AsyncMock(), AsyncMock()
    await host_agent.texted_words(session, messenger, sleep=pause)(
        session.game, call, session.run)
    assert messenger.send_card.await_count == 3
    assert [c.args[0] for c in call.say.await_args_list] == [game.script.words_sent()]
    pause.assert_awaited_once_with(host_agent.WORD_PAUSE)
    assert session.game.phase == game.Phase.CLUES


async def test_a_game_that_ends_during_the_pause_is_left_alone():
    session = await started()

    async def pause(_):
        await session.leave(session.game.impostor)
    await host_agent.texted_words(session, AsyncMock(), sleep=pause)(
        session.game, AsyncMock(), session.run)
    assert session.game.phase == game.Phase.REVEAL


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


async def test_the_next_call_gets_a_different_word_pair(tmp_path, monkeypatch):
    """CHE-31: a quick game is one game per call, so the pairs played must
    outlive the call (PAIR_HISTORY), or the same pair comes back."""
    monkeypatch.setenv("PAIR_HISTORY", str(tmp_path / "played_pairs.json"))
    pairs = []
    for _ in range(3):  # three calls, each with a fresh worker and the same seed
        pick_pair, _, _ = host_agent.claude_helpers(None, random.Random(1), host_agent.played_pairs())
        pairs.append(frozenset(((p := await pick_pair()).common, p.odd)))
    assert len(set(pairs)) == 3
    assert len(host_agent.played_pairs().pairs) == 3


async def test_a_finished_saved_game_starts_fresh_on_the_next_call(tmp_path):
    store = tmp_path / "game.json"
    old = GameSession(store=store)
    for name, phone in PHONES.items():
        await old.join(name, phone)
    await old.run(lambda g: g.end_session())  # the last call ended
    session = host_agent.open_session(store)
    assert session.game.phase == game.Phase.LOBBY and session.game.players == []


async def test_a_saved_game_in_progress_is_resumed(tmp_path):
    store = tmp_path / "game.json"
    old = GameSession(store=store)
    for name, phone in PHONES.items():
        await old.join(name, phone)
    await old.run(lambda g: g.start_game(game.WordPair("Candy", "Mint", "Gum")))
    session = host_agent.open_session(store)
    assert session.game.phase == game.Phase.WORDS and session.phone_of("Ana")


def test_a_new_session_uses_the_chosen_format(tmp_path, monkeypatch):
    monkeypatch.setattr(host_agent, "GAME_FORMAT", "quick")
    assert host_agent.open_session(None).game.format == game.QUICK
    assert host_agent.open_session(tmp_path / "game.json").game.format == game.QUICK


def test_calls_use_the_full_game_and_a_15_minute_limit_by_default():
    """CHE-32: Chert calls last up to 15 minutes since Dec 27."""
    import os

    if not os.environ.get("GAME_FORMAT"):
        assert host_agent.GAME_FORMAT == "full"
        assert host_agent.game_format() == game.FULL
    if not os.environ.get("CALL_LIMIT"):
        assert host_agent.CALL_LIMIT == 900


def test_game_format_picks_quick_and_falls_back_to_full():
    assert host_agent.game_format("full") == game.FULL
    assert host_agent.game_format(" Quick ") == game.QUICK
    assert host_agent.game_format("marathon") == game.FULL


async def test_a_finished_saved_game_starts_fresh_in_the_chosen_format(tmp_path):
    store = tmp_path / "game.json"
    old = GameSession(store=store)  # a full game from an earlier call
    await old.run(lambda g: g.end_session())
    session = host_agent.open_session(store, game.QUICK)
    assert session.game.format == game.QUICK and session.game.phase == game.Phase.LOBBY


async def test_a_resumed_game_keeps_its_saved_format(tmp_path):
    store = tmp_path / "game.json"
    old = GameSession(game.Game(format=game.FULL), store=store)
    for name, phone in PHONES.items():
        await old.join(name, phone)
    await old.run(lambda g: g.start_game(game.WordPair("Candy", "Mint", "Gum")))
    session = host_agent.open_session(store, game.QUICK)
    assert session.game.format == game.FULL and session.game.phase == game.Phase.WORDS


def test_claude_calls_are_bounded_for_a_live_call(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    client = host_agent.claude()
    assert client.timeout <= 10 and client.max_retries <= 1


class FakeVoiceSession:
    def __init__(self):
        self.handlers = {}

    def on(self, name, fn):
        self.handlers[name] = fn

    def off(self, name, fn):
        self.handlers.pop(name, None)

    def close(self):
        self.handlers["close"](object())


async def test_a_hang_up_mid_game_stops_the_host_quietly():
    voice = FakeVoiceSession()
    reached = []

    async def game_forever():
        await asyncio.sleep(3600)
        reached.append(True)

    run = asyncio.ensure_future(host_agent.until_closed(voice, game_forever()))
    await asyncio.sleep(0)
    voice.close()
    assert await run is None and not reached
    assert voice.handlers == {}


async def test_a_finished_game_returns_its_result():
    async def done():
        return "result"
    assert await host_agent.until_closed(FakeVoiceSession(), done()) == "result"


async def test_job_shutdown_still_cancels_the_host():
    voice = FakeVoiceSession()
    run = asyncio.ensure_future(host_agent.until_closed(voice, asyncio.sleep(3600)))
    await asyncio.sleep(0)
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run


def refusing(*phones):
    """A messenger whose private texts to these numbers fail."""
    from imessage.client import ChertError

    async def send_card(phone, picture, text):
        if phone in phones:
            raise ChertError(422, "recipient_not_joined", "not joined")
    messenger = AsyncMock()
    messenger.send_card.side_effect = send_card
    return messenger


async def test_a_player_who_cannot_be_texted_sits_out_and_the_host_says_so():
    session = GameSession()
    for name, phone in {**PHONES, "Dee": "+15550000004"}.items():
        await session.join(name, phone)
    await session.run(lambda g: g.start_game(game.WordPair("Candy", "Mint", "Gum")))
    crew = next(p for p in session.game.players if p != session.game.impostor)
    call = AsyncMock()
    deliver = host_agent.texted_words(session, refusing(session.phone_of(crew)),
                                      pause=0)
    await deliver(session.game, call, session.run)
    said = [c.args[0] for c in call.say.await_args_list]
    assert said[0] == game.script.sat_out([crew])
    assert said[1] == game.script.words_sent()
    assert crew not in session.game.players and len(session.game.players) == 3
    assert session.game.phase == game.Phase.CLUES
    assert session.phone_of(crew)  # still in the session for the next game


async def test_when_the_impostor_cannot_be_texted_the_host_does_not_wait_for_replies():
    session = await started()
    impostor = session.game.impostor
    call = AsyncMock()
    deliver = host_agent.texted_words(session, refusing(session.phone_of(impostor)),
                                      pause=0)
    await deliver(session.game, call, session.run)
    assert [c.args[0] for c in call.say.await_args_list] == [game.script.sat_out([impostor])]
    assert session.game.phase == game.Phase.REVEAL


async def test_turn_time_claude_calls_do_not_retry(monkeypatch):
    """Questions and the story are waited on in silence: one timeout, no retry."""
    from game import script, words
    seen = {}
    monkeypatch.setattr(words, "choose_pair",
                        lambda rng, client, **_: seen.setdefault("pair", client) and game.WordPair("Candy", "Mint", "Gum"))
    monkeypatch.setattr(script, "interrogation_questions",
                        lambda g, client: seen.setdefault("questions", client) and [])
    monkeypatch.setattr(script, "reveal_story", lambda r, client: seen.setdefault("story", client) and "")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setenv("WORD_PAIRS", "claude")
    pick_pair, questions, story = host_agent.claude_helpers(host_agent.claude(), random.Random(1))
    session = await started()
    await pick_pair(); await questions(session.game); await story(None)
    assert seen["pair"].max_retries == host_agent.CLAUDE_RETRIES
    assert seen["questions"].max_retries == 0 and seen["story"].max_retries == 0
    assert seen["questions"].timeout == host_agent.CLAUDE_TIMEOUT
    assert seen["story"].timeout == host_agent.STORY_TIMEOUT


@pytest.mark.parametrize("setting, asks_claude", [(None, False), ("bank", False), ("claude", True), ("Claude", True)])
async def test_word_pairs_come_from_the_bank_unless_claude_is_asked(monkeypatch, setting, asks_claude):
    """CHE-48: the curated bank by default, even with a Claude key."""
    from game import words
    seen = []
    monkeypatch.setattr(words, "choose_pair",
                        lambda rng, client, **_: seen.append(client) or game.WordPair("Candy", "Mint", "Gum"))
    if setting is None:
        monkeypatch.delenv("WORD_PAIRS", raising=False)
    else:
        monkeypatch.setenv("WORD_PAIRS", setting)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    pick_pair, _, _ = host_agent.claude_helpers(host_agent.claude(), random.Random(1))
    await pick_pair()
    assert (seen[0] is not None) == asks_claude


# ---- the call ends from the room side (Chert ends the call) -----------------


class FakeRoom:
    """Just the parts of rtc.Room that until_closed uses."""
    def __init__(self, connected=True):
        self.handlers = {}
        self.connected = connected

    def on(self, name, fn):
        self.handlers[name] = fn

    def off(self, name, fn):
        self.handlers.pop(name, None)

    def isconnected(self):
        return self.connected

    def disconnect(self):
        self.connected = False
        self.handlers["disconnected"]("ROOM_DELETED")


async def test_the_room_dropping_mid_game_stops_the_host_quietly():
    # Dec 18: Chert ended the call at its 5-minute cap, the room went away and
    # the voice session never closed, so LiveKit force-cancelled the host.
    voice, room = FakeVoiceSession(), FakeRoom()
    reached = []

    async def game_forever():
        await asyncio.sleep(3600)
        reached.append(True)

    run = asyncio.ensure_future(host_agent.until_closed(voice, game_forever(), room=room))
    await asyncio.sleep(0)
    room.disconnect()
    assert await asyncio.wait_for(run, 1) is None and not reached
    assert voice.handlers == {} and room.handlers == {}


async def test_a_room_that_already_dropped_stops_the_host_at_once():
    run = host_agent.until_closed(FakeVoiceSession(), asyncio.sleep(3600),
                                  room=FakeRoom(connected=False))
    assert await asyncio.wait_for(run, 1) is None


async def test_a_finished_game_with_a_room_returns_its_result_and_unhooks():
    voice, room = FakeVoiceSession(), FakeRoom()

    async def done():
        return "result"
    assert await host_agent.until_closed(voice, done(), room=room) == "result"
    assert voice.handlers == {} and room.handlers == {} and room.connected


async def test_a_hang_up_still_stops_the_host_when_a_room_is_watched():
    voice, room = FakeVoiceSession(), FakeRoom()
    run = asyncio.ensure_future(host_agent.until_closed(voice, asyncio.sleep(3600), room=room))
    await asyncio.sleep(0)
    voice.close()
    assert await asyncio.wait_for(run, 1) is None
    assert room.handlers == {}


async def test_job_shutdown_still_cancels_the_host_when_a_room_is_watched():
    run = asyncio.ensure_future(host_agent.until_closed(
        FakeVoiceSession(), asyncio.sleep(3600), room=FakeRoom()))
    await asyncio.sleep(0)
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run


async def test_a_late_room_drop_after_the_game_ended_changes_nothing():
    voice, room = FakeVoiceSession(), FakeRoom()

    async def done():
        return "result"
    assert await host_agent.until_closed(voice, done(), room=room) == "result"
    assert "disconnected" not in room.handlers  # unhooked: a later drop can't reach it


# ---- player names as speech-to-text hints ------------------------------------


class FakeSTT:
    def __init__(self, fail=False):
        self.updates = []
        self.fail = fail

    def update_options(self, *, extra=None, keyterms=None):
        if self.fail:
            raise RuntimeError("gateway refused")
        self.updates.append(extra or {"keyterm": keyterms})


async def test_names_said_by_voice_become_keyterms_as_they_are_added():
    state, stt = game.Game(), FakeSTT()
    act = host_agent.hint_names(stt, state, host_agent_direct(state))
    assert stt.updates == []  # nobody yet: nothing to send
    await act(lambda g: g.add_player("Ana"))
    await act(lambda g: g.add_player("Max"))
    assert stt.updates == [{"keyterm": ["Ana"]}, {"keyterm": ["Ana", "Max"]}]


async def test_a_players_json_roster_is_hinted_before_the_first_action():
    session = await started()
    stt = FakeSTT()
    host_agent.hint_names(stt, session.game, session.run)
    assert stt.updates == [{"keyterm": ["Ana", "Ben", "Cy"]}]


async def test_actions_that_keep_the_roster_send_nothing_new():
    session = await started()
    stt = FakeSTT()
    act = host_agent.hint_names(stt, session.game, session.run)
    await act(lambda g: g.close_confirmations())
    await act(lambda g: g.record_clue(g.order[0], "sweet"))
    assert len(stt.updates) == 1


async def test_a_player_sitting_out_is_dropped_from_the_hints():
    session = await started()
    stt = FakeSTT()
    act = host_agent.hint_names(stt, session.game, session.run)
    keep = [p for p in session.game.players if p != session.game.impostor][:1]
    gone = [p for p in session.game.players if p != session.game.impostor and p not in keep]
    await act(lambda g: g.remove_player(gone[0]))
    assert stt.updates[-1] == {"keyterm": [p for p in ["Ana", "Ben", "Cy"] if p != gone[0]]}


async def test_a_failed_hint_never_stops_the_game(caplog):
    state, stt = game.Game(), FakeSTT(fail=True)
    act = host_agent.hint_names(stt, state, host_agent_direct(state))
    assert await act(lambda g: g.add_player("Ana")) == "Ana"  # result passed through
    assert state.players == ["Ana"]
    assert "could not give the player names" in caplog.text


async def test_hints_keep_game_errors_and_results_unchanged():
    state, stt = game.Game(), FakeSTT()
    act = host_agent.hint_names(stt, state, host_agent_direct(state))
    await act(lambda g: g.add_player("Ana"))
    with pytest.raises(game.GameError):
        await act(lambda g: g.add_player("ana"))  # same name rule as before
    assert await act(lambda g: len(g.players)) == 1
    assert stt.updates == [{"keyterm": ["Ana"]}]


async def test_hints_do_not_change_how_votes_match_names():
    from facetime.answers import roster_name

    # The fix is better hearing, not looser matching (docs/RULES.md).
    assert roster_name("Matt.", ["Anna", "Max"]) is None
    assert roster_name("Maths.", ["Anna", "Max"]) is None
    assert roster_name("Max.", ["Anna", "Max"]) == "Max"


async def test_replay_with_hints_and_a_watched_room_plays_two_games():
    from facetime.host import host_session

    state, stt = game.Game(), FakeSTT()
    voice, room = FakeVoiceSession(), FakeRoom()
    names = iter(["Ana", "Ben", "Max"])
    again = iter(["play again", "we're done"])

    def reply(player, kind, source):
        return {"count": "three", "confirmation": "yes", "decision": "guess",
                "again": next(again) if kind == "again" else None,
                "name": next(names) if kind == "name" else None,
                "vote": "Ana" if player != "Ana" else "Ben"}.get(kind) or "sweet"
    call = AsyncMock()
    call.receive.side_effect = reply

    async def words(g, c, a):
        await a(lambda x: x.close_confirmations())
    pair = AsyncMock(side_effect=[game.WordPair("Candy", "Mint", "Gum"),
                                  game.WordPair("Apps", "Hulu", "Netflix")])
    result = await host_agent.until_closed(voice, host_session(
        state, call, pick_pair=pair, deliver_words=words,
        questions=AsyncMock(return_value=[]), act=host_agent.hint_names(
            stt, state, host_agent_direct(state)),
        sleep=AsyncMock()), room=room)
    assert result.game_number == 2 and state.phase == game.Phase.ENDED
    assert stt.updates[-1] == {"keyterm": ["Ana", "Ben", "Max"]}
    assert len(stt.updates) == 3  # one per name; replay doesn't resend
    assert voice.handlers == {} and room.handlers == {}


def host_agent_direct(state):
    from facetime.host import direct
    return direct(state)


def test_the_host_speaks_with_the_expressive_elevenlabs_voice_by_default(monkeypatch):
    from facetime import host_agent

    monkeypatch.delenv("HOST_VOICE", raising=False)
    monkeypatch.setattr(host_agent, "ELEVEN_MODEL", "eleven_v4_turbo")
    monkeypatch.setattr(host_agent, "ELEVEN_VOICE_ID", None)
    monkeypatch.setenv("ELEVEN_API_KEY", "test-key")  # no real key in CI; nothing is sent
    tts = host_agent.host_tts()
    assert type(tts).__name__ == "TTS"
    assert tts._opts.model == "eleven_v4_turbo"
    assert tts._opts.voice_id == mascots.MELLOW.voice
    assert tts._opts.voice_settings.stability == 0.5
    assert host_agent.line_direction()("Ben!").startswith("[")


def test_the_host_speaks_in_the_mascots_voice_unless_one_is_set_for_all(monkeypatch):
    from facetime import host_agent

    egg = mascots.pick("trivia")
    monkeypatch.delenv("HOST_VOICE", raising=False)
    monkeypatch.setenv("ELEVEN_API_KEY", "test-key")
    monkeypatch.setattr(host_agent, "ELEVEN_VOICE_ID", None)
    assert host_agent.host_tts(egg)._opts.voice_id == egg.voice
    assert host_agent.host_volume(egg) == egg.volume != 0
    monkeypatch.setattr(host_agent, "ELEVEN_VOICE_ID", "another")
    assert host_agent.host_tts(egg)._opts.voice_id == "another"
    assert host_agent.host_volume(egg) == 0  # the volume was for her own voice
    monkeypatch.setattr(host_agent, "ELEVEN_VOICE_ID", None)
    monkeypatch.setenv("HOST_VOICE", "cartesia")
    assert host_agent.host_volume(egg) == 0


async def test_every_line_the_host_speaks_gets_the_mascots_volume(monkeypatch):
    from facetime import host_agent

    quiet = rtc.AudioFrame(data=b"\x00\x10" * 480, sample_rate=24000, num_channels=1,
                           samples_per_channel=480)

    async def spoken(*_args):
        yield quiet
        yield quiet
    monkeypatch.setattr(host_agent.Agent.default, "tts_node", spoken)
    frames = [frame async for frame in host_agent.Host(6.0).tts_node(None, None)]
    assert len(frames) == 2 and all(frame.data[0] == pytest.approx(0x1000 * 2, rel=0.01) for frame in frames)
    assert [frame async for frame in host_agent.Host().tts_node(None, None)] == [quiet, quiet]


def test_a_voice_that_cannot_act_gets_no_directions(monkeypatch):
    from facetime import host_agent

    monkeypatch.delenv("HOST_VOICE", raising=False)
    monkeypatch.setattr(host_agent, "ELEVEN_MODEL", "eleven_flash_v2_5")
    assert host_agent.line_direction() is None
    monkeypatch.setattr(host_agent, "ELEVEN_MODEL", "eleven_v4_turbo")
    monkeypatch.setenv("HOST_VOICE", "cartesia")
    assert host_agent.line_direction() is None


def test_host_voice_cartesia_switches_back(monkeypatch):
    from facetime import host_agent

    monkeypatch.setenv("HOST_VOICE", "Cartesia")
    assert host_agent.host_tts() == "cartesia/sonic-3"


def test_the_host_listens_with_elevenlabs_by_default(monkeypatch):
    from facetime import host_agent

    monkeypatch.setattr(host_agent, "STT_MODEL", "scribe_v2_realtime")
    monkeypatch.setenv("ELEVEN_API_KEY", "test-key")  # no real key in CI; nothing is sent
    stt = host_agent.host_stt()
    assert "elevenlabs" in type(stt).__module__ and stt.capabilities.streaming
    assert stt._opts.server_vad["vad_silence_threshold_secs"] == 0.4


def test_names_reach_livekits_gateway_when_it_does_the_listening(monkeypatch):
    from facetime import host_agent

    monkeypatch.setattr(host_agent, "STT_MODEL", "deepgram/nova-3")
    seen = []

    class Gateway:
        def update_options(self, *, extra):
            seen.append(extra)
    state = game.Game()
    state.add_player("Ana")
    host_agent.hint_names(Gateway(), state, host_agent_direct(state))
    assert seen == [{"keyterm": ["Ana"]}]


# ---- leaving the call when the session is over (CHE-34) ----------------------


class FakeJob:
    """A JobContext that records what happens, and shuts down in LiveKit's order."""
    def __init__(self, events):
        self.events, self.callbacks, self.room = events, [], FakeRoom()

    async def connect(self, **_options):
        pass

    def add_shutdown_callback(self, callback):
        self.callbacks.append(callback)

    def shutdown(self, reason=""):
        self.events.append("shutdown")

    async def delete_room(self):
        self.events.append("room deleted")

    async def finish(self):
        """What LiveKit does once the job is told to stop, or crashed."""
        self.events.append("host left the room")
        await asyncio.gather(*(callback() for callback in self.callbacks))


class FakeAgentSession(FakeVoiceSession):
    def __init__(self, **_models):
        super().__init__()

    async def start(self, **_options):
        pass


@pytest.fixture
def a_call(monkeypatch):
    """`a_call(session)` is a job whose whole call is `session()`."""
    from types import SimpleNamespace

    for name in ("PLAYERS_FILE", "GAME_STORE", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(host_agent, "host_stt", lambda: None)
    monkeypatch.setattr(host_agent, "host_tts", lambda who: None)
    monkeypatch.setattr(host_agent, "AgentSession", FakeAgentSession)
    monkeypatch.setattr(host_agent, "observe", lambda *_: AsyncMock())
    monkeypatch.setattr(host_agent, "wait_for_bridge",
                        AsyncMock(return_value=SimpleNamespace(identity="chert-bridge-1")))
    monkeypatch.setattr(host_agent.visualizer, "start", AsyncMock(return_value=None))

    def ready_at_once(_room, greet):
        greet()
        return lambda: None
    monkeypatch.setattr(host_agent, "greet_on_bridge_ready", ready_at_once)

    def job(session):
        events = []

        async def play(*_args, **_options):
            return await session(events)
        monkeypatch.setattr(host_agent, "host_session", play)
        return FakeJob(events)
    return job


async def test_the_host_closes_the_room_only_after_the_last_goodbye(a_call):
    async def two_games(events):
        events += ["game 1", "play again", "game 2", "goodbye"]

    job = a_call(two_games)
    await host_agent.run_call(job)
    assert "room deleted" not in job.events  # not while the host may still be heard
    await job.finish()
    assert job.events == ["game 1", "play again", "game 2", "goodbye",
                          "shutdown", "host left the room", "room deleted"]


async def test_the_texts_are_told_who_is_on_the_tile(a_call, monkeypatch):
    sessions, real = [], host_agent.open_session

    def opened(*args, **options):
        sessions.append(real(*args, **options))
        return sessions[-1]
    monkeypatch.setattr(host_agent, "open_session", opened)
    monkeypatch.setattr(host_agent, "MASCOT", "egg")
    await host_agent.run_call(a_call(AsyncMock()))
    assert sessions[0].mascot == "egg"


async def test_a_crashed_game_still_closes_the_room(a_call):
    async def crash(_events):
        raise ValueError("broken game")

    job = a_call(crash)
    with pytest.raises(ValueError):
        await host_agent.run_call(job)
    await job.finish()
    assert job.events.count("room deleted") == 1


async def test_a_waiting_room_without_a_caller_is_left_to_chert(a_call, monkeypatch):
    job = a_call(AsyncMock())
    monkeypatch.setattr(host_agent, "wait_for_bridge",
                        AsyncMock(side_effect=host_agent.RoomClosed))
    await host_agent.entrypoint(job)
    await job.finish()
    assert "room deleted" not in job.events


@pytest.mark.parametrize("problem", ["error", "hangs"])
async def test_a_room_that_cannot_be_closed_does_not_break_the_shutdown(
        problem, monkeypatch, caplog):
    monkeypatch.setattr(host_agent, "CLOSE_ROOM_SECONDS", 0.01)

    class Job:
        async def delete_room(self):
            if problem == "error":
                raise RuntimeError("no connection")
            await asyncio.sleep(3600)

    await host_agent.close_room(Job())
    assert "could not close the room" in caplog.text
