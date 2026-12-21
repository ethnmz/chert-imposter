"""What the host's video tile shows at each moment of the game.

`Director` watches the game and the host's own lines and answers one question,
many times a second: which `Scene` should the tile (`facetime.visualizer`) show
now? It only reads the game. It never changes it, and never holds the host up.

    moment                              the tile shows
    ----------------------------------  -------------------------------------
    waiting for names by text           a phone, with a dot per player joined
    words texted, waiting for replies   an envelope, with a dot per reply
    a player's clue                     their name on a card, mascot listening
    a follow-up question                their name on a card, mascot listening
    "another round, or guess?"          two arrows; then each name on a card
    the group talks it out              a ring counting the seconds down
    the vote                            a question mark; each voter's name
    "all the votes are in"              a tick
    the story before the reveal         the mascot trembling
    the reveal                          an exclamation mark, then a happy face
    "play again?"                       a circular arrow
    goodbye                             a happy face (sad if nobody played)
"""
import time

from facetime.visualizer import Scene
from game import Phase, script

LABELS = {"clue": "Your clue", "explanation": "Question", "decision": "Round or guess?",
          "vote": "Your vote"}


class Director:
    def __init__(self, game, expected: int | None = None, clock=time.monotonic):
        self._game = game
        self._expected = expected  # how many phones can join by text, if any
        self._clock = clock
        self._waiting: tuple[str | None, str, str] | None = None  # (player, kind, source)
        self._saying: str | None = None
        self._timer: tuple[float, float] | None = None  # (started, seconds) of the discussion
        self._revealed = False

    def watch(self, call):
        """`call` wrapped so the director hears each line and each wait."""
        return _Watched(call, self)

    def _said(self, text: str) -> None:
        """The host has just finished saying `text`."""
        game = self._game
        if game.phase is Phase.DISCUSSION:
            seconds = game.format.discussion_seconds
            if text == script.discussion_start(seconds):
                self._timer = (self._clock(), float(seconds))
        result = game.result
        if game.phase is Phase.REVEAL and result is not None \
                and text == script.reveal_facts(result):
            self._revealed = True

    def scene(self) -> Scene:
        game = self._game
        phase = game.phase
        if phase is not Phase.DISCUSSION:
            self._timer = None
        if phase is not Phase.REVEAL:
            self._revealed = False
        player, kind, source = self._waiting or (None, "", "")
        if player and player not in game.players:
            player = None

        if phase is Phase.LOBBY:
            if self._expected and len(game.players) < self._expected:
                return Scene(icon="phone", dots=(len(game.players), self._expected))
            return Scene(face="listening") if self._waiting else Scene()
        if phase is Phase.WORDS:
            return Scene(icon="envelope", dots=(len(game.confirmed), len(game.players)))
        if phase is Phase.CLUES:
            if player and kind == "clue":
                label = "Text your clue" if source == "text" else LABELS["clue"]
                return Scene(name=player, label=label, face="listening")
            return Scene()
        if phase is Phase.INTERROGATION:
            if player:
                return Scene(name=player, label=LABELS["explanation"], face="listening")
            return Scene(face="suspicious")
        if phase is Phase.DECISION:
            if player:
                return Scene(name=player, label=LABELS["decision"], face="listening")
            return Scene(icon="two ways")
        if phase is Phase.DISCUSSION:
            if self._timer is None:
                return Scene()
            started, seconds = self._timer
            left = max(0.0, seconds - (self._clock() - started))
            return Scene(icon="ring", left=left / seconds, seconds=int(left + 0.999),
                         shake=left <= 5)
        if phase is Phase.VOTING:
            if player:
                label = "Text your vote" if source == "text" else LABELS["vote"]
                return Scene(icon="question", name=player, label=label)
            return Scene(icon="question")
        if phase is Phase.REVEAL:
            result = game.result
            if result is None or not result.clues:  # a deal that never started
                return Scene()
            if self._saying == script.votes_in():
                return Scene(icon="tick")
            if self._waiting and kind == "again":
                return Scene(icon="again")
            if self._revealed:
                return Scene(face="happy", hop=True)
            if self._saying == script.reveal_facts(result):
                return Scene(icon="exclamation")
            if self._saying is not None:  # the story: suspense
                return Scene(face="suspicious", shake=True)
            return Scene()
        if phase is Phase.ENDED:
            return Scene(face="happy") if game.result is not None else Scene(face="sad")
        return Scene()


class _Watched:
    """A Call that tells the director what the host is saying and waiting for."""

    def __init__(self, call, director: Director):
        self._call = call
        self._director = director

    async def say(self, text: str) -> None:
        self._director._saying = text
        try:
            await self._call.say(text)
        finally:
            self._director._saying = None
        self._director._said(text)

    async def receive(self, player, kind, source):
        self._director._waiting = (player, kind, source)
        try:
            return await self._call.receive(player, kind, source)
        finally:
            self._director._waiting = None

    def __getattr__(self, name):
        return getattr(self._call, name)
