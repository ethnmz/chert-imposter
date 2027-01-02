"""What the host's video tile shows at each moment of the game.

`Director` watches the game and the host's own lines and answers one question,
many times a second: which `Scene` should the tile (`facetime.visualizer`) show
now? It only reads the game. It never changes it, and never holds the host up.

    moment                              the tile shows
    ----------------------------------  -------------------------------------
    waiting for texts to join           a phone; a dot per player joined
    words texted                        an envelope
    a player's clue                     their name on a card, mascot listening
    a clue is in, or was missed         a wink or a smile; an unimpressed look
    after the round's clues             everyone's clue on one card, for a moment
    a follow-up question                a smug look; their name on a card, mascot listening
    after the answers                   the mascot laughing
    "another round, or guess?"          two arrows; a dot per answer texted in
    the same, asked out loud            two arrows; then each name on a card
    the group talks it out              a ring, then the mascot wearing the countdown,
                                        nervous for the last seconds
    the vote, by text                   a question mark; a dot per vote in
    the vote, out loud                  a question mark; each voter's name on a card
    "all the votes are in"              a tick
    a tie, while the group agrees       the countdown again, the mascot suspicious
    the story, and who voted for whom   the mascot eyeing everyone in turn
    the drum roll                       a waiting dot with sparkles round it
    the reveal                          the dot becomes an exclamation mark; she celebrates
    "play again?"                       a circular arrow
    goodbye                             a happy face (sad if nobody played)

An icon is only a flourish: the mascot turns into it for a moment, then is itself
again, wearing the scene's face, for as long as the moment lasts.
"""
import math
import time
from dataclasses import replace

from facetime.visualizer import Scene
from game import MIN_PLAYERS, TIEBREAK_SECONDS, Phase, script

LABELS = {"clue": "Your clue", "explanation": "Question", "decision": "Round or guess?",
          "vote": "Your vote"}

BOARD_SECONDS = 5.0  # how long the round's clues are shown
BOARD_ROWS, PAGE_SECONDS = 4, 3.0  # with more players: that many at a time, this long each
REACTION_SECONDS = 1.6  # how long she reacts to a clue
# In turn, whoever is speaking and whatever they said, so a look never hints at anyone.
REACTIONS = ("wink", "happy", "thinking")


def _facts(result) -> tuple[str, ...]:
    """The lines that reveal the Impostor, as the host says them."""
    return script.reveal_parts(result) or (script.reveal_facts(result),)


def _last_fact(result) -> str:
    return _facts(result)[-1]


class Director:
    def __init__(self, game, clock=time.monotonic):
        self._game = game
        self._clock = clock
        self._waiting: tuple[str | None, str, str] | None = None  # (player, kind, source)
        self._saying: str | None = None
        self._effect: str | None = None  # the sound effect playing now
        self._timer: tuple[float, float] | None = None  # (started, seconds) of the discussion
        self._revealed = False
        self._checking_in = False  # players are joining by text
        self._voting_by_text = False
        self._deciding_by_text = False
        self._board: tuple[int, float] | None = None  # (round, since when) its clues are shown
        self._reaction: tuple[str, float] | None = None  # (face, until when)
        self._laughing = False

    def watch(self, call):
        """`call` wrapped so the director hears each line and each wait."""
        return _Watched(call, self)

    def _says(self, text: str) -> None:
        """The host has just started saying `text`."""
        game = self._game
        self._saying = text
        if game.phase is Phase.LOBBY:
            if text == script.text_your_name() or text.endswith(script.ANYONE_ELSE):
                self._checking_in = True
            elif text.startswith((script.checked_in(list(game.players)),
                                  script.too_few_joined(len(game.players), MIN_PLAYERS))):
                self._checking_in = False
        elif game.phase is Phase.VOTING and text == script.vote_by_text():
            self._voting_by_text = True
        elif game.phase is Phase.DECISION and text == script.decision_by_text():
            self._deciding_by_text = True
        elif game.phase is Phase.CLUES:
            # The next player is asked: she is all ears again.
            skipped = [script.clue_skipped(player) for player in game.players]
            self._reaction = (("unimpressed", self._clock() + REACTION_SECONDS)
                              if text in skipped else None)
        elif game.phase is Phase.INTERROGATION:
            start = script.variety(game.pair)
            if text == script.clues_heard(game.round, start):
                self._board = (game.round, self._clock())
            self._laughing = text == script.comeback(game.round, start)

    def _plays(self, name: str) -> None:
        """The host has just started the sound effect `name`."""
        self._effect = name
        game = self._game
        if name == "clue_in" and game.phase in (Phase.CLUES, Phase.INTERROGATION):
            face = REACTIONS[(len(game.clues) - 1) % len(REACTIONS)]
            self._reaction = (face, self._clock() + REACTION_SECONDS)

    def _clues(self) -> tuple[tuple[str, str], ...]:
        """This round's clues while they are up: they were all said or texted already."""
        if self._board is None:
            return ()
        number, since = self._board
        rows = tuple((clue["player"], script.quoted(clue["text"]) if clue["text"] else "no clue")
                     for clue in self._game.clues
                     if clue["round"] == number and clue["player"] in self._game.players)
        pages = max(1, math.ceil(len(rows) / BOARD_ROWS))
        page = int((self._clock() - since) / (BOARD_SECONDS if pages == 1 else PAGE_SECONDS))
        if number != self._game.round or page >= pages:
            self._board = None
            return ()
        size = math.ceil(len(rows) / pages)  # five players: three, then two
        return rows[page * size:(page + 1) * size]

    def _reacting(self) -> str | None:
        if self._reaction and self._clock() >= self._reaction[1]:
            self._reaction = None
        return self._reaction[0] if self._reaction else None

    def _said(self, text: str) -> None:
        """The host has just finished saying `text`."""
        game = self._game
        if game.phase is Phase.DISCUSSION:
            seconds = game.format.discussion_seconds
            if text == script.discussion_start(seconds):
                self._timer = (self._clock(), float(seconds))
        elif game.phase is Phase.TIEBREAK and text == script.tie_start(list(game.tied)):
            self._timer = (self._clock(), float(TIEBREAK_SECONDS))
        result = game.result
        if game.phase is Phase.REVEAL and result is not None \
                and text == _last_fact(result):
            self._revealed = True

    def scene(self) -> Scene:
        scene = self._now()
        return replace(scene, hush=True) if self._effect else scene

    def _now(self) -> Scene:
        game = self._game
        phase = game.phase
        if phase not in (Phase.DISCUSSION, Phase.TIEBREAK):
            self._timer = None
        if phase is not Phase.REVEAL:
            self._revealed = False
        if phase is not Phase.VOTING:
            self._voting_by_text = False
        if phase is not Phase.DECISION:
            self._deciding_by_text = False
        if phase is not Phase.INTERROGATION:
            self._laughing = False
        player, kind, source = self._waiting or (None, "", "")
        if player and player not in game.players:
            player = None

        if phase is Phase.LOBBY:
            if self._checking_in:  # nobody knows how many are coming: a dot for each
                joined = len(game.players)  # player a game needs, then one per extra
                return Scene(icon="phone", dots=(joined, max(MIN_PLAYERS, joined)))
            return Scene(face="listening") if self._waiting else Scene()
        if phase is Phase.WORDS:
            return Scene(icon="envelope")
        if phase is Phase.CLUES:
            if player and kind == "clue":
                label = "Say it or text it" if source == "text" else LABELS["clue"]
                return Scene(name=player, label=label, face="listening")
            return Scene(face=self._reacting() or "plain")
        if phase in (Phase.INTERROGATION, Phase.DECISION, Phase.DISCUSSION) and not player \
                and self._timer is None and (clues := self._clues()):
            return Scene(clues=clues)
        if phase is Phase.INTERROGATION:
            if player:
                return Scene(name=player, label=LABELS["explanation"], face="listening")
            if self._laughing:
                return Scene(face="laughing")
            if self._reacting():  # the round's last clue
                return Scene(face=self._reacting())
            return Scene(face="smug" if self._saying else "thinking")
        if phase is Phase.DECISION:
            if self._deciding_by_text:
                return Scene(icon="two ways", dots=(len(game.decisions), len(game.players)))
            if player:
                return Scene(name=player, label=LABELS["decision"], face="listening")
            return Scene(icon="two ways")
        if phase is Phase.TIEBREAK and (self._saying == script.votes_in()
                                        or self._effect == "votes_done"):
            return Scene(icon="tick", face="happy")
        if phase in (Phase.DISCUSSION, Phase.TIEBREAK):
            calm = "plain" if phase is Phase.DISCUSSION else "suspicious"
            if self._timer is None:
                return Scene(face=calm)
            started, seconds = self._timer
            left = max(0.0, seconds - (self._clock() - started))
            return Scene(icon="ring", left=left / seconds, seconds=int(left + 0.999),
                         shake=left <= 5, face="nervous" if left <= 5 else calm)
        if phase is Phase.VOTING:
            if self._voting_by_text:
                return Scene(icon="question", face="suspicious",
                             dots=(len(game.votes), len(game.players)))
            if player:
                label = "Text your vote" if source == "text" else LABELS["vote"]
                return Scene(icon="question", name=player, label=label, face="listening")
            return Scene(icon="question", face="suspicious")
        if phase is Phase.REVEAL:
            result = game.result
            if result is None or not result.clues:  # a deal that never started
                return Scene()
            if self._saying == script.votes_in() or self._effect == "votes_done":
                return Scene(icon="tick", face="happy")
            if self._waiting and kind == "again":
                return Scene(icon="again", face="happy")
            if self._revealed:
                return Scene(face="happy", hop=True)
            if self._effect == "drumroll":
                return Scene(icon="waiting", hold=True, face="suspicious", shake=True)
            if self._effect == "reveal" or self._saying in _facts(result)[-2:]:
                # The name, and everything after it: a gasp, then delight.
                told = self._saying == _facts(result)[-1]
                return Scene(icon="exclamation", face="happy" if told else "surprised")
            if self._saying is not None or self._effect is not None:  # the story: suspense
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
        self._director._says(text)
        try:
            await self._call.say(text)
        finally:
            self._director._saying = None
        self._director._said(text)

    async def effect(self, name: str) -> None:
        play = getattr(self._call, "effect", None)
        if play is None:
            return
        self._director._plays(name)
        try:
            await play(name)
        finally:
            self._director._effect = None

    async def receive(self, player, kind, source):
        self._director._waiting = (player, kind, source)
        try:
            return await self._call.receive(player, kind, source)
        finally:
            self._director._waiting = None

    def __getattr__(self, name):
        return getattr(self._call, name)
