"""The host's sound effects, by name.

Each is a WAV file (16-bit, mono, 24 kHz) in `facetime/effects/`, made with
ElevenLabs sound effects and chosen by ear. The files are NOT in this public
repo: ElevenLabs' terms allow the sounds inside a game but not as loose audio
files. Copy the folder from a teammate, or point SOUNDS_DIR at it. A missing
file is a silent effect, so the game runs without them.

`facetime.host` decides when each one plays. None plays while the host waits
for an answer, and none depends on who the Impostor is before the reveal.
"""
import functools
import logging
import os
import wave
from pathlib import Path

import numpy as np
from livekit import rtc

log = logging.getLogger(__name__)

FOLDER = Path(__file__).parent / "effects"
FRAME_SECONDS = 0.02

EFFECTS = {
    "join": "a player has texted their name",
    "words_out": "the secret words have been texted",
    "round": "before the speaking order",
    "clue_in": "a clue was taken",
    "question": "before a follow-up question",
    "decide": "before \"another round, or guess the Impostor?\"",
    "go": "the discussion starts",
    "votes_done": "before \"all the votes are in\"",
    "drumroll": "between \"The Impostor was...\" and the name",
    "reveal": "after the name",
    "crew_wins": "the group wins",
    "imp_wins": "the Impostor wins",
    "scores": "before the scores",
    "bye": "after the host's last line",
}


def louder(frame: rtc.AudioFrame, decibels: float) -> rtc.AudioFrame:
    """`frame` with its volume changed. Peaks are rounded off instead of cut, so they don't crackle."""
    if not decibels:
        return frame
    wave_ = np.frombuffer(frame.data, dtype=np.int16) / 32768 * 10 ** (decibels / 20)
    size, knee = np.abs(wave_), 0.8
    size = np.where(size > knee, knee + (1 - knee) * np.tanh((size - knee) / (1 - knee)), size)
    return rtc.AudioFrame(data=(np.copysign(size, wave_) * 32767).astype(np.int16).tobytes(),
                          sample_rate=frame.sample_rate, num_channels=frame.num_channels,
                          samples_per_channel=frame.samples_per_channel)


def folder() -> Path:
    return Path(os.environ.get("SOUNDS_DIR") or FOLDER)


def missing() -> list[str]:
    return [name for name in EFFECTS if not (folder() / f"{name}.wav").is_file()]


def frames(name: str) -> tuple[rtc.AudioFrame, ...]:
    """The effect as audio frames, or none if there is no usable file for it."""
    if name not in EFFECTS:
        log.warning("no sound effect is called %s", name)
        return ()
    return _load(folder() / f"{name}.wav")


@functools.lru_cache(maxsize=64)
def _load(path: Path) -> tuple[rtc.AudioFrame, ...]:
    try:
        with wave.open(str(path), "rb") as file:
            rate, channels = file.getframerate(), file.getnchannels()
            if file.getsampwidth() != 2:
                raise ValueError("not 16-bit audio")
            data = file.readframes(file.getnframes())
    except FileNotFoundError:
        return ()
    except (OSError, EOFError, ValueError, wave.Error):
        log.warning("could not read %s", path.name, exc_info=True)
        return ()
    size = int(rate * FRAME_SECONDS) * channels * 2
    data += bytes(-len(data) % size)  # silence up to a whole last frame
    return tuple(rtc.AudioFrame(data[i:i + size], rate, channels, size // 2 // channels)
                 for i in range(0, len(data), size))
