"""Input-switching experiment for LiveKit probe rooms only."""
import json
import logging
import re

from livekit.agents import AgentServer, JobContext, cli

from facetime.agent import AGENT_NAME, start_session

if not re.fullmatch(r"probe-[a-f0-9]{16}", AGENT_NAME):
    raise RuntimeError("Start this worker through livekit_probe.py --switch")

server = AgentServer()


@server.rtc_session(agent_name=AGENT_NAME)
async def experiment(ctx: JobContext):
    if ctx.job.room.name != AGENT_NAME:
        raise RuntimeError("Unexpected probe room")
    session = await start_session(ctx)

    def focus(*_):
        turn = json.loads(ctx.room.metadata or "{}").get("probe_turn")
        if turn in (0, 2) and f"tester{turn}" in ctx.room.remote_participants:
            session.room_io.set_participant(f"tester{turn}")
            logging.getLogger(__name__).info("probe switched %d", turn)

    ctx.room.on("room_metadata_changed", focus)

    async def stop():
        ctx.room.off("room_metadata_changed", focus)

    ctx.add_shutdown_callback(stop)


if __name__ == "__main__":
    cli.run_app(server)
