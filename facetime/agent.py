"""FaceTime host agent: first skeleton for the CHE-7 spike.

It joins the call, greets once FaceTime is ready, then holds a simple
conversation so we can check audio both ways. No game logic yet (CHE-20).

Run (terminal 1):  python -m facetime.agent dev
Then (terminal 2): chert doctor && chert dev
"""

import asyncio
import os

from dotenv import load_dotenv
from livekit.agents import Agent, AgentServer, AgentSession, JobContext, cli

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

server = AgentServer()


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: JobContext) -> None:
    # Join at once. `chert dev` keeps a waiting room with the agent already in it.
    await ctx.connect()

    # Wait for Chert's signal before opening the (paid) model session.
    ready = asyncio.Event()
    greet_on_bridge_ready(ctx.room, ready.set)
    await ready.wait()

    # The session publishes the one audio track Chert allows per call.
    session = AgentSession(stt=STT_MODEL, llm=LLM_MODEL, tts=TTS_MODEL)
    await session.start(agent=Agent(instructions=INSTRUCTIONS), room=ctx.room)
    session.say(GREETING, allow_interruptions=False)


if __name__ == "__main__":
    cli.run_app(server)
