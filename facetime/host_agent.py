"""FaceTime game host worker (CHE-20).

Same call setup as facetime/agent.py (CHE-7): bind to the Chert bridge, start
the voice session before readiness, speak first on bridge_ready. Then the
deterministic host script runs the game. The session has no LLM, so the host
never improvises; Claude only picks which clue to question.

Run (terminal 1):  python -m facetime.host_agent dev
Then (terminal 2): chert dev --agent <AGENT_NAME>

Rehearsal mode (the default until CHE-18 and CHE-11 land): no secret words are
texted and a fixed word pair is used, and the host says so out loud. It still
exercises names, clue turns, questioning, the timer, votes, the reveal and the
winner card. CHE-19 swaps in GameSession.run, real word texts and word pairs
through `host_session`'s arguments.
"""
import asyncio
import logging
import os

from anthropic import AsyncAnthropic
from dotenv import load_dotenv
from livekit.agents import Agent, AgentServer, AgentSession, AutoSubscribe, JobContext, cli, room_io

from facetime.bridge import RoomClosed, wait_for_bridge
from facetime.diagnostics import observe
from facetime.greet import greet_on_bridge_ready
from facetime.host import direct, host_session
from facetime.question import interrogator
from facetime.voice import VoiceCall

load_dotenv()

log = logging.getLogger("facetime.host_agent")

AGENT_NAME = os.environ.get("AGENT_NAME") or "chert-imposter-host"
# Claude picks which clue to question. Override per environment.
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL") or "claude-opus-5-5"
STT_MODEL = "deepgram/nova-3"
TTS_MODEL = "cartesia/sonic-3"

server = AgentServer()


async def rehearsal_pair():
    from game import WordPair

    return WordPair("Candy", "Sour Patch Kids", "Swedish Fish")


async def rehearsal_words(game, call, act):
    from game import Phase

    await call.say("This is a rehearsal, so no secret words are texted. "
                   "Give any clue you like.")
    await act(lambda g: g.close_confirmations() if g.phase == Phase.WORDS else None)


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: JobContext) -> None:
    try:
        await run_call(ctx)
    except RoomClosed:
        log.info("waiting room closed before a caller joined")


async def run_call(ctx: JobContext) -> None:
    from game import Game

    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    session = AgentSession(stt=STT_MODEL, tts=TTS_MODEL)  # no LLM: scripted host
    ctx.add_shutdown_callback(observe(ctx.room, session))

    caller = await wait_for_bridge(ctx.room)
    await session.start(
        agent=Agent(instructions="Scripted game host. Never reply on your own."),
        room=ctx.room,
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

    async def on_shutdown() -> None:
        stop_waiting()

    ctx.add_shutdown_callback(on_shutdown)
    await ready.wait()  # the host's first line is the greeting, inside Chert's 10 s

    voice = VoiceCall(session)
    game = Game()
    try:
        result = await host_session(
            game, voice.call,
            choose_question=interrogator(AsyncAnthropic(), CLAUDE_MODEL),
            pick_pair=rehearsal_pair,
            deliver_words=rehearsal_words,
            act=direct(game),
            room=ctx.room,
        )
        log.info("session over: %s", result.outcome if result else "no game")
    finally:
        voice.close()
    ctx.shutdown(reason="game over")


if __name__ == "__main__":
    cli.run_app(server)
