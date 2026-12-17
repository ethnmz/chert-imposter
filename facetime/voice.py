"""Connect the host's Call protocol to a LiveKit AgentSession.

Chert delivers a FaceTime call, group or not, as one `chert-bridge-<call id>`
participant carrying everyone's mixed audio (see facetime/bridge.py). Voice
can't identify who spoke. So attribution here is by directed turn: the host
names one player, opens a turn, and only speech that *starts* while that turn
is open counts as that player's answer. Speech already in progress when the
turn opened (crosstalk, the end of an earlier answer) is dropped, and the
host's text fallback (CHE-18) covers anything uncertain.

Run the session with no LLM (`AgentSession(stt=..., tts=...)`): it then never
replies on its own (livekit-agents skips the reply when `llm is None`), and
all speech comes from the deterministic host script.
"""
import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from facetime.turns import Turn, TurnCall

# Wait this long after the last final transcript, with the user silent, before
# treating the answer as complete. STT can split one answer into several finals.
SETTLE_SECONDS = 0.8

TextListener = Callable[[Turn, TurnCall], Awaitable[bool]]


class VoiceCall:
    """`call` is the TurnCall to hand to facetime.host.welcome/play."""

    def __init__(self, session: Any, text: TextListener | None = None,
                 settle: float = SETTLE_SECONDS):
        self._session = session
        self._text = text
        self._settle = settle
        self._open: Turn | None = None      # turn currently accepting voice
        self._speech: Turn | None = None    # turn open when current speech began
        self._pending_turn: Turn | None = None  # opens once crosstalk ends
        self._speaking = False
        self._parts: list[str] = []
        self._flush: asyncio.TimerHandle | None = None
        self.call = TurnCall(self.say, self._listen)
        session.on("user_state_changed", self._on_state)
        session.on("user_input_transcribed", self._on_transcript)

    def close(self) -> None:
        self._session.off("user_state_changed", self._on_state)
        self._session.off("user_input_transcribed", self._on_transcript)
        self._reset()

    async def say(self, text: str) -> None:
        # Close voice input first so the host's own prompt can't open a turn.
        self._open = None
        handle = self._session.say(text, allow_interruptions=False, add_to_chat_ctx=False)
        await handle.wait_for_playout()

    async def _listen(self, turn: Turn) -> bool:
        if turn.source == "text":
            self._open = None
            return bool(self._text) and await self._text(turn, self.call)
        self._reset()
        if self._speaking:
            # Speech that began before the turn opened can't count; the next
            # utterance can.
            self._open, self._pending_turn = None, turn
        else:
            self._open = turn
        return True

    def _reset(self) -> None:
        self._speech = None
        self._parts = []
        self._pending_turn = None
        if self._flush:
            self._flush.cancel()
            self._flush = None

    def _on_state(self, ev: Any) -> None:
        if ev.new_state == "speaking":
            self._speaking = True
            if self._speech is None:
                self._speech = self._open
            if self._flush:
                self._flush.cancel()
                self._flush = None
        elif ev.old_state == "speaking":
            self._speaking = False
            if self._pending_turn is not None:
                # The crosstalk ended; open the turn for a fresh utterance.
                self._open, self._pending_turn = self._pending_turn, None
            if self._parts:
                self._schedule()

    def _on_transcript(self, ev: Any) -> None:
        if not ev.is_final or self._speech is None or not ev.transcript.strip():
            return
        self._parts.append(ev.transcript.strip())
        if not self._speaking:
            self._schedule()

    def _schedule(self) -> None:
        if self._flush:
            self._flush.cancel()
        self._flush = asyncio.get_running_loop().call_later(self._settle, self._submit)

    def _submit(self) -> None:
        turn, text = self._speech, " ".join(self._parts)
        self._reset()
        if turn is not None and text:
            # Directed turn: the addressed player is the speaker (None for names).
            self.call.submit(turn, turn.player, text)
