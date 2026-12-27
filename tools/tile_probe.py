"""Opt-in check of the host's video tile on LiveKit Cloud. Never invokes Chert.

A silent synthetic caller joins a unique room like Chert's bridge, lets the
host greet, and watches the host's video and audio for a few seconds. It
passes when the tile is published, the host is heard, the bars are taller
while the host speaks than while it is quiet, and the job exits by itself
after the caller hangs up. Real TTS runs (paid, a few
sentences).

    python -m tools.tile_probe <private .env>
"""
import asyncio
import os
import secrets
import subprocess
import sys
import time
from contextlib import AsyncExitStack
from pathlib import Path

import numpy as np
from dotenv import load_dotenv
from livekit import api, rtc

from tools.livekit_probe import remove_probe, stop_readers, stop_worker

WATCH_SECONDS = 16
SPEAKING = 500  # peak sample above this: the host is talking


def bar_share(frame) -> float:
    """Share of the picture covered by the bright bars (the background is near-black)."""
    rgba = frame.convert(rtc.VideoBufferType.RGBA)
    pixels = np.frombuffer(rgba.data, dtype=np.uint8).reshape(-1, 4)
    return float(np.mean(pixels[:, 2] > 170))


async def main():
    load_dotenv(sys.argv[1], override=True)
    name = "tileprobe-" + secrets.token_hex(6)
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "facetime.host_agent", "dev", "--no-reload",
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        cwd=Path(__file__).resolve().parents[1], stdin=subprocess.DEVNULL,
        env={**{k: v for k, v in os.environ.items() if k not in ("PLAYERS_FILE", "GAME_STORE")},
             "AGENT_NAME": name, "CHERT_BRIDGE_PREFIX": "caller", "PYTHONUNBUFFERED": "1"},
    )
    registered, problems = asyncio.Event(), []

    async def logs():
        async for raw in proc.stdout:
            line = raw.decode(errors="ignore")
            if "registered worker" in line:
                registered.set()
            if ("facetime.visualizer" in line or "Traceback" in line
                    or "did not exit in time" in line):
                problems.append(line.strip()[:200])

    logtask = asyncio.create_task(logs())
    tasks, sound, video = [], [], []  # (time, peak sample), (time, bar share, width)
    async with AsyncExitStack() as cleanup:
        cleanup.push_async_callback(stop_worker, proc, logtask)
        lk = await cleanup.enter_async_context(api.LiveKitAPI())
        await asyncio.wait_for(registered.wait(), 60)
        await lk.room.create_room(api.CreateRoomRequest(name=name, empty_timeout=60))
        cleanup.push_async_callback(remove_probe, lk, name)
        cleanup.push_async_callback(stop_readers, tasks)
        room = rtc.Room()
        cleanup.push_async_callback(room.disconnect)
        source = rtc.AudioSource(16000, 1)
        cleanup.push_async_callback(source.aclose)

        async def hear(track):
            stream = rtc.AudioStream(track, sample_rate=16000)
            try:
                async for event in stream:
                    samples = np.frombuffer(event.frame.data, dtype=np.int16)
                    sound.append((time.monotonic(), int(np.abs(samples).max(initial=0))))
            finally:
                await stream.aclose()

        async def watch(track):
            stream = rtc.VideoStream(track)
            try:
                async for event in stream:
                    video.append((time.monotonic(), bar_share(event.frame), event.frame.width))
            finally:
                await stream.aclose()

        def on_track(track, publication, who):
            reader = watch if track.kind == rtc.TrackKind.KIND_VIDEO else hear
            tasks.append(asyncio.create_task(reader(track)))

        async def silence():
            while True:
                await source.capture_frame(rtc.AudioFrame(b"\0" * 640, 16000, 1, 320))

        room.on("track_subscribed", on_track)
        token = (api.AccessToken().with_identity("caller-" + name)
                 .with_grants(api.VideoGrants(room_join=True, room=name)).to_jwt())
        await room.connect(os.environ["LIVEKIT_URL"], token)
        await room.local_participant.publish_track(
            rtc.LocalAudioTrack.create_audio_track("speech", source),
            rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
        tasks.append(asyncio.create_task(silence()))
        await lk.agent_dispatch.create_dispatch(
            api.CreateAgentDispatchRequest(room=name, agent_name=name))
        for _ in range(60):
            if room.remote_participants:
                break
            await asyncio.sleep(0.5)
        else:
            raise RuntimeError("agent never joined the room")
        await asyncio.sleep(3)  # like a call still connecting: the tile is up, the host is quiet
        ready = time.monotonic()
        await lk.room.update_room_metadata(api.UpdateRoomMetadataRequest(
            room=name, metadata='{"chert_bridge_ready":true}'))
        await asyncio.sleep(WATCH_SECONDS)
        await room.disconnect()  # hang up, then give the job time to exit by itself
        await asyncio.sleep(13)  # a job that hangs at shutdown is killed after 10 s

    def talking(moment):
        return any(abs(at - moment) < 0.15 and peak > SPEAKING for at, peak in sound)

    def quiet(moment):
        return not any(abs(at - moment) < 0.6 and peak > SPEAKING for at, peak in sound)

    loud = [share for at, share, _ in video if talking(at)]
    still = [share for at, share, _ in video if quiet(at)]
    before = [share for at, share, _ in video if at < ready]
    first_sound = next((at for at, peak in sound if peak > SPEAKING), None)
    print(f"video frames: {len(video)} ({len(before)} before bridge_ready), "
          f"width {video[0][2] if video else 0}, "
          f"{len(video) / max(1e-6, video[-1][0] - video[0][0]):.1f} fps" if len(video) > 1
          else f"video frames: {len(video)}")
    print("host heard:", "no" if first_sound is None else f"{first_sound - ready:.2f} s after ready")
    mean = lambda values: sum(values) / len(values) if values else 0.0  # noqa: E731
    print(f"bar share while speaking: {mean(loud):.4f} over {len(loud)} frames")
    print(f"bar share while quiet:    {mean(still):.4f} over {len(still)} frames")
    print("worker lines about the tile:", problems or "none")
    ok = (len(video) > 30 and before and first_sound is not None and loud and still
          and mean(loud) > 2 * mean(still) and not problems)
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(asyncio.run(main()))
