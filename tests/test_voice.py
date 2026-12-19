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
