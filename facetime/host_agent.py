"""FaceTime game host worker (CHE-20).

Same call setup as facetime/agent.py (CHE-7): bind to the Chert bridge, start
the voice session before readiness, speak first on bridge_ready. Then
`facetime.host.host_session` runs the game. The voice session has no LLM, so
the host never improvises: its lines come from `game.script`.

Run (terminal 1):  python -m facetime.host_agent dev
Then (terminal 2): chert dev --agent <AGENT_NAME>

Two modes:
- **With texts** when PLAYERS_FILE points at players.json ({"Ana": "+1555..."}).
  Every phone must have texted `join <code>` to the line. At the start of the
  call, saved players text anything to join under their name in the file. New
  players text their name and number, and are added to the file, which may
  start out missing. Words are texted
  (`deal_words`), texted clues and votes are read (`poll_forever`), and the recap goes
  to each player (`send_recap`). GAME_STORE (optional) saves the game after
  every change so a restarted host resumes it.
- **Rehearsal** otherwise: names are collected by voice, nothing is texted, and
  the host says so out loud.

GAME_FORMAT picks how long a game runs: `full` (default: up to 3 rounds) or
`quick` (one clue round). CALL_LIMIT (default 900) is how many seconds Chert
lets a call last: the host offers another game only if it still fits (CHE-32).
See docs/RULES.md.

GAME picks the game: `impostor` (default), `kmk` for Kiss, Marry, Kill
(docs/KISS_MARRY_KILL.md) or `tot` for This or That (docs/THIS_OR_THAT.md). KMK_FIELD keeps
Kiss, Marry, Kill to one kind of celebrity ("athletes"), and KMK_HISTORY (default
played_celebs.json) remembers who was up on earlier calls. TOT_PACK keeps This or That to
one pack ("food"), and TOT_HISTORY (default played_prompts.json) remembers its prompts.

PAIR_HISTORY (default played_pairs.json) remembers the word pairs already
played, so the next call gets a fresh one (CHE-31).

Keep players.json and the game store out of git: they hold phone numbers.
"""
import asyncio
import logging
import os
import random
from pathlib import Path

import anthropic
from dotenv import load_dotenv
from livekit.agents import (Agent, AgentServer, AgentSession, AutoSubscribe, JobContext, cli,
                            inference, room_io)

from facetime import mascots, sounds, visualizer
from facetime.bridge import RoomClosed, wait_for_bridge
from facetime.delivery import direct, takes_directions
from facetime.diagnostics import observe
from facetime.greet import greet_on_bridge_ready
from facetime.host import WORD_PAUSE, effect, host_session, texted
from facetime.voice import VoiceCall
from game.kmk import KIND as KISS_MARRY_KILL
from game.this_or_that import KIND as THIS_OR_THAT

load_dotenv()

log = logging.getLogger("facetime.host_agent")

AGENT_NAME = os.environ.get("AGENT_NAME") or "chert-imposter-host"
# What the host hears with. Default: ElevenLabs' live model, on the same key as the
# voice. STT_MODEL=deepgram/nova-3 switches back to LiveKit's gateway, whose free
# credits ran out on Dec 27 (every call then failed before the first line).
STT_MODEL = os.environ.get("STT_MODEL") or "scribe_v2_realtime"
TTS_MODEL = "cartesia/sonic-3"
# The host's voice. Default: ElevenLabs v4 Turbo, the expressive model made for
# live calls, which follows the directions in `facetime.delivery`, in the
# voice of the mascot on the tile (`voice=` in facetime/mascots). ELEVEN_VOICE_ID gives
# every mascot one voice instead (xctasy8XvGp2cVO9HL9k is Allison, the host until Jan 1),
# and ELEVEN_MODEL changes the model (eleven_flash_v2_5 is flatter but about 20% shorter). HOST_VOICE=cartesia
# switches to sonic-3. ELEVEN_API_KEY must be in .env for the default.
ELEVEN_MODEL = os.environ.get("ELEVEN_MODEL") or "eleven_v4_turbo"
ELEVEN_VOICE_ID = os.environ.get("ELEVEN_VOICE_ID")
# 0.5: as lively as 0.0 in tests, with less room for an odd reading of a line (CHE-44).
STABILITY, SIMILARITY = 0.5, 0.75
# "full" is up to 3 rounds; "quick" is one (docs/RULES.md). Calls last up to 15
# minutes since Dec 27, so the full game fits (CHE-32).
GAME_FORMAT = os.environ.get("GAME_FORMAT") or "full"
CALL_LIMIT = float(os.environ.get("CALL_LIMIT") or 900)
# Which game this host runs: see `chosen_game`.
GAME = os.environ.get("GAME") or "impostor"
# Who is on the tile, and whose voice it is: a game ("trivia") or a file in facetime/mascots
# ("egg"). By default, the mascot of the game being played.
MASCOT = os.environ.get("MASCOT")
CLOSE_ROOM_SECONDS = 5.0  # LiveKit kills a job whose shutdown takes 10 s

server = AgentServer()


# Players wait in silence during a Claude call, so fail fast: the script's
# helpers catch the timeout and use their plain-code fallback.
CLAUDE_TIMEOUT = 8.0
CLAUDE_RETRIES = 1
STORY_TIMEOUT = 12.0  # written while players vote, so it can take longer (CHE-41)


def claude() -> anthropic.Anthropic | None:
    """The script's Claude helpers fall back to plain code without a client."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    return anthropic.Anthropic(timeout=CLAUDE_TIMEOUT, max_retries=CLAUDE_RETRIES)


def game_format(name: str | None = None):
    """The Format named by GAME_FORMAT. An unknown name falls back to full."""
    from game import FORMATS, FULL

    name = (name or GAME_FORMAT).strip().lower()
    if name not in FORMATS:
        log.warning("unknown GAME_FORMAT %r; using full", name)
    return FORMATS.get(name, FULL)


GAME_NAMES = {"impostor": "impostor", "kmk": KISS_MARRY_KILL, "kissmarrykill": KISS_MARRY_KILL,
              "tot": THIS_OR_THAT, "thisorthat": THIS_OR_THAT}


def chosen_game(name: str | None = None) -> str:
    """The game named by GAME, as saves and mascots know it. An unknown name is Impostor."""
    wanted = "".join(c for c in (name or GAME).casefold() if c.isalnum())
    if wanted not in GAME_NAMES:
        log.warning("unknown GAME %r; playing Impostor", name or GAME)
    return GAME_NAMES.get(wanted, "impostor")


def open_session(store: Path | None, format=None, kind: str = "impostor"):
    """The saved game, or a new one. A game whose call already ended is not
    resumed: the next call starts fresh (a crash mid-game still resumes, in
    its saved format). So does a saved game of another `kind` than this host
    runs. New Impostor games use `format` (default: GAME_FORMAT)."""
    from app.session import GAMES, GameSession
    from game import Game, Phase

    def fresh():
        game = Game(format=format or game_format()) if kind == "impostor" else GAMES[kind]()
        return GameSession(game, store=store)

    if store is None or not store.exists():
        return fresh()
    session = GameSession.load(store)
    if session.game.phase == Phase.ENDED:
        return fresh()
    if not isinstance(session.game, GAMES[kind]):
        log.warning("the saved game is another game; starting a new one")
        return fresh()
    return session


def played_pairs():
    """The word pairs played on earlier calls (PAIR_HISTORY)."""
    from game.words import PlayedPairs

    return PlayedPairs(Path(os.environ.get("PAIR_HISTORY") or "played_pairs.json"))


def claude_helpers(client, rng, played=None):
    """Word pairs, questions and the reveal story. The game.* helpers make
    blocking Claude calls, so they run in a thread. `played` (a
    `game.words.PlayedPairs`) is kept across calls; without it, only this call's
    pairs are avoided."""
    from game import Game, script, words

    played = played if played is not None else words.PlayedPairs()
    # Players wait in silence for questions and the story: no retry, so the
    # worst case is one timeout, then the plain-code line. pick_pair runs
    # before anyone is waiting on a turn, so it keeps the retry.
    live = client.with_options(max_retries=0) if client is not None else None
    unhurried = (client.with_options(max_retries=0, timeout=STORY_TIMEOUT)
                 if client is not None else None)

    async def pick_pair():
        pair = await asyncio.to_thread(
            words.choose_pair, rng, client,
            used=list(played.pairs), avoid_categories=played.recent_categories())
        played.add(pair)
        return pair

    async def questions(game):
        snapshot = Game.from_dict(game.to_dict())  # the texts may change the live game
        return await asyncio.to_thread(script.interrogation_questions, snapshot, live)

    async def story(result):
        return await asyncio.to_thread(script.reveal_story, result, unhurried)

    return pick_pair, questions, story


def kiss_marry_kill(session, messenger, rng):
    """What `facetime.kmk.host_session` needs: who is up, and the cards by text."""
    from game.kmk.celebs import Deck, find_field
    from imessage import kmk

    wanted = os.environ.get("KMK_FIELD")
    field = find_field(wanted)
    if wanted and field is None:
        log.warning("unknown KMK_FIELD %r; using everyone", wanted)
    deck = Deck(rng, Path(os.environ.get("KMK_HISTORY") or "played_celebs.json"), field)

    async def options():
        await kmk.send_options(session, messenger)

    async def recap():
        log.info("recap sent: %s", await kmk.send_recap(session, messenger))

    texting = messenger is not None
    return {"deal": deck.deal, "options": options if texting else None,
            "recap": recap if texting else None, "by_text": texting}


def this_or_that(session, messenger, rng):
    """What `facetime.this_or_that.host_session` needs: the prompts, and the recap by text."""
    from game.this_or_that.packs import Deck, find_pack
    from imessage import this_or_that as texts

    wanted = os.environ.get("TOT_PACK")
    pack = find_pack(wanted)
    if wanted and pack is None:
        log.warning("unknown TOT_PACK %r; taking the packs in turn", wanted)
    deck = Deck(rng, Path(os.environ.get("TOT_HISTORY") or "played_prompts.json"), pack)

    async def recap():
        log.info("recap sent: %s", await texts.send_recap(session, messenger))

    texting = messenger is not None
    return {"deal": deck.deal, "recap": recap if texting else None, "by_text": texting}


def picks(game):
    """Whether words heard so far already name one of This or That's two options."""
    from game.this_or_that.answers import read_choice

    return lambda text: game.prompt is not None and read_choice(text, game.prompt) is not None


async def rehearsal_words(game, call, act):
    from game import Phase

    await call.say("This is a rehearsal, so no secret words are texted. "
                   "Give any clue you like.")
    await act(lambda g: g.close_confirmations() if g.phase == Phase.WORDS else None)


def texted_words(session, messenger, pause=WORD_PAUSE, sleep=asyncio.sleep):
    """Text each word, give players a moment to read it, then start the clues.

    Nobody has to reply (CHE-29). A player who can't be texted sits this game
    out, and the host says so. If that ends the game (they were the Impostor, or
    too few are left), return at once: `host_session` sees the phase and deals
    again.
    """
    from game import Phase, script
    from imessage.play import deal_words_or_remove

    async def deliver(game, call, act):
        sitting_out = await deal_words_or_remove(session, messenger)
        if sitting_out:
            log.warning("could not text a word to %d player(s)", len(sitting_out))
            await call.say(script.sat_out(sitting_out))
        if game.phase == Phase.REVEAL:
            return
        await effect(call, "words_out")
        await call.say(script.words_sent())
        await sleep(pause)
        await act(lambda g: g.close_confirmations() if g.phase == Phase.WORDS else None)
    return deliver


def host_stt():
    """Speech-to-text for the call (see STT_MODEL)."""
    if not STT_MODEL.startswith("scribe"):
        return inference.STT.from_model_string(STT_MODEL)
    from livekit.plugins import elevenlabs

    # A piece of speech is final after 0.4 s of silence, and a one-word clue counts.
    return elevenlabs.STT(model=STT_MODEL, language_code="en", server_vad={
        "vad_silence_threshold_secs": 0.4,
        "min_silence_duration_ms": 100, "min_speech_duration_ms": 100})


def hint_names(stt, game, act):
    """Wrap `act` so speech-to-text is told the players' names.

    Whenever the roster changes (names said by voice, players.json, a player
    sitting out), the names go to it as keyterms, so "Max" is less often
    heard as "Matt". Recognition only: votes still go through `roster_name`, so
    the matching rules in docs/RULES.md are unchanged. A failed update is
    logged and the game goes on.
    """
    sent: list[str] = []

    def update() -> None:
        names = list(game.players)
        if not names or names == sent:
            return
        try:
            if STT_MODEL.startswith("scribe"):  # reconnects, so only when the names change
                stt.update_options(keyterms=[n[:20] for n in names[:50]])
            else:
                stt.update_options(extra={"keyterm": names})
        except Exception:
            log.warning("could not give the player names to speech-to-text", exc_info=True)
            return
        sent[:] = names
        log.info("speech-to-text has %d player names as keyterms", len(names))

    async def hinted(fn):
        try:
            return await act(fn)
        finally:
            update()

    update()  # a players.json roster is known before the first action
    return hinted


async def until_closed(voice_session, work, room=None):
    """Run the game until it ends or the call does.

    When the caller hangs up, LiveKit closes the voice session but leaves the
    job running, so the host would carry on and fail on its next line. Stop it
    instead. Returns `work`'s result, or None if the call ended first.

    When Chert ends the call, our room connection can drop before the caller's
    disconnect reaches the voice session (Dec 18 call at the 5-minute cap).
    LiveKit then shuts the job down and waits up to 15 s for the entrypoint
    before cancelling it. So the room's "disconnected" event stops the host too.
    """
    task = asyncio.ensure_future(work)

    def ended(*_args) -> None:
        if not task.done():
            log.info("call ended mid-game; stopping the host")
            task.cancel()

    watched = [(voice_session, "close")]
    if room is not None:
        watched.append((room, "disconnected"))
    for emitter, event in watched:
        emitter.on(event, ended)
    if room is not None and not room.isconnected():
        ended()  # dropped before we started watching
    try:
        return await task
    except asyncio.CancelledError:
        if asyncio.current_task().cancelling():
            raise  # we were cancelled ourselves (job shutdown): pass it on
        return None
    finally:
        for emitter, event in watched:
            emitter.off(event, ended)


async def close_room(ctx) -> None:
    """Delete the call's room, so Chert's side leaves the FaceTime call too (CHE-34).

    Shutting the job down only takes the host out of the room. Chert's bridge
    stays in it, and the line stays on the call with nobody behind it. LiveKit
    runs this last, after the host has finished speaking. A room that is
    already gone (the caller hung up) is fine.
    """
    log.info("closing the room so the host leaves the call")
    try:
        await asyncio.wait_for(ctx.delete_room(), CLOSE_ROOM_SECONDS)
    except Exception:
        log.warning("could not close the room; the host may still be on the call", exc_info=True)


def host_tts(who=mascots.MELLOW):
    """Text-to-speech in `who`'s voice: ElevenLabs by default, Cartesia with HOST_VOICE=cartesia."""
    if os.environ.get("HOST_VOICE", "elevenlabs").lower() == "cartesia":
        return TTS_MODEL
    from livekit.plugins import elevenlabs

    # Text normalization on, so scores and round numbers are read as words.
    options = {}
    if takes_directions(ELEVEN_MODEL):
        options["voice_settings"] = elevenlabs.VoiceSettings(stability=STABILITY,
                                                             similarity_boost=SIMILARITY)
    return elevenlabs.TTS(voice_id=ELEVEN_VOICE_ID or who.voice, model=ELEVEN_MODEL,
                          apply_text_normalization="on", **options)


def host_volume(who) -> float:
    """The decibels to add to the voice `host_tts` gives `who`."""
    cartesia = os.environ.get("HOST_VOICE", "elevenlabs").lower() == "cartesia"
    return 0.0 if cartesia or ELEVEN_VOICE_ID else who.volume


class Host(Agent):
    """The scripted host. Its voice, but not its sound effects, is made `volume` decibels louder."""

    def __init__(self, volume: float = 0.0):
        super().__init__(instructions="Scripted game host. Never reply on your own.")
        self._volume = volume

    async def tts_node(self, text, model_settings):
        async for frame in Agent.default.tts_node(self, text, model_settings):
            yield sounds.louder(frame, self._volume)


def line_direction():
    """What `VoiceCall` does to a line before it is spoken: None unless the voice acts."""
    cartesia = os.environ.get("HOST_VOICE", "elevenlabs").lower() == "cartesia"
    return direct if not cartesia and takes_directions(ELEVEN_MODEL) else None


def impostor(session, messenger, call, **options):
    """The Impostor host for this call, with its Claude helpers and texts."""
    pick_pair, questions, story = claude_helpers(claude(), random.Random(), played_pairs())
    recap = ballot = None
    if messenger:
        from imessage.play import send_ballots, send_recap

        async def recap():
            log.info("recap sent: %s", await send_recap(session, messenger))

        async def ballot():
            await send_ballots(session, messenger)

    return host_session(
        session.game, call, pick_pair=pick_pair,
        deliver_words=texted_words(session, messenger) if messenger else rehearsal_words,
        questions=questions, story=story, recap=recap, ballot=ballot, call_limit=CALL_LIMIT,
        text_votes=messenger is not None, **options)


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: JobContext) -> None:
    try:
        await run_call(ctx)
    except RoomClosed:
        log.info("waiting room closed before a caller joined")


async def run_call(ctx: JobContext) -> None:
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    kind = chosen_game()
    stt, who = host_stt(), mascots.pick(MASCOT or kind)
    voice_session = AgentSession(stt=stt, tts=host_tts(who))  # no LLM: scripted host
    ctx.add_shutdown_callback(observe(ctx.room, voice_session))

    caller = await wait_for_bridge(ctx.room)
    await voice_session.start(
        agent=Host(host_volume(who)),
        room=ctx.room,
        # Player privacy: upload no call audio, transcript, traces or logs to
        # LiveKit Cloud (the SDK default uploads all four).
        record=False,
        room_options=room_io.RoomOptions(
            participant_identity=caller.identity,
            video_input=False,
            text_input=False,
            close_on_disconnect=True,
            delete_room_on_close=False,
        ),
    )

    async def leave_call() -> None:
        await close_room(ctx)

    # Only now that a caller is here: a waiting room is Chert's to recycle. Runs
    # however the job ends, so a crashed game doesn't leave the line on the call.
    ctx.add_shutdown_callback(leave_call)

    ready = asyncio.Event()
    stop_waiting = greet_on_bridge_ready(ctx.room, ready.set)

    # The host's FaceTime tile: a mascot that floats and talks with its voice. Decoration only, so
    # a failure is logged inside `visualizer.start` and the call goes on.
    stage = await visualizer.start(ctx.room, voice_session, who)
    if stage is not None:
        ctx.add_shutdown_callback(stage.aclose)

    store = os.environ.get("GAME_STORE")
    session = open_session(Path(store) if store else None, kind=kind)
    session.mascot = MASCOT  # the cards by text have whoever is on the tile
    roster_file = os.environ.get("PLAYERS_FILE")
    messenger = poller = roster = None
    veterans = ()
    if roster_file:
        from app.config import Settings
        from imessage.client import ChertMessenger
        from imessage import kmk as kmk_texts, this_or_that as tot_texts
        from imessage.play import handle_text, load_roster, poll_forever

        messenger = ChertMessenger.from_settings(Settings.from_env())
        # Nobody is joined up front: the host can't see who is on the call, so
        # each player texts in at the start (`host.check_in`).
        roster = load_roster(Path(roster_file))
        veterans = tuple(roster)  # a copy: check-in adds this call's new players to `roster`
        poller = asyncio.create_task(poll_forever(
            session, messenger, roster=roster, roster_file=Path(roster_file),
            handle={"impostor": handle_text, KISS_MARRY_KILL: kmk_texts.handle_text,
                    THIS_OR_THAT: tot_texts.handle_text}[kind]))

    async def on_shutdown() -> None:
        stop_waiting()
        if poller:
            poller.cancel()
        # Everyone left or the call dropped: end the session (docs/EDGE_CASES.md).
        await session.run(lambda g: g.end_session())
        if messenger:
            await messenger.aclose()

    ctx.add_shutdown_callback(on_shutdown)
    await ready.wait()  # the host's first line is the greeting, inside Chert's 10 s

    game = session.game
    if sounds.missing():
        log.warning("no sound effect files for: %s", ", ".join(sounds.missing()))
    voice = VoiceCall(voice_session, text=texted(game) if messenger and kind == "impostor" else None,
                      direct=line_direction(),
                      accepts={"choice": picks(game)} if kind == THIS_OR_THAT else None)
    call = voice.call
    if stage is not None:  # the tile follows the game: names, icons, the countdown
        from facetime.kmk import KissMarryKillDirector
        from facetime.scenes import Director
        from facetime.this_or_that import ThisOrThatDirector

        director = {"impostor": Director, KISS_MARRY_KILL: KissMarryKillDirector,
                    THIS_OR_THAT: ThisOrThatDirector}[kind](game)
        stage.follow(director.scene)
        call = director.watch(call)
    act = hint_names(stt, game, session.run)
    if kind == "impostor":
        playing = impostor(session, messenger, call, act=act, room=ctx.room,
                           checkin=roster is not None, veterans=veterans)
    elif kind == KISS_MARRY_KILL:
        from facetime import kmk

        playing = kmk.host_session(
            game, call, act=act, room=ctx.room, checkin=roster is not None, veterans=veterans,
            call_limit=CALL_LIMIT, **kiss_marry_kill(session, messenger, random.Random()))
    else:
        from facetime import this_or_that as tot

        playing = tot.host_session(
            game, call, act=act, room=ctx.room, checkin=roster is not None, veterans=veterans,
            call_limit=CALL_LIMIT, **this_or_that(session, messenger, random.Random()))

    try:
        result = await until_closed(voice_session, playing, room=ctx.room)
        log.info("session over: %s", getattr(result, "outcome", "played") if result else "no game")
    finally:
        voice.close()
    ctx.shutdown(reason="game over")


if __name__ == "__main__":
    cli.run_app(server)
