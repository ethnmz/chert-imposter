"""Connect the host's Call protocol to a LiveKit AgentSession.

Chert delivers a FaceTime call, group or not, as one `chert-bridge-<call id>`
participant carrying everyone's mixed audio (see facetime/bridge.py). Voice
can't identify who spoke. So attribution here is by directed turn: the host
names one player, opens a turn, and only speech that *starts* while that turn
is open counts as that player's answer. Speech already in progress when the
turn opened (crosstalk, the end of an earlier answer) is dropped, and the
host's text fallback (CHE-18) covers anything uncertain.

Clues and explanations are more forgiving (CHE-30), because a one-word clue is
easy to lose. LiveKit sends speech-to-text silence while the host talks, but
voice activity still sees the real audio. So when speech begins over the prompt
(an eager player, or the host's echo from a phone), its transcript holds only
what was said after the prompt, and it counts, minus any echo of the prompt.
A word too short for voice activity counts too, and voice stays open while the
host waits for a texted clue. Thinking sounds are dropped, and an "um" on its own is
not an answer: the host keeps listening (CHE-46). Votes and yes/no answers keep the
strict rule.

The discussion is different: nobody is addressed and people talk over each other
without a pause, so every finished piece of speech is passed on as it arrives.

Shouted picks (This or That) come one after another with no pause, so they are read from
the words while speech-to-text is still hearing them, and one piece of speech can hold
several. They queue up, and each "shouts" turn takes the next.

Run the session with no LLM (`AgentSession(stt=..., tts=...)`): it then never
replies on its own (livekit-agents skips the reply when `llm is None`), and
all speech comes from the deterministic host script.
"""
import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any

from facetime import sounds
from facetime.turns import Turn, TurnCall
from game.script import without_fillers

# Wait this long after the last final transcript, with the user silent, before
# treating the answer as complete. STT can split one answer into several finals.
SETTLE_SECONDS = 0.8

# Any words are a valid answer to these, so losing one is worse than a stray word.
OPEN_ANSWERS = frozenset({"clue", "explanation", "picks"})
# Sounds some speech-to-text writes down: "(laughs)", "[music]".
SOUND_TAG = re.compile(r"\([^)]*\)|\[[^\]]*\]")

log = logging.getLogger(__name__)

TextListener = Callable[[Turn, TurnCall], Awaitable[bool]]


def without_echo(text: str, prompt: str) -> str:
    """`text` minus the end of `prompt`, if it starts with it: after "Ana, your
    clue?", "Your clue? White." is "White." and "your clue" is ""."""
    def plain(word):
        return re.sub(r"\W", "", word.casefold())

    heard = text.split()
    asked = [w for w in map(plain, prompt.split()) if w]
    for n in range(min(len(heard), len(asked)), 0, -1):
        if [plain(w) for w in heard[:n]] == asked[-n:]:
            return " ".join(heard[n:])
    return text


class VoiceCall:
    """`call` is the TurnCall to hand to facetime.host.welcome/play."""

    def __init__(self, session: Any, text: TextListener | None = None,
                 settle: float = SETTLE_SECONDS,
                 direct: Callable[[str], str] | None = None,
                 shouts: Callable[[str], list[str]] | None = None):
        self._split = shouts                # the picks in some words, in order
        self._shouting = False              # picks are being collected
        self._shouts: list[str] = []        # heard, and not yet taken by a turn
        self._taken = 0                     # picks already read from the speech in progress
        self._session = session
        self._text = text
        self._settle = settle
        self._direct = direct  # adds a stage direction to a line, for voices that act
        self._open: Turn | None = None      # turn currently accepting voice
        self._speech: Turn | None = None    # turn open when current speech began
        self._pending_turn: Turn | None = None  # opens once crosstalk ends
        self._speaking = False
        self._parts: list[str] = []
        self._flush: asyncio.TimerHandle | None = None
        self._discussion: Turn | None = None  # passing on everything that is said
        self._heard: list[str] = []         # said while the host was between two receives
        self._skip = False                  # the next piece began before the discussion opened
        self._prompt = ""                   # what the host just said, until a turn uses it
        self._prompting = False             # the host is talking
        self._over_prompt = False           # the current speech began while the host talked
        self._echo = ""                     # prompt that may be echoed in this turn's speech
        self._quiet = False                 # the turn opened after a prompt with nobody speaking
        self.call = TurnCall(self.say, self._listen, self.effect)
        session.on("user_state_changed", self._on_state)
        session.on("user_input_transcribed", self._on_transcript)

    def close(self) -> None:
        self._session.off("user_state_changed", self._on_state)
        self._session.off("user_input_transcribed", self._on_transcript)
        self._reset()

    async def say(self, text: str) -> None:
        # Close voice input first so the host's own prompt can't open a turn.
        self._open = self._discussion = None
        self._heard, self._shouts, self._shouting = [], [], False
        self._over_prompt = False
        self._prompt, self._prompting = text, True
        if self._direct is not None:
            text = self._direct(text)  # after `_prompt`: a stage direction is never echoed
        try:
            handle = self._session.say(text, allow_interruptions=False, add_to_chat_ctx=False)
            await handle.wait_for_playout()
        finally:
            self._prompting = False

    async def effect(self, name: str) -> None:
        """Play a sound effect on the host's own audio track, and return once it has played.

        Like a line, it closes voice input, so it is never taken for an answer.
        A missing file or a failure means silence: the game goes on.
        """
        frames = sounds.frames(name)
        if not frames:
            return
        self._open = self._discussion = None
        self._heard, self._shouts, self._shouting = [], [], False

        async def audio():
            for frame in frames:
                yield frame
        try:
            handle = self._session.say("", audio=audio(), allow_interruptions=False,
                                       add_to_chat_ctx=False)
            await handle.wait_for_playout()
        except Exception:
            log.warning("could not play the %s sound", name, exc_info=True)

    async def _listen(self, turn: Turn) -> bool:
        if turn.source == "text":
            self._open = None
            if turn.kind in OPEN_ANSWERS:
                self._open_voice(turn)  # they may just say it again
            if self._text is None:  # a rehearsal: voice is the only way to answer
                return turn.kind in OPEN_ANSWERS
            return await self._text(turn, self.call)
        self._open_voice(turn)
        return True

    def _open_voice(self, turn: Turn) -> None:
        self._reset()
        prompt, self._prompt = self._prompt, ""
        if turn.kind == "shouts":
            self._open, self._discussion, self._shouting = turn, None, True
            if self._shouts:
                self._next_shout()
            return
        if turn.kind == "discussion":
            if self._discussion is None:
                # The piece in progress may be the host's own "say let's vote",
                # echoed by a phone. What follows it counts.
                self._skip = self._speaking
            self._open, self._discussion = None, turn
            if self._heard:
                self.call.submit(turn, None, self._heard.pop(0))
            return
        self._discussion = None
        forgiving = bool(prompt) and turn.kind in OPEN_ANSWERS
        if self._speaking and self._over_prompt and forgiving:
            log.info("%s: counting speech that began over the prompt", turn.kind)
            self._open = self._speech = turn
            self._echo = prompt
        elif self._speaking:
            # Speech that began before the turn opened can't count; the next
            # utterance can.
            self._open, self._pending_turn = None, turn
        else:
            self._open = turn
            self._quiet = forgiving
            self._echo = prompt if forgiving else ""

    def _reset(self) -> None:
        self._speech = None
        self._parts = []
        self._pending_turn = None
        self._echo = ""
        self._quiet = False
        if self._flush:
            self._flush.cancel()
            self._flush = None

    def _on_state(self, ev: Any) -> None:
        if ev.new_state == "speaking":
            self._speaking = True
            self._over_prompt = self._prompting
            self._skip = False  # new speech, not what was in progress at the opening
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
        words = SOUND_TAG.sub("", ev.transcript).strip()  # "(laughs)" isn't an answer
        if self._split is not None and self._hear_shouts(words, ev.is_final):
            return
        if not ev.is_final:
            return
        if not re.search(r"\w", words):  # nor is "..."
            return
        if self._discussion is not None:
            if self._skip:
                self._skip = False
            elif not self.call.submit(self._discussion, None, words):
                self._heard.append(words)
            return
        if self._speech is None and self._open and self._quiet and not self._speaking:
            log.info("%s: counting words voice activity missed", self._open.kind)
            self._speech = self._open
        if self._speech is None:
            if waiting := self._open or self._pending_turn:  # never log the words
                log.info("%s: dropped speech that began before the turn", waiting.kind)
            return
        self._parts.append(words)
        if not self._speaking:
            self._schedule()

    def _hear_shouts(self, words: str, final: bool) -> bool:
        """Queue the picks that are new in the speech so far. True if they were wanted.

        Each transcript repeats the whole piece of speech, so the picks already read are
        counted off, including in a final that arrives after its question is over."""
        picks = self._split(words)
        new = picks[self._taken:]
        self._taken = 0 if final else max(self._taken, len(picks))
        if not self._shouting:
            return False
        self._shouts += new
        if self._shouts:
            self._next_shout()
        return True

    def _next_shout(self) -> None:
        if self._open is not None and self.call.submit(self._open, None, self._shouts[0]):
            self._shouts.pop(0)
            self._open = None

    def _schedule(self) -> None:
        if self._flush:
            self._flush.cancel()
        self._flush = asyncio.get_running_loop().call_later(self._settle, self._submit)

    def _submit(self) -> None:
        turn, echo, said = self._speech, self._echo, " ".join(self._parts)
        text = without_echo(said, echo)
        if not text and turn is not None and turn.kind == "explanation" and not self._over_prompt:
            text = said  # "...was that the plan?" "The plan.": an answer, not an echo
        if turn is not None and turn.kind in OPEN_ANSWERS:
            text = without_fillers(text)  # "Um..." isn't a clue: it is still coming (CHE-46)
        self._reset()
        if not text:  # only an echo or an "um": the turn is still waiting, as it was
            self._echo, self._quiet = echo, True
        if turn is not None and text:
            # Directed turn: the addressed player is the speaker (None for names).
            self.call.submit(turn, turn.player, text)
