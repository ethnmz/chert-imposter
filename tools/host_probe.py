"""Opt-in end-to-end run of the game host on LiveKit Cloud. Never invokes Chert.

One synthetic caller joins a unique room as a single participant, like Chert's
bridge: every "player" speaks through it. It reads the host's live transcript
and answers with prerecorded speech. Real STT, TTS and Claude run (paid).

    python tools/host_probe.py <answers dir> <private .env>

The answers dir holds 16 kHz mono PCM16 WAVs: count, ana, ben, cy, yes, no,
name_ana, name_ben, name_cy, clue, explain, decide, vote_ana, vote_ben.
"""
import asyncio
import os
import re
import secrets
import subprocess
import sys
import time
import wave
from contextlib import AsyncExitStack
from pathlib import Path

from dotenv import load_dotenv
from livekit import api, rtc

from tools.livekit_probe import remove_probe, stop_readers, stop_worker

TOPIC = "lk.transcription"


def load(folder):
    clips = {}
    for path in Path(folder).glob("*.wav"):
        with wave.open(str(path)) as w:
            if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (16000, 1, 2):
                raise ValueError(f"{path.name}: use mono 16 kHz PCM16")
            clips[path.stem] = w.readframes(w.getnframes())
    return clips


class Names:
    """Each player says their name until the host confirms it."""
    def __init__(self, keys):
        self.keys = list(keys)

    def pending(self):
        return self.keys[0] if self.keys else None

    def confirmed(self):
        if self.keys:
            self.keys.pop(0)


def answer_for(line, names):
    """Pick the caller's reply to one host line, or None to stay quiet."""
    t = line.lower()
    if "how many people" in t:
        return "count"
    if "your name" in t:
        return names.pending()
    if "is that right" in t:
        names.confirmed()
        return "yes"
    if "text me" in t:
        return None  # the text fallback offer: keep waiting for the voice prompt
    if t.endswith("your clue?"):
        return "clue"
    if "round or guess?" in t:
        return "decide"
    if "who's the impostor?" in t:
        return "vote_ana" if t.startswith("ben") else "vote_ben"
    if "who do you vote for" in t or "pick someone else" in t:
        return "vote_ana" if "ben" in t.split(",")[0] else "vote_ben"
    if "play again" in t:
        return "no"
    if t.rstrip().endswith("?") and re.match(r"^(ana|anna|ben|cy|sai),", t):
        return "explain"  # the interrogation question
    return None


async def main():
    clips = load(sys.argv[1])
    load_dotenv(sys.argv[2], override=True)
    name = "hostprobe-" + secrets.token_hex(6)
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "facetime.host_agent", "dev", "--no-reload",
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        cwd=Path(__file__).resolve().parents[1], stdin=subprocess.DEVNULL,
        env={**{k: v for k, v in os.environ.items() if k not in ("PLAYERS_FILE", "GAME_STORE")},
             "AGENT_NAME": name, "CHERT_BRIDGE_PREFIX": "caller", "PYTHONUNBUFFERED": "1"},
    )
    registered = asyncio.Event()
    stopped = asyncio.Event()  # the host noticed the caller hung up
    errors = []

    worker_log = open(os.environ.get("HOST_PROBE_WORKER_LOG", os.devnull), "w")

    async def logs():
        async for raw in proc.stdout:
            s = raw.decode(errors="ignore")
            worker_log.write(s)
            worker_log.flush()
            if "registered worker" in s:
                registered.set()
            if re.search(r"Traceback|\bERROR\b|[A-Za-z]+Error\b", s):
                errors.append(s.strip()[:200])
                print("worker error:", s.strip()[:200], flush=True)
            if "stopping the host" in s:
                stopped.set()
            m = re.search(r"session over: \S+|turn_gap_ms=\d+|remote_peers=\d+ peak_peers=\d+ "
                          r"subscribed_audio=\d+", s)
            if m:
                print("worker", m.group(0), flush=True)

    logtask = asyncio.create_task(logs())
    tasks, lines = [], asyncio.Queue()
    video = asyncio.Event()
    async with AsyncExitStack() as cleanup:
        cleanup.push_async_callback(stop_worker, proc, logtask)
        lk = await cleanup.enter_async_context(api.LiveKitAPI())
        await asyncio.wait_for(registered.wait(), 60)  # cold start can take ~20 s
        print("stage: worker registered", flush=True)
        await lk.room.create_room(api.CreateRoomRequest(name=name, empty_timeout=60))
        cleanup.push_async_callback(remove_probe, lk, name)
        cleanup.push_async_callback(stop_readers, tasks)

        room = rtc.Room()
        cleanup.push_async_callback(room.disconnect)
        source = rtc.AudioSource(16000, 1)
        cleanup.push_async_callback(source.aclose)
        mine = {}

        def on_text(reader, identity):
            async def read():
                text = await reader.read_all()
                own = reader.info.attributes.get("lk.transcribed_track_id") == mine.get("sid")
                if text.strip() and not own:
                    await lines.put((time.monotonic(), text.strip()))
            tasks.append(asyncio.create_task(read()))

        heard = []

        async def hear(track):
            stream = rtc.AudioStream(track, sample_rate=16000)
            try:
                async for event in stream:
                    frame = memoryview(event.frame.data).cast("h")
                    if frame and max(abs(x) for x in frame) > 500 and not heard:
                        heard.append(time.monotonic())
                        print("host audio heard", flush=True)
            finally:
                await stream.aclose()

        def on_track(track, pub, who):
            if track.kind == rtc.TrackKind.KIND_VIDEO:
                video.set()
            elif track.kind == rtc.TrackKind.KIND_AUDIO:
                tasks.append(asyncio.create_task(hear(track)))

        room.register_text_stream_handler(TOPIC, on_text)
        room.on("track_subscribed", on_track)
        token = (api.AccessToken().with_identity("caller-" + name)
                 .with_grants(api.VideoGrants(room_join=True, room=name)).to_jwt())
        await room.connect(os.environ["LIVEKIT_URL"], token)
        track = rtc.LocalAudioTrack.create_audio_track("speech", source)
        pub = await room.local_participant.publish_track(
            track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
        mine["sid"] = pub.sid
        print("stage: caller joined and publishing", flush=True)

        async def speak(key):
            data = clips[key]
            for pos in range(0, len(data) + 32000, 640):  # sample plus 1 s of silence
                await source.capture_frame(rtc.AudioFrame(
                    data[pos:pos + 640].ljust(640, b"\0"), 16000, 1, 320))
            return time.monotonic() - 1.0  # when the speech itself ended

        await lk.agent_dispatch.create_dispatch(
            api.CreateAgentDispatchRequest(room=name, agent_name=name))
        # Like Chert: the agent is already waiting in the room when the call
        # becomes ready. Setting bridge_ready before it joined made the probe
        # flaky (runs 3, 4 and 8 never saw the signal); real calls don't do that.
        for _ in range(60):
            if room.remote_participants:
                break
            await asyncio.sleep(0.5)
        else:
            raise RuntimeError("agent never joined the room")
        await asyncio.sleep(1)
        ready = time.monotonic()
        await lk.room.update_room_metadata(api.UpdateRoomMetadataRequest(
            room=name, metadata='{"chert_bridge_ready":true}'))
        print("stage: dispatched, bridge_ready set", flush=True)

        finished = False
        # HOST_PROBE_HANGUP_AFTER=N: the caller hangs up after N host lines, to check
        # the host stops cleanly instead of failing on its next line.
        hangup, hosted = int(os.environ.get("HOST_PROBE_HANGUP_AFTER") or 0), 0
        names = Names(["name_ana", "name_ben", "name_cy"])
        spoke_at, gaps, first = None, [], None
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            try:
                at, line = await asyncio.wait_for(lines.get(), 45)
            except TimeoutError:
                print("no host line for 45 s")
                break
            if first is None:
                first = at - ready
                print("first host line (transcript complete) after ready ms", round(first * 1000))
            if spoke_at is not None:
                gaps.append(at - spoke_at)
                spoke_at = None
            print("HOST:", line, flush=True)
            hosted += 1
            if hangup and hosted >= hangup:
                print(f"stage: caller hangs up after {hosted} host lines", flush=True)
                errors.clear()
                await room.disconnect()
                try:
                    await asyncio.wait_for(stopped.wait(), 20)
                except TimeoutError:
                    raise RuntimeError("host did not notice the hang-up") from None
                await asyncio.sleep(5)  # let the shutdown finish
                crash = [e for e in errors if re.search(r"Traceback|unhandled|isn't running", e)]
                print("host stopped on hang-up; crash lines:", crash or "none")
                if crash:
                    raise RuntimeError("host crashed after the hang-up")
                return
            if "heading out" in line.lower():
                finished = True
                break
            key = answer_for(line, names)
            if key:
                # Let the host finish this line before answering.
                await asyncio.sleep(0.4)
                spoke_at = await speak(key)
                print("  caller:", key, flush=True)
        await asyncio.sleep(3)
        print("host video track seen:", video.is_set())  # the tile, up all call
        if gaps:
            gaps.sort()
            print("answer end -> next host line complete, s: median",
                  round(gaps[len(gaps) // 2], 2), "range", round(gaps[0], 2), "-",
                  round(gaps[-1], 2), "n", len(gaps))
        print("worker errors:", errors[:5] or "none")
        if errors or not finished:
            raise RuntimeError("host did not finish the session cleanly")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: host_probe.py answers_dir private.env")
    try:
        asyncio.run(asyncio.wait_for(main(), 420))
    except Exception as exc:
        print("failed", type(exc).__name__, exc)
        sys.exit(1)
    print("host probe complete")
