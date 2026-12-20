"""Publish a temporary winner card from the same LiveKit participant as audio."""
import asyncio

from livekit import rtc
from PIL import Image, ImageDraw, ImageFont

from game.script import winner_caption


def card(result):
    image = Image.new("RGB", (960, 540), "#11182c")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((54, 50, 906, 490), 36, fill="#1d2945")
    for y, text, size, color in (
        (146, f"IMPOSTOR   /   GAME {result.game_number}", 30, "#91caff"),
        (261, winner_caption(result), 80, "#fff7dc"),
        (380, "VOTE TIED" if len(result.accused) > 1 else "ROUND COMPLETE", 30, "#65e3be"),
    ):
        draw.text((480, y), text, font=ImageFont.load_default(size), anchor="mm", fill=color)
    return rtc.VideoFrame(960, 540, rtc.VideoBufferType.RGBA, image.convert("RGBA").tobytes())


WINNER_SECONDS = 10


async def show_winner(room, result):
    from facetime.visualizer import stage_of

    frame = await asyncio.to_thread(card, result)
    stage = stage_of(room)
    if stage is not None:  # the host's tile is already on camera: show the card there
        await stage.hold(frame, WINNER_SECONDS)
        return
    source = rtc.VideoSource(frame.width, frame.height)
    track = rtc.LocalVideoTrack.create_video_track("winner", source)
    options = rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_CAMERA)
    participant = room.local_participant
    try:
        publication = await participant.publish_track(track, options)
        try:
            for _ in range(20):
                source.capture_frame(frame)
                await asyncio.sleep(0.5)
        finally:
            await participant.unpublish_track(publication.sid)
    finally:
        await source.aclose()
