"""FaceTime host agent: first skeleton for the CHE-7 spike.

It joins the call, greets once FaceTime is ready, then holds a simple
conversation so we can check audio both ways. No game logic yet (CHE-20).

Run (terminal 1):  python -m facetime.agent dev
Then (terminal 2): chert doctor && chert dev
"""

import logging
import os

from dotenv import load_dotenv
from livekit.agents import Agent, AgentServer, AgentSession, AutoSubscribe, JobContext, cli, room_io

from facetime.bridge import RoomClosed, wait_for_bridge
from facetime.diagnostics import observe
from facetime.greet import greet_on_bridge_ready

load_dotenv()

# Must match AGENT_NAME used by `chert dev`, and be unique to our team.
AGENT_NAME = os.environ.get("AGENT_NAME") or "chert-imposter-host"

# Spike defaults. These run on LiveKit Inference, so they only need the
# LIVEKIT_* keys of a LiveKit Cloud project. Swap freely in CHE-20.
STT_MODEL = "deepgram/nova-3"
LLM_MODEL = "openai/gpt-4.1-mini"
TTS_MODEL = "cartesia/sonic-3"

GREETING = "Hey, it's your Impostor host. Can everybody hear me? Say your name so I know who's here."

INSTRUCTIONS = (
    "You are the host of a party game on a group FaceTime call. "
    "For now you are only testing the connection: confirm you can hear each "
    "person, repeat back their name, and keep every reply to one short sentence."
)

log = logging.getLogger("facetime.agent")

server = AgentServer()


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: JobContext) -> None:
    try:
        await start_session(ctx)
    except RoomClosed:
        # Chert recycles the waiting room every few minutes. Nothing to do.
        log.info("waiting room closed before a caller joined")


async def start_session(ctx: JobContext) -> AgentSession:
    # Join at once. `chert dev` keeps a waiting room with the agent already in it.
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)

    session = AgentSession(stt=STT_MODEL, llm=LLM_MODEL, tts=TTS_MODEL)
    ctx.add_shutdown_callback(observe(ctx.room, session))

    # Don't open the (paid) model session until the FaceTime bridge is in the
    # room. Doctor test jobs may end without one. Bind to the bridge itself, not
    # the first participant: every person on the call arrives through it.
    caller = await wait_for_bridge(ctx.room)

    # Start the session now, before Chert's ready signal: it publishes the agent's
    # one audio track, and the FaceTime bridge only reports ready once it's there.
    await session.start(
        agent=Agent(instructions=INSTRUCTIONS),
        room=ctx.room,
        room_options=room_io.RoomOptions(
            participant_identity=caller.identity,
            video_input=False,
            text_input=False,
            close_on_disconnect=True,
            delete_room_on_close=False,
        ),
    )

    # Greet once, on Chert's bridge_ready signal; never just because someone joined.
    stop_greeting = greet_on_bridge_ready(
        ctx.room, lambda: session.say(GREETING, allow_interruptions=False)
    )

    async def on_shutdown() -> None:
        stop_greeting()

    ctx.add_shutdown_callback(on_shutdown)
    return session


if __name__ == "__main__":
    cli.run_app(server)
