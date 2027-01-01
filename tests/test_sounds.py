"""Sound effects: the files, playing them, and where they fall in a game."""
import asyncio
import random
import wave

import pytest
from livekit.agents import Agent, AgentSession
from livekit.agents.voice import io

from facetime import sounds
from facetime.host import check_in, host_session, play
from facetime.scenes import Director
from facetime.voice import VoiceCall
from game import FULL, QUICK, Game, Phase, WordPair, script

PAIR = WordPair("Drinks", "Coffee", "Tea")
NAMES = ["Ana", "Ben", "Cy"]


def write(path, seconds=0.5, rate=24000, width=2):
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(width)
        file.setframerate(rate)
        file.writeframes(b"\x01" * (int(rate * seconds) * width))


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("SOUNDS_DIR", str(tmp_path))
    sounds._load.cache_clear()
    yield tmp_path
    sounds._load.cache_clear()


class Table:
    """A call that notes every line, effect and wait in order, and plays along."""

    def __init__(self, game, guilty=True, decisions=("guess",)):
        self.game, self.guilty, self.decisions = game, guilty, list(decisions)
        self.log, self.silent = [], set()

    async def say(self, text):
        self.log.append(("say", text))

    async def effect(self, name):
        self.log.append(("effect", name))

    async def receive(self, player, kind, source):
        self.log.append(("wait", kind))
        if player in self.silent:
            return None
        if kind == "clue":
            return "warm"
        if kind == "decision":
            return self.decisions[0]
        if kind == "vote":
            impostor = self.game.impostor
            others = [p for p in self.game.players if p not in (player, impostor)]
            return impostor if self.guilty and player != impostor else others[0]
        return "because"

    @property
    def effects(self):
        return [what for kind, what in self.log if kind == "effect"]

    def after(self, name):
        """What comes right after the (first) effect `name`."""
        return self.log[self.log.index(("effect", name)) + 1]

    def before(self, name):
        return self.log[self.log.index(("effect", name)) - 1]


async def nothing(*_):
    pass


def dealt(format=QUICK):
    game = Game(random.Random(4), format=format)
    for name in NAMES:
        game.add_player(name)
    game.start_game(PAIR)
    for name in NAMES:
        game.confirm_word(name)
    return game


async def played(format=QUICK, **kwargs):
    game = dealt(format)
    call = Table(game, **kwargs)
    await play(game, call, sleep=nothing)
    return game, call


# ---- the files ---------------------------------------------------------------


def test_an_effect_is_read_as_audio_of_the_same_length(folder):
    write(folder / "go.wav", 0.5)
    frames = sounds.frames("go")
    assert sum(f.samples_per_channel for f in frames) == 12000
    assert {f.sample_rate for f in frames} == {24000}


def test_a_missing_unknown_or_broken_file_is_a_silent_effect(folder):
    (folder / "bye.wav").write_bytes(b"not audio")
    write(folder / "go.wav", width=1)
    assert [sounds.frames(n) for n in ("join", "vote", "bye", "go")] == [()] * 4
    assert "join" in sounds.missing() and "bye" not in sounds.missing()


# ---- playing them --------------------------------------------------------------


class Speaker(io.AudioOutput):
    """An audio output that plays instantly and remembers how much it was given."""

    def __init__(self):
        super().__init__(label="speaker", capabilities=io.AudioOutputCapabilities(pause=False),
                         sample_rate=24000)
        self.seconds, self.segment = 0.0, 0.0

    async def capture_frame(self, frame):
        await super().capture_frame(frame)
        self.segment += frame.duration

    def flush(self):
        super().flush()
        if self.segment:
            self.seconds += self.segment
            self.on_playback_finished(playback_position=self.segment, interrupted=False)
            self.segment = 0.0

    def clear_buffer(self):
        pass


@pytest.mark.asyncio
async def test_an_effect_plays_on_the_real_voice_session(folder):
    write(folder / "go.wav", 0.5)
    session, speaker = AgentSession(), Speaker()
    session.output.audio = speaker
    await session.start(Agent(instructions="host"), record=False)
    voice = VoiceCall(session)
    try:
        await asyncio.wait_for(voice.call.effect("go"), 5)
        await asyncio.wait_for(voice.call.effect("go"), 5)  # the same file plays again
        await asyncio.wait_for(voice.call.effect("bye"), 5)  # no file: returns at once
    finally:
        voice.close()
        await session.aclose()
    assert speaker.seconds == pytest.approx(1.0, abs=0.05)


@pytest.mark.asyncio
async def test_an_effect_that_fails_to_play_does_not_stop_the_game(folder):
    write(folder / "go.wav")

    class Broken:
        def on(self, *_):
            pass

        def say(self, *_, **__):
            raise RuntimeError("AgentSession is closing")
    await VoiceCall(Broken()).call.effect("go")


# ---- where they fall -------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_quick_game_plays_its_effects_in_order():
    _, call = await played()
    assert call.effects == ["round", "clue_in", "clue_in", "clue_in", "question", "go",
                            "votes_done", "drumroll", "reveal", "crew_wins", "scores"]
    assert call.after("round")[1].startswith("Everyone's got their word")
    assert call.before("clue_in") == ("wait", "clue")
    assert call.before("go") == ("say", script.discussion_start(QUICK.discussion_seconds))
    assert call.after("votes_done") == ("say", script.votes_in())


@pytest.mark.asyncio
async def test_the_drum_roll_comes_before_the_name_and_the_hit_after_it():
    game, call = await played()
    name = ("say", f"{game.result.impostor}!")
    assert call.before("drumroll")[1].endswith("The Impostor was...")
    assert call.after("drumroll") == name == call.before("reveal")


@pytest.mark.asyncio
async def test_the_impostor_winning_has_its_own_sound():
    _, call = await played(guilty=False)
    assert "imp_wins" in call.effects and "crew_wins" not in call.effects


@pytest.mark.asyncio
async def test_a_full_game_has_a_sound_before_round_or_guess():
    _, call = await played(FULL)
    assert call.after("decide") == ("say", script.decision_prompt())


@pytest.mark.asyncio
async def test_a_missed_clue_has_no_sound():
    game = dealt()
    call = Table(game)
    call.silent = {game.order[0]}
    await play(game, call, sleep=nothing)
    assert call.effects.count("clue_in") == 2


@pytest.mark.asyncio
async def test_a_texted_clue_has_the_same_sound_as_a_spoken_one():
    game = dealt()
    call = Table(game)
    receive = call.receive

    async def texted(player, kind, source):
        if kind == "clue":
            if game.phase is Phase.CLUES and game.current_speaker == player:
                game.record_clue(player, "warm", source="text")  # applied by the text poller
            return None
        return await receive(player, kind, source)
    call.receive = texted
    await play(game, call, sleep=nothing)
    assert call.effects.count("clue_in") == 3


@pytest.mark.asyncio
async def test_a_game_cut_short_is_told_without_any_show():
    game = dealt()
    game.remove_player(game.impostor)
    assert game.phase is Phase.REVEAL
    call = Table(game)
    await play(game, call, sleep=nothing)
    assert call.effects == []
    assert call.log[-2] == ("say", script.reveal_facts(game.result))


@pytest.mark.asyncio
async def test_each_player_who_joins_gets_a_pop_the_last_one_too():
    game = Game(format=QUICK)
    call, coming = Table(game), list(NAMES)

    async def sleep(_):
        if coming:
            game.add_player(coming.pop(0))
    assert await check_in(game, call, sleep=sleep)
    assert call.effects == ["join"] * 3
    assert call.log[-1][1].startswith("Great, I've got")


@pytest.mark.asyncio
async def test_each_texted_vote_gets_a_pop_and_the_last_one_the_closing_sound():
    game = dealt()
    while game.current_speaker:
        game.record_clue(game.current_speaker, "warm")
    game.end_interrogation()
    game.end_discussion()
    call, coming = Table(game), list(NAMES)

    async def sleep(_):
        if coming:
            voter = coming.pop(0)
            game.record_vote(voter, next(n for n in NAMES if n != voter))
    await play(game, call, sleep=sleep, text_votes=True)
    assert call.effects[:3] == ["clue_in", "clue_in", "votes_done"]


@pytest.mark.asyncio
async def test_the_goodbye_ends_on_its_jingle():
    game = Game(random.Random(4), format=QUICK)
    call = Table(game)
    receive = call.receive

    async def hello(player, kind, source):
        return "yes" if kind == "again" else await receive(player, kind, source)
    call.receive = hello
    for name in NAMES:
        game.add_player(name)

    async def deliver(game, call, act):
        for name in NAMES:
            game.confirm_word(name)

    async def pick():
        return PAIR
    await host_session(game, call, pick_pair=pick, deliver_words=deliver, sleep=nothing)
    assert call.log[-1] == ("effect", "bye") and call.log[-2][0] == "say"


@pytest.mark.asyncio
async def test_no_effect_tells_the_players_who_the_impostor_is():
    """Everything up to the reveal is the same whoever the Impostor is."""
    heard = set()
    for seed in range(12):
        game = Game(random.Random(seed), format=QUICK)
        for name in NAMES:
            game.add_player(name)
        game.start_game(PAIR)
        for name in NAMES:
            game.confirm_word(name)
        call = Table(game)
        await play(game, call, sleep=nothing)
        heard.add(tuple(call.effects[:call.effects.index("reveal")]))
    assert len(heard) == 1


# ---- the reveal's pieces and the tile ----------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("guilty", [True, False])
async def test_the_pieces_of_the_reveal_say_exactly_the_facts(guilty):
    game, _ = await played(guilty=guilty)
    assert " ".join(script.reveal_parts(game.result)) == script.reveal_facts(game.result)


@pytest.mark.asyncio
async def test_the_tile_hushes_the_mascot_and_keeps_up_with_the_reveal():
    game = dealt()
    call = Table(game)
    director, seen = Director(game), {}
    effect, say = call.effect, call.say

    async def watch_effect(name):
        seen.setdefault(name, director.scene())
        await effect(name)

    async def watch_say(text):
        seen.setdefault(text, director.scene())
        await say(text)
    call.effect, call.say = watch_effect, watch_say
    await play(game, director.watch(call), sleep=nothing)
    assert all(seen[name].hush for name in call.effects)
    assert not seen[script.votes_in()].hush
    assert seen["votes_done"].icon == "tick"
    assert seen["drumroll"].shake and seen["drumroll"].icon == "waiting"
    assert seen[f"{game.result.impostor}!"].icon == seen["reveal"].icon == "exclamation"
    assert seen["crew_wins"].face == "happy" and seen["crew_wins"].hop


def test_a_louder_voice_keeps_its_shape_and_never_wraps_round():
    import numpy as np
    from livekit import rtc

    wave_ = np.array([0, 1000, -1000, 30000, -32768, 32767], dtype=np.int16)
    frame = rtc.AudioFrame(data=wave_.tobytes(), sample_rate=24000, num_channels=1,
                           samples_per_channel=len(wave_))
    loud = np.array(sounds.louder(frame, 6.0).data)
    assert abs(loud[1] - 1995) <= 2 and loud[2] == -loud[1] and loud[0] == 0
    assert (np.sign(loud) == np.sign(wave_)).all() and loud[3] > 30000
    assert abs(np.array(sounds.louder(frame, -6.0).data)[1] - 501) <= 2
    assert sounds.louder(frame, 0.0) is frame
