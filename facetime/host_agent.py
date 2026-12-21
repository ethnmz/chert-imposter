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
  call each player texts their name to join; the names in the file are only
  labels for whoever keeps it. Words are texted
  (`deal_words`), texted answers are read (`poll_forever`), and the recap goes
  to the group (`send_recap`). GAME_STORE (optional) saves the game after
  every change so a restarted host resumes it.
- **Rehearsal** otherwise: names are collected by voice, nothing is texted, and
  the host says so out loud.

GAME_FORMAT picks how long a game runs: `quick` (default: one clue round, fits
Chert's 5-minute call) or `full` (up to 3 rounds). See docs/RULES.md.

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

from facetime import visualizer
from facetime.bridge import RoomClosed, wait_for_bridge
from facetime.diagnostics import observe
from facetime.greet import greet_on_bridge_ready
from facetime.host import CONFIRM_SECONDS, host_session, texted
from facetime.voice import VoiceCall

load_dotenv()

log = logging.getLogger("facetime.host_agent")

AGENT_NAME = os.environ.get("AGENT_NAME") or "chert-imposter-host"
STT_MODEL = "deepgram/nova-3"
TTS_MODEL = "cartesia/sonic-3"
# The host's voice. Default: ElevenLabs Flash v2.5 with Lauren (ElevenLabs'
# library voice DODLEQrClDo8wCz460ld). HOST_VOICE=cartesia switches back to
# sonic-3. ELEVEN_API_KEY must be in .env for the default.
ELEVEN_MODEL = "eleven_flash_v2_5"
ELEVEN_VOICE_ID = "DODLEQrClDo8wCz460ld"
# "quick" fits Chert's 5-minute call limit; "full" is up to 3 rounds (docs/RULES.md).
GAME_FORMAT = os.environ.get("GAME_FORMAT") or "quick"

server = AgentServer()


# Players wait in silence during a Claude call, so fail fast: the script's
# helpers catch the timeout and use their plain-code fallback.
CLAUDE_TIMEOUT = 8.0
CLAUDE_RETRIES = 1


def claude() -> anthropic.Anthropic | None:
    """The script's Claude helpers fall back to plain code without a client."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    return anthropic.Anthropic(timeout=CLAUDE_TIMEOUT, max_retries=CLAUDE_RETRIES)


def game_format(name: str | None = None):
    """The Format named by GAME_FORMAT. An unknown name falls back to quick."""
    from game import FORMATS, QUICK

    name = (name or GAME_FORMAT).strip().lower()
    if name not in FORMATS:
        log.warning("unknown GAME_FORMAT %r; using quick", name)
    return FORMATS.get(name, QUICK)


def open_session(store: Path | None, format=None):
    """The saved game, or a new one. A game whose call already ended is not
    resumed: the next call starts fresh (a crash mid-game still resumes, in
    its saved format). New games use `format` (default: GAME_FORMAT)."""
    from app.session import GameSession
    from game import Game, Phase

    def fresh():
        return GameSession(Game(format=format or game_format()), store=store)

    if store is None or not store.exists():
        return fresh()
    session = GameSession.load(store)
    if session.game.phase == Phase.ENDED:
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
        return await asyncio.to_thread(script.reveal_story, result, live)

    return pick_pair, questions, story


async def rehearsal_words(game, call, act):
    from game import Phase

    await call.say("This is a rehearsal, so no secret words are texted. "
                   "Give any clue you like.")
    await act(lambda g: g.close_confirmations() if g.phase == Phase.WORDS else None)


def texted_words(session, messenger, wait=CONFIRM_SECONDS, poll=0.5):
    """Text each word, then wait for replies (applied by the text poller).

    A player who can't be texted sits this game out, and the host says so. If
    that ends the game (they were the Impostor, or too few are left), return at
    once: `host_session` sees the phase and deals again.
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
        await call.say(script.words_sent())
        steps = int(wait / poll)
        for step in range(steps):
            if game.phase != Phase.WORDS:
                return
            if step == steps // 2:
                waiting = [p for p in game.players if p not in game.confirmed]
                if waiting:
                    await call.say(script.waiting_for_confirmations(waiting))
            await asyncio.sleep(poll)
        await act(lambda g: g.close_confirmations() if g.phase == Phase.WORDS else None)
    return deliver


def hint_names(stt, game, act):
    """Wrap `act` so speech-to-text is told the players' names.

    Whenever the roster changes (names said by voice, players.json, a player
    sitting out), the names go to Deepgram as keyterms, so "Max" is less often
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


def host_tts():
    """The host's text-to-speech: ElevenLabs by default, Cartesia with HOST_VOICE=cartesia."""
    if os.environ.get("HOST_VOICE", "elevenlabs").lower() == "cartesia":
        return TTS_MODEL
    from livekit.plugins import elevenlabs

    # Text normalization on, so scores and round numbers are read as words.
    return elevenlabs.TTS(voice_id=ELEVEN_VOICE_ID, model=ELEVEN_MODEL,
                          apply_text_normalization="on")


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: JobContext) -> None:
    try:
        await run_call(ctx)
    except RoomClosed:
        log.info("waiting room closed before a caller joined")


async def run_call(ctx: JobContext) -> None:
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    stt = inference.STT.from_model_string(STT_MODEL)  # what AgentSession builds from the string
    voice_session = AgentSession(stt=stt, tts=host_tts())  # no LLM: scripted host
    ctx.add_shutdown_callback(observe(ctx.room, voice_session))

    caller = await wait_for_bridge(ctx.room)
    await voice_session.start(
        agent=Agent(instructions="Scripted game host. Never reply on your own."),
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

    ready = asyncio.Event()
    stop_waiting = greet_on_bridge_ready(ctx.room, ready.set)

    # The host's FaceTime tile: a mascot that floats and talks with its voice. Decoration only, so
    # a failure is logged inside `visualizer.start` and the call goes on.
    stage = await visualizer.start(ctx.room, voice_session)
    if stage is not None:
        ctx.add_shutdown_callback(stage.aclose)

    store = os.environ.get("GAME_STORE")
    session = open_session(Path(store) if store else None)
    roster_file = os.environ.get("PLAYERS_FILE")
    messenger = poller = roster = None
    if roster_file:
        from app.config import Settings
        from imessage.client import ChertMessenger
        from imessage.play import load_roster, poll_forever

        messenger = ChertMessenger.from_settings(Settings.from_env())
        # Nobody is joined up front: each listed phone joins by texting a name
        # at the start of the call (`host.check_in`).
        roster = load_roster(Path(roster_file))
        poller = asyncio.create_task(poll_forever(session, messenger, roster=roster))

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
    voice = VoiceCall(voice_session, text=texted(game) if messenger else None)
    call = voice.call
    if stage is not None:  # the tile follows the game: names, icons, the countdown
        from facetime.scenes import Director

        director = Director(game, len(set(roster.values())) if roster else None)
        stage.follow(director.scene)
        call = director.watch(call)
    pick_pair, questions, story = claude_helpers(claude(), random.Random(), played_pairs())
    recap = None
    if messenger:
        from imessage.play import send_recap

        async def recap():
            log.info("recap sent: %s", await send_recap(session, messenger))

    try:
        result = await until_closed(voice_session, host_session(
            game, call,
            pick_pair=pick_pair,
            deliver_words=texted_words(session, messenger) if messenger else rehearsal_words,
            questions=questions, story=story, recap=recap,
            act=hint_names(stt, game, session.run), room=ctx.room,
            checkin=len(set(roster.values())) if roster else None,
        ), room=ctx.room)
        log.info("session over: %s", result.outcome if result else "no game")
    finally:
        voice.close()
    ctx.shutdown(reason="game over")


if __name__ == "__main__":
    cli.run_app(server)
