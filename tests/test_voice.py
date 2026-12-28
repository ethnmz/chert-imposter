import asyncio
from types import SimpleNamespace as NS

import pytest

from facetime.host import ask
from facetime.voice import VoiceCall

pytestmark = pytest.mark.asyncio


class FakeSession:
    def __init__(self):
        self.handlers = {}
        self.said = []

    def on(self, event, fn):
        self.handlers.setdefault(event, []).append(fn)

    def off(self, event, fn):
        self.handlers[event].remove(fn)

    def emit(self, event, **kw):
        for fn in list(self.handlers.get(event, [])):
            fn(NS(**kw))

    def say(self, text, allow_interruptions, add_to_chat_ctx):
        assert allow_interruptions is False and add_to_chat_ctx is False
        self.said.append(text)

        async def done():
            pass
        return NS(wait_for_playout=done)

    def start_speech(self):
        self.emit("user_state_changed", old_state="listening", new_state="speaking")

    def end_speech(self):
        self.emit("user_state_changed", old_state="speaking", new_state="listening")

    def final(self, text):
        self.emit("user_input_transcribed", transcript=text, is_final=True)

    def interim(self, text):
        self.emit("user_input_transcribed", transcript=text, is_final=False)


async def opened():
    for _ in range(3):
        await asyncio.sleep(0)


async def test_directed_turn_joins_split_finals():
    s = FakeSession()
    voice = VoiceCall(s, settle=0.01)
    task = asyncio.create_task(ask(voice.call, "Ana", "clue", "Ana, your clue?"))
    await opened()
    s.start_speech()
    s.interim("sour")
    s.final("Sour")
    s.final("and chewy.")
    s.end_speech()
    assert await task == ("Sour and chewy.", "voice")
    assert s.said == ["Ana, your clue?"]


async def test_final_after_speech_end_still_counts():
    s = FakeSession()
    voice = VoiceCall(s, settle=0.01)
    task = asyncio.create_task(voice.call.receive("Ben", "vote", "voice"))
    await opened()
    s.start_speech()
    s.end_speech()
    s.final("Ana")
    assert await task == "Ana"


async def test_speech_started_before_turn_is_dropped_next_utterance_counts():
    s = FakeSession()
    voice = VoiceCall(s, settle=0.01)
    s.start_speech()  # crosstalk while the host was talking
    task = asyncio.create_task(voice.call.receive("Ana", "clue", "voice"))
    await opened()
    s.final("I think it's Ben")
    s.end_speech()
    await asyncio.sleep(0.03)
    assert not task.done()
    s.start_speech()
    s.final("Crunchy")
    s.end_speech()
    assert await task == "Crunchy"


async def test_late_transcript_from_previous_turn_is_rejected():
    s = FakeSession()
    voice = VoiceCall(s, settle=0.05)
    first = asyncio.create_task(voice.call.receive("Ana", "clue", "voice"))
    await opened()
    s.start_speech()
    first.cancel()  # host timed out Ana's turn mid-answer
    await asyncio.gather(first, return_exceptions=True)
    second = asyncio.create_task(voice.call.receive("Ben", "clue", "voice"))
    await opened()
    s.final("Ana's late words")
    s.end_speech()
    await asyncio.sleep(0.1)
    assert not second.done()
    second.cancel()
    await asyncio.gather(second, return_exceptions=True)


async def test_host_prompt_closes_voice_input():
    s = FakeSession()
    voice = VoiceCall(s, settle=0.01)
    await voice.say("Round 1.")
    s.start_speech()
    s.final("stray")
    s.end_speech()
    await asyncio.sleep(0.03)
    task = asyncio.create_task(voice.call.receive("Ana", "clue", "voice"))
    await opened()
    s.start_speech()
    s.final("Fizzy")
    s.end_speech()
    assert await task == "Fizzy"


async def test_text_without_listener_returns_none_and_with_listener_submits():
    s = FakeSession()
    assert await VoiceCall(s).call.receive("Ana", "vote", "text") is None

    async def text(turn, call):
        return call.submit(turn, "Ana", "Ben")
    assert await VoiceCall(FakeSession(), text=text).call.receive("Ana", "vote", "text") == "Ben"


async def test_close_unsubscribes():
    s = FakeSession()
    VoiceCall(s).close()
    assert all(not fns for fns in s.handlers.values())


# ---- discussion: people talk over each other (CHE-26) --------------------------


class Talk:
    """A VoiceCall with hand-fed speech events, listening for a called vote."""
    def __init__(self):
        from types import SimpleNamespace as NS
        self.NS, self.handlers = NS, {}
        self.voice = VoiceCall(self, settle=0.01)

    def on(self, event, fn):
        self.handlers[event] = fn

    def speaking(self, now):
        states = ("speaking", "listening") if now else ("listening", "speaking")
        self.handlers["user_state_changed"](self.NS(new_state=states[0], old_state=states[1]))

    async def heard(self, *pieces):
        for text in pieces:
            self.handlers["user_input_transcribed"](self.NS(is_final=True, transcript=text))
        await asyncio.sleep(0.01)

    async def listen(self, seconds=0.5):
        import game
        from facetime.host import vote_called
        state = self.NS(phase=game.Phase.DISCUSSION)
        task = asyncio.ensure_future(vote_called(state, self.voice.call, seconds))
        await asyncio.sleep(0.01)
        return task


@pytest.mark.asyncio
async def test_lets_vote_is_heard_while_everyone_keeps_talking():
    talk = Talk()
    called = await talk.listen(seconds=30)
    talk.speaking(True)  # and nobody ever pauses
    await talk.heard("it's Ben", "no it's not", "okay let's vote", "wait what")
    assert await asyncio.wait_for(called, 1)


@pytest.mark.asyncio
async def test_the_hosts_own_prompt_echoed_back_does_not_call_the_vote():
    talk = Talk()
    talk.speaking(True)
    called = await talk.listen(seconds=0.1)
    await talk.heard("say let's vote or text me vote")
    talk.speaking(False)
    assert not await called


@pytest.mark.asyncio
async def test_talking_over_the_host_does_not_block_the_next_words():
    talk = Talk()
    talk.speaking(True)
    called = await talk.listen(seconds=30)
    await talk.heard("so I think Ben", "let's vote")
    assert await asyncio.wait_for(called, 1)


@pytest.mark.asyncio
async def test_a_noise_with_no_words_does_not_use_up_the_first_lets_vote():
    talk = Talk()
    talk.speaking(True)  # a cough as the host finishes: no transcript follows
    called = await talk.listen(seconds=30)
    talk.speaking(False)
    talk.speaking(True)
    await talk.heard("let's vote")
    assert await asyncio.wait_for(called, 1)


# ---- sound effects, stage directions and laughs ---------------------------------


class SoundSession(FakeSession):
    """Lets a test start or stop speech while an effect is playing."""
    def __init__(self, during_effect):
        super().__init__()
        self.during_effect = during_effect

    def say(self, text, allow_interruptions, add_to_chat_ctx, audio=None):
        self.said.append(text)

        async def played():
            if audio is not None:
                self.during_effect(self)
        return NS(wait_for_playout=played)


async def after_effect(monkeypatch, during_effect):
    from facetime import sounds
    monkeypatch.setattr(sounds, "frames", lambda name: ["frame"])
    s = SoundSession(during_effect)
    voice = VoiceCall(s, settle=0.01)
    await voice.call.effect("clue_in")
    task = asyncio.create_task(ask(voice.call, "Ana", "vote", "Ana, who's the Impostor?"))
    await opened()
    return s, task


async def test_speech_that_began_over_an_effect_is_not_an_answer(monkeypatch):
    s, task = await after_effect(monkeypatch, lambda s: s.start_speech())
    s.final("Ben")
    s.end_speech()
    await asyncio.sleep(0.03)
    assert not task.done()
    s.start_speech()
    s.final("Cy")
    s.end_speech()
    assert await asyncio.wait_for(task, 1) == ("Cy", "voice")


async def test_an_effects_echo_that_ended_leaves_the_turn_as_usual(monkeypatch):
    s, task = await after_effect(monkeypatch, lambda s: (s.start_speech(), s.end_speech()))
    s.start_speech()
    s.final("Ben")
    s.end_speech()
    assert await asyncio.wait_for(task, 1) == ("Ben", "voice")


async def test_the_stage_direction_goes_to_the_voice():
    s = FakeSession()
    voice = VoiceCall(s, settle=0.01, direct=lambda text: "[playful] " + text)
    await voice.call.say("Ana, your clue?")
    assert s.said == ["[playful] Ana, your clue?"]


async def test_a_laugh_written_down_as_a_sound_is_not_an_answer():
    s = FakeSession()
    voice = VoiceCall(s, settle=0.01)
    task = asyncio.create_task(voice.call.receive("Ana", "clue", "voice"))
    await opened()
    s.start_speech()
    s.final("(laughs)")
    s.final("Sour [music]")
    s.end_speech()
    assert await task == "Sour"
