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


# ---- short clues that used to be missed (CHE-30) ------------------------------
# LiveKit sends speech-to-text silence while the host talks, but voice activity
# still sees the real audio. So speech that began over the prompt only ever
# yields words said after it.


class SlowSession(FakeSession):
    """`say` finishes only when the test says so."""
    def __init__(self):
        super().__init__()
        self.played = asyncio.Event()

    def say(self, text, allow_interruptions, add_to_chat_ctx):
        self.said.append(text)
        return NS(wait_for_playout=self.played.wait)


async def over_the_prompt(kind="clue", prompt="Ana, your clue?", speaking_first=False,
                          direct=None):
    s = SlowSession()
    voice = VoiceCall(s, settle=0.01, direct=direct)
    if speaking_first:
        s.start_speech()
    task = asyncio.create_task(ask(voice.call, "Ana", kind, prompt))
    await opened()
    if not speaking_first:
        s.start_speech()  # an eager player, or the host's echo from a phone
    s.played.set()
    await opened()
    return s, task


async def stop(task):
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("kind", ["clue", "explanation"])
async def test_a_quick_answer_that_starts_over_the_prompt_counts(kind):
    s, task = await over_the_prompt(kind)
    s.final("White.")
    s.end_speech()
    assert await asyncio.wait_for(task, 1) == ("White.", "voice")


async def test_the_final_may_arrive_after_the_quick_answer_ends():
    s, task = await over_the_prompt()
    s.end_speech()
    s.final("White.")
    assert await asyncio.wait_for(task, 1) == ("White.", "voice")


async def test_the_prompts_echo_is_not_a_clue_and_the_answer_after_it_is():
    s, task = await over_the_prompt()
    s.final("your clue?")
    s.end_speech()
    await asyncio.sleep(0.03)
    assert not task.done()
    s.start_speech()
    s.final("White.")
    s.end_speech()
    assert await asyncio.wait_for(task, 1) == ("White.", "voice")


async def test_echo_and_answer_in_one_piece_keeps_only_the_answer():
    s, task = await over_the_prompt()
    s.final("Your clue? White.")
    s.end_speech()
    assert await asyncio.wait_for(task, 1) == ("White.", "voice")


async def test_chatter_from_before_the_prompt_is_still_dropped():
    s, task = await over_the_prompt(speaking_first=True)
    s.end_speech()
    s.final("I think it's Ben")
    await asyncio.sleep(0.03)
    assert not task.done()
    await stop(task)


@pytest.mark.parametrize("kind", ["vote", "decision", "confirmation"])
async def test_speech_over_the_prompt_never_votes_or_confirms(kind):
    s, task = await over_the_prompt(kind, "Ana, who's the Impostor?")
    s.final("Ben")
    s.end_speech()
    await asyncio.sleep(0.03)
    assert not task.done()
    await stop(task)


async def test_a_word_too_short_for_voice_activity_still_counts():
    s = FakeSession()
    voice = VoiceCall(s, settle=0.01)
    task = asyncio.create_task(ask(voice.call, "Ana", "clue", "Ana, your clue?"))
    await opened()
    s.final("White.")  # speech-to-text heard it; no "speaking" event came
    assert await asyncio.wait_for(task, 1) == ("White.", "voice")


async def test_repeating_the_clue_out_loud_during_the_text_wait_counts():
    s = FakeSession()

    async def nobody_texts(turn, call):
        await asyncio.sleep(30)
        return False
    voice = VoiceCall(s, text=nobody_texts, settle=0.01)
    task = asyncio.create_task(voice.call.receive("Ana", "clue", "text"))
    await opened()
    s.start_speech()
    s.final("White.")
    s.end_speech()
    assert await asyncio.wait_for(task, 1) == "White."


async def test_a_texted_clue_still_ends_the_text_wait():
    async def settled(turn, call):
        return False  # imessage.play already recorded it
    s = FakeSession()
    voice = VoiceCall(s, text=settled, settle=0.01)
    assert await asyncio.wait_for(voice.call.receive("Ana", "clue", "text"), 1) is None


async def test_a_short_clue_after_the_prompts_echo_still_counts():
    s, task = await over_the_prompt()
    s.final("your clue?")
    s.end_speech()
    await asyncio.sleep(0.03)
    s.final("White.")  # too short for voice activity
    assert await asyncio.wait_for(task, 1) == ("White.", "voice")


PLAN = 'Ana, "sweet". Did you panic, or was that the plan?'


async def test_an_answer_in_the_questions_last_words_is_not_an_echo():
    s = FakeSession()
    voice = VoiceCall(s, settle=0.01)
    task = asyncio.create_task(ask(voice.call, "Ana", "explanation", PLAN))
    await opened()
    s.start_speech()
    s.final("The plan.")
    s.end_speech()
    assert await asyncio.wait_for(task, 1) == ("The plan.", "voice")


async def test_a_questions_echo_that_began_over_it_is_still_dropped():
    s, task = await over_the_prompt("explanation", PLAN)
    s.final("the plan?")
    s.end_speech()
    await asyncio.sleep(0.03)
    assert not task.done()
    await stop(task)


async def test_a_rehearsal_listens_when_it_says_say_it_again():
    s = FakeSession()
    voice = VoiceCall(s, settle=0.01)  # no texting
    task = asyncio.create_task(voice.call.receive("Ana", "clue", "text"))
    await opened()
    s.start_speech()
    s.final("White.")
    s.end_speech()
    assert await asyncio.wait_for(task, 1) == "White."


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


async def test_a_stage_direction_does_not_hide_the_prompts_echo():
    s, task = await over_the_prompt(direct=lambda text: "[playful] " + text)
    assert s.said == ["[playful] Ana, your clue?"]
    s.final("Ana, your clue? White.")
    s.end_speech()
    assert await asyncio.wait_for(task, 1) == ("White.", "voice")


@pytest.mark.parametrize("noise", ["(laughs)", "...", "[music] ."])
async def test_a_sound_voice_activity_missed_is_not_a_clue(noise):
    s = FakeSession()
    voice = VoiceCall(s, settle=0.01)
    task = asyncio.create_task(ask(voice.call, "Ana", "clue", "Ana, your clue?"))
    await opened()
    s.final(noise)
    await asyncio.sleep(0.03)
    assert not task.done()
    s.final("White.")
    assert await asyncio.wait_for(task, 1) == ("White.", "voice")


@pytest.mark.parametrize("kind", ["clue", "explanation"])
async def test_an_um_is_not_the_answer_and_the_host_keeps_listening(kind):
    s = FakeSession()
    voice = VoiceCall(s, settle=0.01)
    task = asyncio.create_task(ask(voice.call, "Ana", kind, "Ana, go."))
    await opened()
    s.start_speech()
    s.final("Um...")
    s.end_speech()
    await asyncio.sleep(0.03)  # she is still thinking
    assert not task.done()
    s.start_speech()
    s.final("It's, uh, crunchy.")
    s.end_speech()
    assert await task == ("It's crunchy.", "voice")


async def test_an_um_in_the_same_breath_is_dropped():
    s = FakeSession()
    voice = VoiceCall(s, settle=0.01)
    task = asyncio.create_task(voice.call.receive("Ana", "clue", "voice"))
    await opened()
    s.start_speech()
    s.final("Um,")
    s.final("crunchy.")
    s.end_speech()
    assert await task == "crunchy."


async def test_a_vote_is_passed_on_as_it_was_said():
    s = FakeSession()
    voice = VoiceCall(s, settle=0.01)
    task = asyncio.create_task(voice.call.receive("Ana", "vote", "voice"))
    await opened()
    s.start_speech()
    s.final("Um, Ben.")
    s.end_speech()
    assert await task == "Um, Ben."
