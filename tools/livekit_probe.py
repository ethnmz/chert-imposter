"""Opt-in LiveKit Cloud test using a unique room. Never invokes Chert."""

import asyncio, os, sys, secrets, re, wave, time, subprocess
from contextlib import AsyncExitStack
from pathlib import Path
from array import array
import traceback
from dotenv import load_dotenv
from livekit import rtc, api


async def stop_worker(proc, logs):
    try:
        if proc.returncode is None:
            try:
                proc.terminate()
            except ProcessLookupError:
                pass
        try:
            await asyncio.wait_for(proc.wait(), 10)
        except TimeoutError:
            proc.kill()
            await proc.wait()
    finally:
        logs.cancel()
        await asyncio.gather(logs, return_exceptions=True)


async def remove_probe(lk, name):
    # Let the worker finish closing the session before removing the room.
    request = api.ListRoomsRequest(names=[name])
    for _ in range(20):
        match = next(
            (r for r in (await lk.room.list_rooms(request)).rooms if r.name == name),
            None,
        )
        if match is None:
            return
        if not match.num_participants:
            break
        await asyncio.sleep(0.5)
    await lk.room.delete_room(api.DeleteRoomRequest(room=name))
    print("temporary room deleted")


async def stop_readers(tasks):
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def main():
    with wave.open(sys.argv[1]) as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (
            16000,
            1,
            2,
        ) or not 0 < w.getnframes() <= 160000:
            raise ValueError("Use up to ten seconds of mono 16 kHz PCM16")
        data = w.readframes(w.getnframes())
    load_dotenv(sys.argv[2], override=True)
    switch = "--switch" in sys.argv[3:]
    name = "probe-" + secrets.token_hex(8)
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "tools.switch_worker" if switch else "facetime.agent",
        "dev",
        "--no-reload",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        cwd=Path(__file__).resolve().parents[1],
        stdin=subprocess.DEVNULL,
        env=dict(os.environ, AGENT_NAME=name, CHERT_BRIDGE_PREFIX="tester", PYTHONUNBUFFERED="1"),
    )
    registered = asyncio.Event()

    async def logs():
        async for line in proc.stdout:
            s = line.decode(errors="ignore")
            if "registered worker" in s:
                registered.set()
            m = re.findall(
                r'registered worker|probe switched [02]|remote_peers=\d+ peak_peers=\d+ subscribed_audio=\d+|bridge_observed_ms=\d+|bridge_to_speaking_ms=\d+|turn_gap_ms=\d+|input_speech_ended|active_remote_peers=\d+|\b[A-Za-z]+Error\b|\bERROR\b|insufficient credits|not supported|not found|invalid model|[a-z]+\.py", line \d+',
                s,
            )
            if m and m != ["active_remote_peers=0"]:
                print("worker", m, flush=True)

    logtask = asyncio.create_task(logs())
    rooms = []
    sources = []
    tasks = []
    async with AsyncExitStack() as cleanup:
        cleanup.push_async_callback(stop_worker, proc, logtask)
        lk = await cleanup.enter_async_context(api.LiveKitAPI())
        await asyncio.wait_for(registered.wait(), 25)
        await lk.room.create_room(api.CreateRoomRequest(name=name, empty_timeout=45))
        cleanup.push_async_callback(remove_probe, lk, name)
        clients = await cleanup.enter_async_context(AsyncExitStack())
        cleanup.push_async_callback(stop_readers, tasks)
        sound = asyncio.Event()
        first = [0]

        async def hear(track):
            stream = rtc.AudioStream(track, sample_rate=16000)
            try:
                async for event in stream:
                    if (
                        max(map(abs, array("h", event.frame.data.tobytes())), default=0)
                        > 500
                    ):
                        if not sound.is_set():
                            first[0] = time.monotonic()
                            sound.set()
            finally:
                await stream.aclose()

        async def join(i):
            r = rtc.Room()
            rooms.append(r)
            if i == 0:

                def sub(t, p, u):
                    if t.kind == rtc.TrackKind.KIND_AUDIO and not u.identity.startswith(
                        "tester"
                    ):
                        tasks.append(asyncio.create_task(hear(t)))

                r.on("track_subscribed", sub)
            token = (
                api.AccessToken()
                .with_identity("tester" + str(i))
                .with_grants(api.VideoGrants(room_join=True, room=name))
                .to_jwt()
            )
            clients.push_async_callback(r.disconnect)
            await r.connect(os.environ["LIVEKIT_URL"], token)
            src = rtc.AudioSource(16000, 1)
            sources.append(src)
            clients.push_async_callback(src.aclose)
            track = rtc.LocalAudioTrack.create_audio_track("speech", src)
            await r.local_participant.publish_track(
                track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
            )

        await join(0)
        await lk.agent_dispatch.create_dispatch(
            api.CreateAgentDispatchRequest(room=name, agent_name=name)
        )
        for _ in range(100):
            if tasks:
                break
            await asyncio.sleep(0.2)
        if not tasks:
            raise RuntimeError("no agent audio track")
        start = time.monotonic()
        await lk.room.update_room_metadata(
            api.UpdateRoomMetadataRequest(
                room=name, metadata='{"chert_bridge_ready":true}'
            )
        )
        try:
            await asyncio.wait_for(sound.wait(), 12)
            print(
                "signal request to non-silent audio ms",
                round(1000 * (first[0] - start)),
            )
        except TimeoutError:
            print(
                "worker exit",
                proc.returncode,
                "reader done",
                tasks[0].done(),
                "logs done",
                logtask.done(),
            )
            for t in [tasks[0], logtask]:
                if t.done():
                    t.result()
            raise RuntimeError("no greeting audio")
        for j in range(1, 3):
            await join(j)
        await asyncio.sleep(2)
        print("remote counts", [len(r.remote_participants) for r in rooms])
        await asyncio.sleep(6)
        for i in (2, 0):
            if switch:
                await lk.room.update_room_metadata(
                    api.UpdateRoomMetadataRequest(
                        room=name, metadata='{"probe_turn":%d}' % i
                    )
                )
                await asyncio.sleep(1)
            sound.clear()
            for pos in range(0, len(data) + 64000, 640):
                await sources[i].capture_frame(
                    rtc.AudioFrame(
                        data[pos : pos + 640].ljust(640, b"\0"), 16000, 1, 320
                    )
                )
                if pos == 0:
                    begin = time.monotonic()
            try:
                await asyncio.wait_for(sound.wait(), 8)
                print(
                    "peer",
                    i,
                    "reply audio ms relative to sample end",
                    round((first[0] - begin - len(data) / 32000) * 1000),
                )
            except TimeoutError:
                print("peer", i, "no reply audio")
                if i == 0 or switch:
                    raise
            await asyncio.sleep(4)


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[3:] not in ([], ["--switch"]):
        sys.exit("usage: livekit_probe.py sample.wav private.env [--switch]")
    try:
        asyncio.run(asyncio.wait_for(main(), 145))
    except Exception as exc:
        print(
            "failed",
            type(exc).__name__,
            [
                (Path(f.filename).name, f.lineno)
                for f in traceback.extract_tb(exc.__traceback__)
            ],
        )
        sys.exit(1)
    print("probe complete")
