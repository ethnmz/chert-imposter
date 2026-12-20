"""Publish a temporary winner card from the same LiveKit participant as audio."""
import asyncio

from livekit import rtc
from PIL import Image, ImageDraw, ImageFont

from game import name_key
from game.script import winner_caption


def fit(draw, text, size, width=800, smallest=22):
    """Shrink, then truncate, so text stays inside the card."""
    while size > smallest and draw.textlength(text, font=ImageFont.load_default(size)) > width:
        size -= 2
    font = ImageFont.load_default(size)
    while len(text) > 1 and draw.textlength(text, font=font) > width:
        text = text[:-2] + "…"
    return text, font


def card(result):
    image = Image.new("RGB", (960, 540), "#11182c")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((54, 40, 906, 500), 36, fill="#1d2945")
    top = sorted(result.scores.items(), key=lambda kv: (-kv[1], name_key(kv[0])))[:3]  # same order as script.scoreboard
    lines = (
        (100, f"IMPOSTOR  ·  GAME {result.game_number}", 26, "#91caff"),
        (185, winner_caption(result), 76, "#fff7dc"),
        (270, f"{result.impostor} was the Impostor", 36, "#ffd28a"),
        (330, f"Group: {result.common_word}   ·   Impostor: {result.odd_word}", 30, "#e6ecff"),
        (400, "   ".join(f"{name} {score}" for name, score in top), 30, "#65e3be"),
        (458, "Vote tied" if len(result.accused) > 1 else "Thanks for playing",
         22, "#91caff"),
    )
    for y, text, size, color in lines:
        text, font = fit(draw, text, size)
        draw.text((480, y), text, font=font, anchor="mm", fill=color)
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
