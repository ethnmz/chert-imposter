"""Publish a temporary winner card from the same LiveKit participant as audio."""
import asyncio

from livekit import rtc
from PIL import Image, ImageDraw

from game import name_key
from game.script import winner_caption

from facetime.look import ACCENT, INK, SCORE, SOFT, font as type_at


# In a group call FaceTime shows each person as a small square cut from the
# middle of their video. Everything on the card stays inside that square.
WIDTH, HEIGHT = 960, 540
SAFE = 470  # widest a line may be: the middle 540 px square, less a margin
HEADLINE, SMALLEST_HEADLINE = 104, 84


def fit(draw, text, size, width=SAFE, smallest=22):
    """Shrink, then truncate, so text stays inside the card."""
    while size > smallest and draw.textlength(text, font=type_at(size)) > width:
        size -= 2
    font = type_at(size)
    while len(text) > 1 and draw.textlength(text, font=font) > width:
        text = text[:-2] + "…"
    return text, font


TALLEST = 470  # all the lines together: clear of the tile's rounded corners


def headline(draw, caption, biggest=HEADLINE):
    """The winner in the biggest type that fits: one line, or two when the
    caption is too long to stay readable on one ("THE GROUP" / "WINS")."""
    words = caption.split()
    one = type_at(HEADLINE)
    while one.size > SMALLEST_HEADLINE and draw.textlength(caption, font=one) > SAFE:
        one = type_at(one.size - 2)
    if len(words) < 2 or draw.textlength(caption, font=one) <= SAFE:
        return [fit(draw, caption, min(one.size, biggest), smallest=40)]
    lines = [fit(draw, part, biggest, smallest=40) for part in (" ".join(words[:-1]), words[-1])]
    size = min(font.size for _, font in lines)  # both lines the same size
    return [(text, type_at(size)) for text, _ in lines]


def card(result, draw=None):
    """The winner card as a video frame. `draw`: another game's `card_image`."""
    image = (draw or card_image)(result)
    return rtc.VideoFrame(WIDTH, HEIGHT, rtc.VideoBufferType.RGBA, image.convert("RGBA").tobytes())


def card_image(result, foot=0, who=None):
    """The winner card as a picture. `foot` pixels along the bottom are left
    empty (for the mascot, when the card is shown on the host's tile). It is on
    `who`'s background, or Mellow's."""
    top = sorted(result.scores.items(), key=lambda kv: (-kv[1], name_key(kv[0])))[:3]  # same order as script.scoreboard
    return lines_image(winner_caption(result), (
        (f"{result.impostor} was the Impostor", 42, ACCENT, 26),
        (f"Group: {result.common_word}", 34, SOFT, 6),
        (f"Impostor: {result.odd_word}", 34, SOFT, 26),
        ("   ".join(f"{name} {score}" for name, score in top), 32, SCORE, 14),
        ("Vote tied" if len(result.accused) > 1 else "", 26, SOFT, 0),
    ), foot, who)


def lines_image(caption, lines, foot=0, who=None):
    """The last card of any game: `caption` as big as it fits, then smaller `lines`,
    each (text, size, colour, space below). Empty ones are left out. `who`: see `card_image`."""
    from facetime.mascots import MELLOW
    from facetime.visualizer import backdrop

    image = backdrop(who or MELLOW)
    draw = ImageDraw.Draw(image)
    shrink = 0.8 if foot else 1.0  # less room: the smaller lines give some up
    rest = []  # (text, font, colour, space below)
    for text, size, colour, gap in lines:
        if text:
            rest.append((*fit(draw, text, round(size * shrink)), colour, round(gap * shrink)))
    for biggest in range(HEADLINE, 40, -6):  # a smaller headline if the card is too tall
        first = [(text, font, INK, 2) for text, font in headline(draw, caption, biggest)]
        first[-1] = first[-1][:3] + (22,)
        lines = first + rest
        heights = [font.size * 1.12 for _, font, _, _ in lines]
        tall = sum(heights) + sum(gap for *_, gap in lines[:-1])
        if tall <= TALLEST - foot:
            break
    y = (HEIGHT - foot - tall) / 2
    for (text, font, colour, gap), height in zip(lines, heights):
        draw.text((WIDTH / 2, y + height / 2), text, font=font, anchor="mm", fill=colour)
        y += height + gap
    return image


WINNER_SECONDS = 10


async def show_winner(room, result, draw=None, won=None):
    """`draw` and `won` are for another game: its `card_image`, and if it's a happy ending."""
    from facetime.visualizer import stage_of

    stage = stage_of(room)
    if stage is not None:  # the host's tile is already on camera: show the card there
        from facetime.visualizer import CORNER_ROOM, Scene
        from game import Outcome

        image = await asyncio.to_thread(draw or card_image, result, CORNER_ROOM, stage.who)
        if won is None:
            won = result.outcome in (Outcome.CREW_WINS, Outcome.IMPOSTOR_WINS)
        mood = Scene(face="happy", hop=True) if won else Scene(face="sad")
        await stage.hold_card(image, WINNER_SECONDS, mood)
        return
    frame = await asyncio.to_thread(card, result, draw)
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
