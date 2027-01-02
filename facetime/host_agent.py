"""FaceTime game host worker (CHE-20).

Same call setup as facetime/agent.py (CHE-7): bind to the Chert bridge, start
the voice session before readiness, speak first on bridge_ready. Then
`facetime.host.host_session` runs the game. The voice session has no LLM, so
the host never improvises: its lines come from `game.script`.

Run (terminal 1):  python -m facetime.host_agent dev
Then (terminal 2): chert dev --agent <AGENT_NAME>

Two modes:
- **With texts** when PLAYERS_FILE points at players.json ({"Ana": "+1555..."}).
  Every phone must have texted `join <code>` to the line. At the start of the
  call, saved players text anything to join under their name in the file. New
  players text their name and number, and are added to the file, which may
  start out missing. Words are texted
  (`deal_words`), texted clues and votes are read (`poll_forever`), and the recap goes
  to each player (`send_recap`). GAME_STORE (optional) saves the game after
  every change so a restarted host resumes it.
- **Rehearsal** otherwise: names are collected by voice, nothing is texted, and
  the host says so out loud.

GAME_FORMAT picks how long a game runs: `full` (default: up to 3 rounds) or
`quick` (one clue round). CALL_LIMIT (default 900) is how many seconds Chert
lets a call last: the host offers another game only if it still fits (CHE-32).
See docs/RULES.md.

Players pick the game on the call, from a menu (docs/MENU.md). GAME goes straight to one
game instead, and ends the call after it: `impostor`, `kmk` for Kiss, Marry, Kill
(docs/KISS_MARRY_KILL.md) or `wyr` for Would You Rather (docs/WOULD_YOU_RATHER.md). KMK_FIELD keeps Kiss, Marry, Kill to one
kind of celebrity ("athletes"),
and KMK_HISTORY (default played_celebs.json) remembers who was up on earlier calls.
WYR_PACK plays one pack of dilemmas ("chaotic") without asking which. Nobody signs up for that
game, so with it PLAYERS_FILE only turns on commands by text.

PAIR_HISTORY (default played_pairs.json) remembers the word pairs already
played, so the next call gets a fresh one (CHE-31).

Keep players.json and the game store out of git: they hold phone numbers.
"""
import asyncio
import logging
import os
import random
from functools import partial
from pathlib import Path

import anthropic
from dotenv import load_dotenv
from livekit.agents import (Agent, AgentServer, AgentSession, AutoSubscribe, JobContext, cli,
                            inference, room_io)

from app.session import GAMES
from facetime import mascots, sounds, visualizer
from facetime.bridge import RoomClosed, wait_for_bridge
from facetime.delivery import direct, takes_directions
from facetime.diagnostics import observe
from facetime.greet import greet_on_bridge_ready
from facetime.host import WORD_PAUSE, effect, host_session, texted
from facetime.voice import VoiceCall
from game.kmk import KIND as KISS_MARRY_KILL
from game.menu import KIND as MENU
from game.would_you_rather import KIND as WOULD_YOU_RATHER

load_dotenv()

log = logging.getLogger("facetime.host_agent")

AGENT_NAME = os.environ.get("AGENT_NAME") or "chert-imposter-host"
# What the host hears with. Default: ElevenLabs' live model, on the same key as the
# voice. STT_MODEL=deepgram/nova-3 switches back to LiveKit's gateway, whose free
# credits ran out on Dec 27 (every call then failed before the first line).
STT_MODEL = os.environ.get("STT_MODEL") or "scribe_v2_realtime"
TTS_MODEL = "cartesia/sonic-3"
# The host's voice. Default: ElevenLabs v4 Turbo, the expressive model made for
# live calls, which follows the directions in `facetime.delivery`, in the
# voice of the mascot on the tile (`voice=` in facetime/mascots). ELEVEN_VOICE_ID gives
# every mascot one voice instead (xctasy8XvGp2cVO9HL9k is Allison, the host until Jan 1),
# and ELEVEN_MODEL changes the model (eleven_flash_v2_5 is flatter but about 20% shorter). HOST_VOICE=cartesia
# switches to sonic-3. ELEVEN_API_KEY must be in .env for the default.
ELEVEN_MODEL = os.environ.get("ELEVEN_MODEL") or "eleven_v4_turbo"
ELEVEN_VOICE_ID = os.environ.get("ELEVEN_VOICE_ID")
# 0.5: as lively as 0.0 in tests, with less room for an odd reading of a line (CHE-44).
STABILITY, SIMILARITY = 0.5, 0.75
# "full" is up to 3 rounds; "quick" is one (docs/RULES.md). Calls last up to 15
# minutes since Dec 27, so the full game fits (CHE-32).
GAME_FORMAT = os.environ.get("GAME_FORMAT") or "full"
CALL_LIMIT = float(os.environ.get("CALL_LIMIT") or 900)
# Which game this host runs: see `chosen_game`.
GAME = os.environ.get("GAME") or MENU
# Who is on the tile, and whose voice it is: a game ("trivia") or a file in facetime/mascots
# ("egg"). By default, the mascot of the game being played.
MASCOT = os.environ.get("MASCOT")
PLAIN = "impostor"  # whose voice and background the menu borrows: Mellow's, without the mascot
QUICKEST_GAME = 90.0  # a game without a fixed length is offered if this many seconds are left
CLOSE_ROOM_SECONDS = 5.0  # LiveKit kills a job whose shutdown takes 10 s

server = AgentServer()


# Players wait in silence during a Claude call, so fail fast: the script's
# helpers catch the timeout and use their plain-code fallback.
CLAUDE_TIMEOUT = 8.0
CLAUDE_RETRIES = 1
STORY_TIMEOUT = 12.0  # written while players vote, so it can take longer (CHE-41)


def claude() -> anthropic.Anthropic | None:
    """The script's Claude helpers fall back to plain code without a client."""
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    return anthropic.Anthropic(timeout=CLAUDE_TIMEOUT, max_retries=CLAUDE_RETRIES)


def game_format(name: str | None = None):
    """The Format named by GAME_FORMAT. An unknown name falls back to full."""
    from game import FORMATS, FULL

    name = (name or GAME_FORMAT).strip().lower()
    if name not in FORMATS:
        log.warning("unknown GAME_FORMAT %r; using full", name)
    return FORMATS.get(name, FULL)


GAME_NAMES = {MENU: MENU, "impostor": "impostor", "kmk": KISS_MARRY_KILL, "kissmarrykill": KISS_MARRY_KILL,
              "wyr": WOULD_YOU_RATHER, "wouldyourather": WOULD_YOU_RATHER}


def chosen_game(name: str | None = None) -> str:
    """The game named by GAME, as saves and mascots know it, or the menu. An unknown name
    is Impostor."""
    wanted = "".join(c for c in (name or GAME).casefold() if c.isalnum())
    if wanted not in GAME_NAMES:
        log.warning("unknown GAME %r; playing Impostor", name or GAME)
    return GAME_NAMES.get(wanted, "impostor")


def open_session(store: Path | None, format=None, kind: str = "impostor"):
    """The saved game, or a new one. A game whose call already ended is not
    resumed: the next call starts fresh (a crash mid-game still resumes, in
    its saved format). So does a saved game of another `kind` than this host
    runs. New Impostor games use `format` (default: GAME_FORMAT)."""
    from app.session import GAMES, GameSession
    from game import Game, Phase

    def fresh():
        game = Game(format=format or game_format()) if kind == "impostor" else GAMES[kind]()
        return GameSession(game, store=store)

    if store is None or not store.exists():
        return fresh()
    session = GameSession.load(store)
    if session.game.phase == Phase.ENDED:
        return fresh()
    if not isinstance(session.game, GAMES[kind]):
        log.warning("the saved game is another game; starting a new one")
        return fresh()
    return session


def played_pairs():
    """The word pairs played on earlier calls (PAIR_HISTORY)."""
    from game.words import PlayedPairs

    return PlayedPairs(Path(os.environ.get("PAIR_HISTORY") or "played_pairs.json"))


def claude_helpers(client, rng, played=None):
    """Word pairs, questions and the reveal story. The game.* helpers make
    blocking Claude calls, so they run in a thread. `played` (a
    `game.words.PlayedPairs`) is kept across calls; without it, only this call's
    pairs are avoided."""
    from game import Game, script, words

    played = played if played is not None else words.PlayedPairs()
    # Players wait in silence for questions and the story: no retry, so the
    # worst case is one timeout, then the plain-code line. pick_pair runs
    # before anyone is waiting on a turn, so it keeps the retry.
    live = client.with_options(max_retries=0) if client is not None else None
    unhurried = (client.with_options(max_retries=0, timeout=STORY_TIMEOUT)
                 if client is not None else None)

    async def pick_pair():
        pair = await asyncio.to_thread(
            words.choose_pair, rng, client,
            used=list(played.pairs), avoid_categories=played.recent_categories())
        played.add(pair)
        return pair

    async def questions(game):
        snapshot = Game.from_dict(game.to_dict())  # the texts may change the live game
        return await asyncio.to_thread(script.interrogation_questions, snapshot, live)

    async def story(result):
        return await asyncio.to_thread(script.reveal_story, result, unhurried)

    return pick_pair, questions, story


def kiss_marry_kill(session, messenger, rng):
    """What `facetime.kmk.host_session` needs: who is up, and the cards by text."""
    from game.kmk.celebs import Deck, find_field
    from imessage import kmk

    wanted = os.environ.get("KMK_FIELD")
    field = find_field(wanted)
    if wanted and field is None:
        log.warning("unknown KMK_FIELD %r; using everyone", wanted)
    deck = Deck(rng, Path(os.environ.get("KMK_HISTORY") or "played_celebs.json"), field)

    async def options():
        await kmk.send_options(session, messenger)

    async def recap():
        log.info("recap sent: %s", await kmk.send_recap(session, messenger))

    texting = messenger is not None
    return {"deal": deck.deal, "options": options if texting else None,
            "recap": recap if texting else None, "by_text": texting}


def dilemmas(rng) -> dict:
    """What `facetime.would_you_rather.host_session` needs: the cards, and the pack if it's set."""
    from game.would_you_rather.packs import deal, find_pack

    wanted = os.environ.get("WYR_PACK")
    pack = find_pack(wanted)
    if wanted and pack is None:
        log.warning("unknown WYR_PACK %r; asking which", wanted)
    return {"deal": partial(deal, rng=rng), "pack": pack}


async def rehearsal_words(game, call, act):
    from game import Phase

    await call.say("This is a rehearsal, so no secret words are texted. "
                   "Give any clue you like.")
    await act(lambda g: g.close_confirmations() if g.phase == Phase.WORDS else None)


def texted_words(session, messenger, pause=WORD_PAUSE, sleep=asyncio.sleep):
    """Text each word, give players a moment to read it, then start the clues.

    Nobody has to reply (CHE-29). A player who can't be texted sits this game
    out, and the host says so. If that ends the game (they were the Impostor, or
    too few are left), return at once: `host_session` sees the phase and deals
    again.
    """
    from game import Phase, script
    from imessage.play import deal_words_or_remove

    async def deliver(game, call, act):
        sitting_out = await deal_words_or_remove(session, messenger)
        if sitting_out:
            log.warning("could not text a word to %d player(s)", len(sitting_out))
            await call.say(script.sat_out(sitting_out))
        if game.phase == Phase.REVEAL:
            return
        await effect(call, "words_out")
        await call.say(script.words_sent())
        await sleep(pause)
        await act(lambda g: g.close_confirmations() if g.phase == Phase.WORDS else None)
    return deliver


def host_stt():
    """Speech-to-text for the call (see STT_MODEL)."""
    if not STT_MODEL.startswith("scribe"):
        return inference.STT.from_model_string(STT_MODEL)
    from livekit.plugins import elevenlabs

    # A piece of speech is final after 0.4 s of silence, and a one-word clue counts.
    return elevenlabs.STT(model=STT_MODEL, language_code="en", server_vad={
        "vad_silence_threshold_secs": 0.4,
        "min_silence_duration_ms": 100, "min_speech_duration_ms": 100})


def hint_names(stt, game, act):
    """Wrap `act` so speech-to-text is told the players' names.

    Whenever the roster changes (names said by voice, players.json, a player
    sitting out), the names go to it as keyterms, so "Max" is less often
    heard as "Matt". Recognition only: votes still go through `roster_name`, so
    the matching rules in docs/RULES.md are unchanged. A failed update is
    logged and the game goes on.
    """
    sent: list[str] = []

    def update() -> None:
        names = list(game.players)
        if not names or names == sent:
            return
        try:
            if STT_MODEL.startswith("scribe"):  # reconnects, so only when the names change
                stt.update_options(keyterms=[n[:20] for n in names[:50]])
            else:
                stt.update_options(extra={"keyterm": names})
        except Exception:
            log.warning("could not give the player names to speech-to-text", exc_info=True)
            return
        sent[:] = names
        log.info("speech-to-text has %d player names as keyterms", len(names))

    async def hinted(fn):
        try:
            return await act(fn)
        finally:
            update()

    update()  # a players.json roster is known before the first action
    return hinted


async def until_closed(voice_session, work, room=None):
    """Run the game until it ends or the call does.

    When the caller hangs up, LiveKit closes the voice session but leaves the
    job running, so the host would carry on and fail on its next line. Stop it
    instead. Returns `work`'s result, or None if the call ended first.

    When Chert ends the call, our room connection can drop before the caller's
    disconnect reaches the voice session (Dec 18 call at the 5-minute cap).
    LiveKit then shuts the job down and waits up to 15 s for the entrypoint
    before cancelling it. So the room's "disconnected" event stops the host too.
    """
    task = asyncio.ensure_future(work)

    def ended(*_args) -> None:
        if not task.done():
            log.info("call ended mid-game; stopping the host")
            task.cancel()

    watched = [(voice_session, "close")]
    if room is not None:
        watched.append((room, "disconnected"))
    for emitter, event in watched:
        emitter.on(event, ended)
    if room is not None and not room.isconnected():
        ended()  # dropped before we started watching
    try:
        return await task
    except asyncio.CancelledError:
        if asyncio.current_task().cancelling():
            raise  # we were cancelled ourselves (job shutdown): pass it on
        return None
    finally:
        for emitter, event in watched:
            emitter.off(event, ended)


async def close_room(ctx) -> None:
    """Delete the call's room, so Chert's side leaves the FaceTime call too (CHE-34).

    Shutting the job down only takes the host out of the room. Chert's bridge
    stays in it, and the line stays on the call with nobody behind it. LiveKit
    runs this last, after the host has finished speaking. A room that is
    already gone (the caller hung up) is fine.
    """
    log.info("closing the room so the host leaves the call")
    try:
        await asyncio.wait_for(ctx.delete_room(), CLOSE_ROOM_SECONDS)
    except Exception:
        log.warning("could not close the room; the host may still be on the call", exc_info=True)


def host_tts(who=mascots.MELLOW):
    """Text-to-speech in `who`'s voice: ElevenLabs by default, Cartesia with HOST_VOICE=cartesia."""
    if os.environ.get("HOST_VOICE", "elevenlabs").lower() == "cartesia":
        return TTS_MODEL
    from livekit.plugins import elevenlabs

    # Text normalization on, so scores and round numbers are read as words.
    options = {}
    if takes_directions(ELEVEN_MODEL):
        options["voice_settings"] = elevenlabs.VoiceSettings(stability=STABILITY,
                                                             similarity_boost=SIMILARITY)
    return elevenlabs.TTS(voice_id=ELEVEN_VOICE_ID or who.voice, model=ELEVEN_MODEL,
                          apply_text_normalization="on", **options)


def host_volume(who) -> float:
    """The decibels to add to the voice `host_tts` gives `who`."""
    cartesia = os.environ.get("HOST_VOICE", "elevenlabs").lower() == "cartesia"
    return 0.0 if cartesia or ELEVEN_VOICE_ID else who.volume


class Host(Agent):
    """The scripted host. Its voice, but not its sound effects, is made `volume` decibels louder."""

    def __init__(self, volume: float = 0.0):
        super().__init__(instructions="Scripted game host. Never reply on your own.")
        self.volume = volume  # changes with the voice: see `change_voice`

    async def tts_node(self, text, model_settings):
        async for frame in Agent.default.tts_node(self, text, model_settings):
            yield sounds.louder(frame, self.volume)


def line_direction():
    """What `VoiceCall` does to a line before it is spoken: None unless the voice acts."""
    cartesia = os.environ.get("HOST_VOICE", "elevenlabs").lower() == "cartesia"
    return direct if not cartesia and takes_directions(ELEVEN_MODEL) else None


def impostor(session, messenger, call, **options):
    """The Impostor host for this call, with its Claude helpers and texts."""
    pick_pair, questions, story = claude_helpers(claude(), random.Random(), played_pairs())
    recap = ballot = None
    if messenger:
        from imessage.play import send_ballots, send_recap

        async def recap():
            log.info("recap sent: %s", await send_recap(session, messenger))

        async def ballot():
            await send_ballots(session, messenger)

    return host_session(
        session.game, call, pick_pair=pick_pair,
        deliver_words=texted_words(session, messenger) if messenger else rehearsal_words,
        questions=questions, story=story, recap=recap, ballot=ballot,
        text_votes=messenger is not None, **options)


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: JobContext) -> None:
    try:
        await run_call(ctx)
    except RoomClosed:
        log.info("waiting room closed before a caller joined")


async def run_call(ctx: JobContext) -> None:
    await ctx.connect(auto_subscribe=AutoSubscribe.AUDIO_ONLY)
    clock, kind = asyncio.get_running_loop().time, chosen_game()
    stt, who, speaker = host_stt(), on_tile(kind), speaking(kind)
    voice_session = AgentSession(stt=stt, tts=host_tts(speaker))  # no LLM: scripted host
    ctx.add_shutdown_callback(observe(ctx.room, voice_session))

    caller = await wait_for_bridge(ctx.room)
    answered = clock()
    host = Host(host_volume(speaker))
    await voice_session.start(
        agent=host,
        room=ctx.room,
        # Player privacy: upload no call audio, transcript, traces or logs to
        # LiveKit Cloud (the SDK default uploads all four).
        record=False,
        room_options=room_io.RoomOptions(
            participant_identity=caller.identity,
            video_input=False,
            text_input=False,
            close_on_disconnect=True,
            delete_room_on_close=False,
        ),
    )

    async def leave_call() -> None:
        await close_room(ctx)

    # Only now that a caller is here: a waiting room is Chert's to recycle. Runs
    # however the job ends, so a crashed game doesn't leave the line on the call.
    ctx.add_shutdown_callback(leave_call)

    ready = asyncio.Event()
    stop_waiting = greet_on_bridge_ready(ctx.room, ready.set)

    # The host's FaceTime tile: a mascot that floats and talks with its voice, or a page of
    # text. Decoration only, so a failure is logged inside `visualizer.start` and the call goes on.
    stage = await visualizer.start(ctx.room, voice_session, who, mood=opening(kind))
    if stage is not None:
        ctx.add_shutdown_callback(stage.aclose)

    store = os.environ.get("GAME_STORE")
    roster_file = os.environ.get("PLAYERS_FILE")
    messenger = poller = roster = None
    if roster_file:
        from app.config import Settings
        from imessage.client import ChertMessenger
        from imessage.play import load_roster, poll_current

        messenger = ChertMessenger.from_settings(Settings.from_env())
        # Nobody is joined up front: the host can't see who is on the call, so
        # each player texts in at the start (`host.check_in`).
        roster = load_roster(Path(roster_file))

    table = Table(ctx.room, voice_session, host, stt, stage, messenger, roster,
                  Path(roster_file) if roster_file else None, Path(store) if store else None,
                  left=lambda: CALL_LIMIT - (clock() - answered), who=who,
                  speaker=speaker)
    if kind == MENU:
        table.open_menu()
    else:
        table.sit(kind, open_session(table.store, kind=kind))
    if messenger:
        poller = asyncio.create_task(poll_current(table.texts, messenger))

    async def on_shutdown() -> None:
        stop_waiting()
        if poller:
            poller.cancel()
        # Everyone left or the call dropped: end the session (docs/EDGE_CASES.md).
        await table.session.run(lambda g: g.end_session())
        if messenger:
            await messenger.aclose()

    ctx.add_shutdown_callback(on_shutdown)
    await ready.wait()  # the host's first line is the greeting, inside Chert's 10 s
    if kind != WOULD_YOU_RATHER and sounds.missing():
        log.warning("no sound effect files for: %s", ", ".join(sounds.missing()))

    playing = table.evening() if kind == MENU else table.play()
    result = await until_closed(voice_session, playing, room=ctx.room)
    log.info("session over: %s", getattr(result, "outcome", "played") if result else "no game")
    ctx.shutdown(reason="game over")


def on_tile(kind: str):
    """Whose mascot and background a game has. The menu has only the background."""
    return mascots.pick(MASCOT or (PLAIN if kind == MENU else kind))


def speaking(kind: str):
    """Whose voice it has. The games with no mascot on screen share the menu's (Diego, Jan 1)."""
    return mascots.pick(MASCOT or (PLAIN if kind in (MENU, WOULD_YOU_RATHER) else kind))


def opening(kind: str):
    """What the tile shows from the first frame, or None for the mascot."""
    if kind == MENU:
        from facetime import menu
        from game.menu import Menu

        return lambda: menu.screen(Menu())
    if kind == WOULD_YOU_RATHER:
        from facetime import would_you_rather

        return lambda: would_you_rather.OPENING
    return None


class Table:
    """Who is being played with, and what: one call, which can go from game to game (CHE-77).

    `sit` takes a game, `play` plays it, and `evening` does that again and again from the
    menu. Everything that belongs to one game is set up in `play`: the mascot, her voice and
    background, how texts are read, and what the tile follows. `left()`: seconds until Chert
    ends the call.
    """

    def __init__(self, room, voice_session, host, stt, stage, messenger, roster, roster_file,
                 store, left, who=None, speaker=None):
        self.room, self.voice_session, self.host, self.stt = room, voice_session, host, stt
        self.stage, self.messenger, self.store, self.left = stage, messenger, store, left
        self.roster, self.roster_file = roster, roster_file
        # A copy: check-in adds this call's new players to `roster`.
        self.veterans = tuple(roster or ())
        self.taught: dict[str, set[str]] = {}  # game -> who has played it on this call
        self.signed_up: dict[str, str] = {}  # name -> phone, kept from game to game
        self.back = asyncio.Event()  # someone asked for the menu
        self.from_menu = False
        self.kind = self.session = None
        self.who, self.speaker = who, speaker  # whose background and voice are on now

    # ---- what is on the table -----------------------------------------------------

    def sit(self, kind: str, session) -> None:
        """From now on texts are for this game."""
        self.kind, self.session = kind, session
        session.mascot = MASCOT  # the cards by text have whoever is on the tile
        self.back = asyncio.Event()

    def open_menu(self, offered=None) -> None:
        from app.session import GameSession
        from game.menu import GAMES as EVERY_GAME, Menu

        self.from_menu = True
        self.sit(MENU, GameSession(Menu(EVERY_GAME if offered is None else offered)))
        self.session.phones = dict(self.signed_up)  # so LEAVE GAME still works

    def deal_in(self, kind: str) -> None:
        """A new game, with everyone who already signed up on this call."""
        session = open_session(None, kind=kind)
        session.store_in(self.store)
        if kind in SIGN_UP:
            for name, phone in self.signed_up.items():
                session.game.add_player(name)
                session.phones[name] = phone
        self.sit(kind, session)

    def texts(self) -> dict:
        """What `imessage.play.poll_once` needs, for what is on the table now."""
        from imessage import kmk, menu, play, would_you_rather

        handle = {MENU: menu.handle_text, KISS_MARRY_KILL: kmk.handle_text,
                  WOULD_YOU_RATHER: would_you_rather.handle_text}.get(self.kind, play.handle_text)
        return {"session": self.session, "handle": handle, "first": self.heads_back,
                # Only these games have a sign-up: nobody joins the others at all.
                "roster": self.roster if self.kind in SIGN_UP else None,
                "roster_file": self.roster_file}

    def may_go_back(self) -> bool:
        """Whether "go back" means the menu: until the sign-up is over. In Would You Rather,
        while the packs are up: from a card it leads to them."""
        if not self.from_menu or self.kind == MENU:
            return False
        if self.kind in SIGN_UP:
            return self.session.game.phase == "lobby"
        return self.session.game.phase == "pack" or bool(os.environ.get("WYR_PACK"))

    def heads_back(self, text: str) -> bool:
        """Takes a text that asks for the menu."""
        from game.menu.choices import wants_menu

        if not self.may_go_back() or not wants_menu(text):
            return False
        self.back.set()
        return True

    def look(self, mood) -> None:
        """The background, mascot and voice of what is on the table now."""
        who, speaker = on_tile(self.kind), speaking(self.kind)
        changed, self.who = who is not self.who, who
        if speaker is not self.speaker:
            self.speaker = speaker
            change_voice(self.voice_session, self.host, speaker)
        if self.stage is not None and changed:
            self.stage.become(who, mood)
        elif self.stage is not None:
            self.stage.follow(mood)

    # ---- playing it -----------------------------------------------------------------

    async def play(self):
        """Play the game on the table, until they stop or ask for the menu."""
        from facetime.menu import WayBack, until

        kind, session, game = self.kind, self.session, self.session.game
        by_text = self.messenger is not None
        wyr = None
        if kind == WOULD_YOU_RATHER:
            from facetime import would_you_rather as wyr  # a page of text, no mascot
        voice = VoiceCall(self.voice_session,
                          text=texted(game) if by_text and kind == "impostor" else None,
                          direct=wyr.read_out if wyr and line_direction() else line_direction())
        call = way_back = WayBack(voice.call, self.may_go_back, self.back)
        if wyr:
            mood = lambda: wyr.screen(game, by_text, self.from_menu)  # noqa: E731
        else:  # the tile follows the game: names, icons, the countdown
            from facetime.kmk import KissMarryKillDirector
            from facetime.scenes import Director

            director = (Director if kind == "impostor" else KissMarryKillDirector)(game)
            mood = director.scene
            call = director.watch(call)
        self.look(mood)
        act = session.run if wyr else hint_names(self.stt, game, session.run)
        options = {"act": act, "menu": self.from_menu,
                   "call_limit": self.left() if self.from_menu else CALL_LIMIT,
                   "checkin": self.roster is not None, "room": self.room,
                   "veterans": self.veterans + tuple(self.taught.get(kind, ()))}
        if by_text and self.may_go_back() and kind in SIGN_UP:
            way_back.listen()
        try:
            result = await until(self.back, STARTS[kind](session, self.messenger, call, **options))
        finally:
            await way_back.close()
            voice.close()
        if result is not None and kind in SIGN_UP:
            self.taught.setdefault(kind, set()).update(game.players)
        return result

    async def evening(self):
        """The menu, a game, the menu again, until they're done or the call is. Returns the
        last game's result."""
        from facetime import menu
        from game.menu import GAMES as EVERY_GAME, script

        line, result = script.WELCOME, None
        saved = saved_game(self.store)
        if saved is not None:
            self.signed_up = dict(saved.phones)
            if saved.game.phase != "lobby":  # the host restarted in the middle of a game
                self.sit(next(k for k, game in GAMES.items() if type(saved.game) is game), saved)
                result = await self._one_game()
                line = script.ANOTHER if self.back.is_set() else script.NEXT
        while True:
            offered = [game for game in EVERY_GAME if self.fits(game.kind)]
            self.open_menu(offered)
            voice = VoiceCall(self.voice_session, direct=line_direction())
            game, by_text = self.session.game, self.messenger is not None
            self.look(lambda game=game: menu.screen(game, by_text))
            try:
                if not offered:
                    await voice.call.say(script.NO_TIME)
                    await effect(voice.call, "bye")
                    return result
                picked = await menu.choose(game, voice.call, line, act=self.session.run)
                self.signed_up = dict(self.session.phones)
                if picked is None:
                    await voice.call.say(script.GOODBYE)
                    await effect(voice.call, "bye")
                    return result
                players = len(self.signed_up)
                if picked.kind in SIGN_UP and picked.high and players > picked.high:
                    line = script.too_many(picked, players)
                    continue
                if not self.fits(picked.kind):  # they took their time
                    line = script.too_late(picked)
                    continue
                self.deal_in(picked.kind)  # before the line: someone may already be texting
                await voice.call.say(script.starting(picked))
            finally:
                voice.close()
            result = await self._one_game() or result
            line = script.ANOTHER if self.back.is_set() else script.NEXT

    async def _one_game(self):
        self.from_menu = True
        kind, session = self.kind, self.session
        result = await self.play()
        await session.run(lambda g: g.end_session())
        if kind in SIGN_UP:  # those who left are gone, those who joined stay
            self.signed_up = dict(session.phones)
        return result

    def fits(self, kind: str) -> bool:
        """There is time left on the call for this game, sign-up and all."""
        from facetime import kmk
        from facetime.host import CALL_MARGIN, CHECKIN_MIN
        from game import MIN_PLAYERS

        left = self.left()
        if kind == "impostor":
            players = max(MIN_PLAYERS, len(self.signed_up))
            return left >= game_format().worst_case_seconds(players) + CHECKIN_MIN + CALL_MARGIN
        if kind == KISS_MARRY_KILL:
            return kmk.rounds_that_fit(left - CHECKIN_MIN) >= 2
        return left >= QUICKEST_GAME


def saved_game(store: Path | None):
    """The game a host that restarted was in the middle of, if any."""
    from app.session import GameSession

    if store is None or not store.exists():
        return None
    session = GameSession.load(store)
    return None if session.game.phase == "ended" else session


def change_voice(voice_session, host, who) -> None:
    """The next line is in `who`'s voice. With one voice for everyone there is no change."""
    if os.environ.get("HOST_VOICE", "elevenlabs").lower() == "cartesia" or ELEVEN_VOICE_ID:
        return
    try:
        voice_session.tts.update_options(voice_id=who.voice)
        host.volume = host_volume(who)
    except Exception:  # the wrong voice beats no game
        log.warning("could not change the host's voice", exc_info=True)


# ---- how each game starts ---------------------------------------------------------


def start_impostor(session, messenger, call, **options):
    return impostor(session, messenger, call, **options)


def start_kiss_marry_kill(session, messenger, call, **options):
    from facetime import kmk

    return kmk.host_session(session.game, call, **options,
                            **kiss_marry_kill(session, messenger, random.Random()))


def start_would_you_rather(session, messenger, call, *, act, **_options):
    from facetime import would_you_rather

    return would_you_rather.host_session(session.game, call, act=act, **dilemmas(random.Random()))


# A game on the menu (`game.menu.GAMES`) needs a line here, and one in SIGN_UP if players
# have to text in.
STARTS = {"impostor": start_impostor, KISS_MARRY_KILL: start_kiss_marry_kill,
          WOULD_YOU_RATHER: start_would_you_rather}
SIGN_UP = frozenset({"impostor", KISS_MARRY_KILL})


if __name__ == "__main__":
    cli.run_app(server)
