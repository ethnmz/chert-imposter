"""Opt-in: our line calls two phones, to see what Chert's participant feed sends (CHE-22).

    python -m tools.group_call_probe --check   places no call: LiveKit, the key and the listener
    python -m tools.group_call_probe           asks for two numbers, then rings both (uses line minutes)

Both phones must have joined our Chert project by text. Ask Ethan before using
the line. The probe stays silent on the call, and hangs up on Ctrl+C or after
4.5 minutes. It prints the shape of each message, never full phone numbers,
handles or other text in it. Add `2>/dev/null` to hide LiveKit's own output.
"""
import asyncio
import json
import logging
import re
import signal
import sys
import time
import uuid
from collections import Counter
from datetime import timedelta
from pathlib import Path

import httpx
from dotenv import dotenv_values
from livekit import api, rtc

from facetime import participants
from facetime.diagnostics import field_names, observe
from imessage.client import BASE_URL

AGENT = "group-call-probe"
MAX_SECONDS = 270
KEYS = ("LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET", "CHERT_FACETIME_API_KEY",
        "CHERT_PROJECT_ID", "CHERT_FACETIME_LINE_ID")
log = logging.getLogger("group_call_probe")


def phone(text):
    """A typed US number as +1 and ten digits, or None."""
    digits = re.sub(r"\D", "", text)
    digits = digits if len(digits) == 11 else "1" + digits
    return "+" + digits if re.fullmatch(r"1[2-9]\d{9}", digits) else None


def shape(value, key=""):
    """A message's structure, with any text or number that could identify someone hidden."""
    if isinstance(value, dict):
        return {field_names([k]): shape(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [shape(v, key) for v in value]
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value if key in ("observed_at_ms", "version") else "<number>"
    if re.fullmatch(r"p\d{1,2}", value):
        return value
    if key in ("type", "event", "kind", "state", "status") and field_names([value]) == value:
        return value
    return "<text>"


def hide_numbers(text):
    return re.sub(r"\+?\d[\d ()-]{6,}", "<number>", str(text))


def token(env, room, identity):
    grants = api.VideoGrants(room_join=True, room=room, can_publish=True, can_subscribe=True,
                             can_publish_data=True)
    return (api.AccessToken(env["LIVEKIT_API_KEY"], env["LIVEKIT_API_SECRET"])
            .with_identity(identity).with_ttl(timedelta(minutes=15)).with_grants(grants).to_jwt())


async def silence(source):
    while True:  # Chert needs one unmuted audio track from the agent
        await source.capture_frame(rtc.AudioFrame.create(48000, 1, 480))


async def rehearse(env, http, name):
    """Send ourselves one made-up message on the feed's topic and one on another."""
    reply = await http.get("calls", params={"limit": 1})
    log.info("Chert key: HTTP %s", reply.status_code)
    helper = rtc.Room()
    await helper.connect(env["LIVEKIT_URL"], token(env, name, "helper"))
    try:
        message = json.dumps({"version": 1, "type": "roster", "observed_at_ms": time.time() * 1000,
                              "participants": [{"id": "p1", "handle": "***0100", "joined": True}]})
        for topic in (participants.TOPIC, "another.topic"):
            await helper.local_participant.publish_data(message, topic=topic)
        await asyncio.sleep(3)
    finally:
        await helper.disconnect()


async def call(env, http, name, phones):
    """Place the group call. Returns its id, or None if Chert refused."""
    reply = await http.post("calls", headers={"Idempotency-Key": f"probe-{uuid.uuid4()}"}, json={
        "direction": "outbound", "mode": "customer_managed", "line_id": env["CHERT_FACETIME_LINE_ID"],
        "recipients": [{"type": "phone_number", "value": p} for p in phones],
        "media": {"audio": True, "video": False}, "livekit_url": env["LIVEKIT_URL"],
        "participant_token": token(env, name, f"chert-bridge-{name}"),
        "remote_participant_identity": AGENT})
    try:
        body = reply.json()
    except ValueError:
        body = {}
    if reply.status_code != 201:
        error = body.get("error") if isinstance(body.get("error"), dict) else body
        log.info("Chert refused the call: HTTP %s %s: %s", reply.status_code, error.get("code"),
                 hide_numbers(error.get("message")))
        return None
    log.info("calling, call id %s", body["data"]["id"])
    return body["data"]["id"]


async def watch(http, call_id, stop):
    deadline, last = time.monotonic() + MAX_SECONDS, None
    while time.monotonic() < deadline:
        try:
            data = (await http.get(f"calls/{call_id}")).json().get("data", {})
            if data.get("status") != last:
                last = data.get("status")
                log.info("call status: %s", last)
            if last in ("ended", "failed"):
                log.info("reason: %s / %s", data.get("terminal_reason"), data.get("terminal_detail"))
                return
        except (httpx.HTTPError, ValueError):
            log.info("status check failed, still listening")
        if stop.is_set():
            return
        try:
            await asyncio.wait_for(stop.wait(), 3)
            await asyncio.sleep(3)  # Chert records why a call ended just after its bridge leaves
        except asyncio.TimeoutError:
            pass


async def main(check):
    env = dotenv_values(Path(__file__).parent.parent / ".env")
    missing = [key for key in KEYS if not env.get(key)]
    if missing:
        print("Missing from .env:", ", ".join(missing))
        return
    phones = [] if check else [phone(input(f"Phone {x} number: ")) for x in "AB"]
    if not check and (None in phones or phones[0] == phones[1]):
        print("Give two different phone numbers, 10 digits each.")
        return

    name = f"group-call-probe-{uuid.uuid4().hex[:8]}"
    room, stop, others, call_id, pump = rtc.Room(), asyncio.Event(), Counter(), None, None
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    finish = observe(room, rtc.EventEmitter())  # the same listener the host uses

    @room.on("data_received")
    def data(packet):
        if packet.topic != participants.TOPIC:
            others[field_names([(packet.topic or "").replace(".", "_")])] += 1
            return
        try:
            log.info("message %s", json.dumps(shape(json.loads(packet.data))))
        except ValueError:
            log.info("message is not JSON")

    @room.on("participant_disconnected")
    def left(peer):
        if peer.identity.startswith("chert-bridge-"):
            stop.set()

    http = httpx.AsyncClient(base_url=BASE_URL + "/", timeout=30, headers={
        "Authorization": f"Bearer {env['CHERT_FACETIME_API_KEY']}",
        "X-Chert-Project-Id": env["CHERT_PROJECT_ID"]})
    try:
        await room.connect(env["LIVEKIT_URL"], token(env, name, AGENT))
        source = rtc.AudioSource(48000, 1)
        await room.local_participant.publish_track(
            rtc.LocalAudioTrack.create_audio_track("agent", source),
            rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
        pump = asyncio.create_task(silence(source))
        if check:
            await rehearse(env, http, name)
        else:
            call_id = await call(env, http, name, phones)
            if call_id:
                await watch(http, call_id, stop)
    finally:
        if call_id:
            try:
                reply = await http.post(f"calls/{call_id}/end", json={},
                                        headers={"Idempotency-Key": f"probe-end-{uuid.uuid4()}"})
                log.info("hang up: HTTP %s", reply.status_code)
            except httpx.HTTPError:
                log.info("could not hang up: end the call on the phones")
        log.info("messages on other topics: %s", dict(others) or "none")
        await finish()
        if pump:
            pump.cancel()
        await room.disconnect()
        async with api.LiveKitAPI(env["LIVEKIT_URL"], env["LIVEKIT_API_KEY"],
                                  env["LIVEKIT_API_SECRET"]) as livekit:
            try:
                await livekit.room.delete_room(api.DeleteRoomRequest(room=name))
            except api.TwirpError:
                pass  # already closed
        await http.aclose()


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--check"]):
        sys.exit(__doc__)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    for logger in (log, logging.getLogger("facetime.diagnostics")):
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    asyncio.run(main("--check" in sys.argv))
