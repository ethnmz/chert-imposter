"""The game's iMessage side (CHE-18): secret words, votes, text fallback, recap.

Plain code only. Wording lives in the `*_text` functions so it is easy to edit, and
the pictures are drawn by `imessage.cards` (CHE-76, docs/TEXTING.md).

    await deal_words_or_remove(session, messenger)   # game.phase is WORDS
    await send_ballots(session, messenger)      # game.phase is VOTING
    await poll_once(session, messenger)         # every few seconds during a game
    await send_recap(session, messenger)        # game.phase is REVEAL

Chert only shows the last four digits of whoever texts the line, and has no
list of joined phones. So a new player texts their name and full number once.
Both are saved in players.json (never committed), and from then on any text
from that phone joins them under the saved name (CHE-27).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from pathlib import Path

from app.session import GameSession, Messenger
from facetime.mascots import MELLOW, Character, pick
from game import Choice, Game, GameError, Outcome, Phase, Result, name_key
from imessage import cards
from imessage.client import ChertError, ChertMessenger, Inbound

logger = logging.getLogger(__name__)

POLL_SECONDS = 3.0

# A late "ok" must not be taken as a clue.
_ACKS = {"ok", "okay", "k", "kk", "got it", "gotit", "yes", "yep", "yup", "y", "ready", "done", "👍",
         "thanks", "thx", "ty"}
_CONTINUE = ("another", "again", "round", "continue", "more")
_VOTE = ("vote", "guess")
_VOTE_CALLS = {"vote", "vote now", "let's vote", "lets vote"}

LEFT_REPLY = "👋 You're out of the game.\nThanks for playing!"


# ---- wording -----------------------------------------------------------------
#
# Each card has a text that says the same, for a player whose picture can't be sent.

ACK = "👍"  # a tapback on the player's own text, not a new text (CHE-76)
LEAVE_HINT = "Have to go? Text LEAVE GAME"
VOTE_TITLE = "Who's the Impostor?"
VOTE_HINT = "Reply with a name or a number"
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def word_text(game_number: int, category: str, word: str) -> str:
    """Every player gets exactly this format, so the Impostor's text looks the same."""
    return (f"🤫 Game {game_number}: your secret word\n\n"
            f"👉 {word}\n\n"
            f"Category: {category}\n{LEAVE_HINT}")


def word_card(game_number: int, category: str, word: str, who: Character = MELLOW) -> bytes:
    return cards.prompt_card(f"Game {game_number}: your secret word", word,
                             chip=category, foot=LEAVE_HINT, who=who)


def vote_text(options: list[tuple[int, str]]) -> str:
    return "\n".join((f"🗳 {VOTE_TITLE}", "",
                      *(f"{number}. {name}" for number, name in options), "", VOTE_HINT))


def vote_card(options: list[tuple[int, str]], who: Character = MELLOW) -> bytes:
    return cards.choice_card(VOTE_TITLE, options, foot=VOTE_HINT, who=who)


def recap_text(result: Result) -> str:
    """Who won, the Impostor, both words and the scores. The call covers the rest."""
    title, subtitle = _headline(result)
    if any(result.scores.values()):
        scores = [f"{MEDALS.get(place, f'{place}.')} {name}  {points}"
                  for place, name, points in cards.ranked(result.scores)]
    else:
        scores = ["No points yet."]
    icon = "🎉" if _won(result) else "👋"
    return "\n".join((
        f"{icon} {title}", subtitle, "",
        f"Everyone: {result.common_word}", f"Impostor: {result.odd_word}", "",
        _scores_label(result), *scores))


def recap_card(result: Result, who: Character = MELLOW) -> bytes:
    title, subtitle = _headline(result)
    face = {Outcome.CREW_WINS: "laughing", Outcome.IMPOSTOR_WINS: "smug"}.get(result.outcome, "sad")
    return cards.result_card(
        title, subtitle, facts=[("Everyone", result.common_word), ("Impostor", result.odd_word)],
        scores=result.scores, scores_label=_scores_label(result), face=face, party=_won(result),
        who=who)


def _won(result: Result) -> bool:
    return result.outcome in (Outcome.CREW_WINS, Outcome.IMPOSTOR_WINS)


def _headline(result: Result) -> tuple[str, str]:
    if result.outcome is Outcome.CREW_WINS:
        return "The group wins!", f"{result.impostor} was the Impostor"
    if result.outcome is Outcome.IMPOSTOR_WINS:
        return "The Impostor wins!", f"It was {result.impostor}"
    if result.outcome is Outcome.IMPOSTOR_LEFT:
        return "Game over", f"{result.impostor} was the Impostor and left. No points."
    return "Not enough players", f"{result.impostor} was the Impostor. No points."


def _scores_label(result: Result) -> str:
    """Running totals for this call. Scores start again on the next call."""
    return f"Scores after {result.game_number} games" if result.game_number > 1 else "Scores"


def mascot(session: GameSession) -> Character:
    """Who is on the tile, and so on the cards."""
    return pick(session.mascot or getattr(session.game, "kind", None))


async def draw(make, *details) -> bytes | None:
    """A card, drawn off the call's own thread. None if it can't be: the text goes instead."""
    try:
        return await asyncio.to_thread(make, *details)
    except Exception as error:  # a picture is never worth breaking the game for
        # Only the kind of error: its message could hold a secret word.
        logger.warning("Could not draw a card, so it goes as text: %s", type(error).__name__)
        return None


# ---- roster ------------------------------------------------------------------


def load_roster(path: Path) -> dict[str, str]:
    """Read {"Ana": "+15551230001", ...}. Keep this file out of git.

    A file that doesn't exist yet is an empty roster: the first players to sign
    up by text create it.
    """
    if not path.exists():
        logger.warning("No saved players at %s yet: everyone signs up by text.", path)
        return {}
    roster = json.loads(path.read_text())
    if not isinstance(roster, dict) or not all(
        isinstance(name, str) and isinstance(phone, str) for name, phone in roster.items()
    ):
        raise ValueError(f"{path} must be a JSON object of player name to phone number.")
    return roster


def save_roster(path: Path, roster: dict[str, str]) -> None:
    """Swap in a complete new file, so a crash can't lose anyone. Owner-only access."""
    temp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as file:
        json.dump(roster, file, indent=2, ensure_ascii=False)
    os.replace(temp, path)


# ---- check-in by text ----------------------------------------------------------

NAME_HELP = ("👋 Who's this?\n\n"
             "Text me your first name and number together, like:\nAna 555 123 4567")
_NUMBER = re.compile(r"\+?\(?\d[\d\s().-]{7,}\d")
_NUMBER_LEAD = re.compile(
    r"[\s,;:-]*\b(?:and\s+)?(?:my\s+)?(?:phone\s+)?(?:number|cell|phone)(?:\s+is|'s)?[\s,;:-]*$"
    r"|\s+and\s*$", re.IGNORECASE)
_NAME_LEADS = ("my name is", "my name's", "this is", "it's", "its", "i am", "i'm", "im", "name")
MAX_NAME = 20


def texted_name(text: str) -> str | None:
    """The name in a check-in text: "Ana", "I'm Ana", "my name is ana.". None if unclear.

    `join <code>` is Chert's own opt-in text, never a name.
    """
    words = text.strip().strip(".!,:;\"' ").split()
    lowered = " ".join(words).lower()
    if lowered.startswith("join") or lowered in _ACKS or is_leave(text):
        return None
    for lead in _NAME_LEADS:
        if lowered.startswith(lead + " "):
            words = words[len(lead.split()):]
            break
    name = " ".join(words).strip(".!,:;\"' ")
    if not name or len(name) > MAX_NAME or len(words) > 3 or not any(c.isalpha() for c in name):
        return None
    return name.title() if name.islower() else name


def roster_phone(roster: dict[str, str], sender_last4: str) -> str | None:
    """The full number in players.json that ends with the sender's digits, if exactly one."""
    tail = "".join(ch for ch in sender_last4 if ch.isdigit())
    if len(tail) < 4:
        return None
    matches = {
        phone for phone in roster.values()
        if "".join(ch for ch in phone if ch.isdigit()).endswith(tail)
    }
    return matches.pop() if len(matches) == 1 else None


def full_number(text: str) -> str | None:
    """A phone number as Chert wants it (+15551234567). Ten digits means US or Canada."""
    digits = _digits(text)
    if text.strip().startswith("+"):
        return f"+{digits}" if 8 <= len(digits) <= 15 else None
    if len(digits) == 10:
        return f"+1{digits}"
    return f"+{digits}" if len(digits) == 11 and digits[0] == "1" else None


def _digits(text: str) -> str:
    return "".join(ch for ch in text if ch.isdigit())


def parse_signup(text: str) -> tuple[str | None, str | None]:
    """(name, phone) from "Ana 555 123 4567" or "I'm Ana, my number is ...". None if missing."""
    found = _NUMBER.search(text)
    phone = full_number(found.group()) if found else None
    if phone is None:
        return None, None
    before = _NUMBER_LEAD.sub("", text[:found.start()])
    return texted_name(before) or texted_name(text[found.end():]), phone


async def check_in(
    session: GameSession,
    roster: dict[str, str],
    sender_last4: str,
    text: str,
    path: Path | None = None,
) -> tuple[str | None, str | None]:
    """Join whoever texted before the first game. Returns (their phone, the reply).

    A saved phone joins under its saved name, whatever the text says. A new
    player texts their name and full number, which must end with the digits
    Chert shows for the sender. They are added to `roster`, and saved to `path`.
    Without a full number there is nobody to reply to, so both are None.
    """
    if is_leave(text):
        return None, None
    new_name, phone = parse_signup(text)
    if phone is None:
        phone = roster_phone(roster, sender_last4)
    elif not sender_last4 or not phone.endswith(sender_last4):
        logger.warning("A texted number does not match its sender. Ignored.")
        return None, None
    if phone is None:
        logger.info("A new phone texted without its full number, so it can't be answered.")
        return None, None

    # Clues and votes are matched by the last four digits, so two can't share them.
    if any(_digits(other)[-4:] == phone[-4:] for other in session.phones.values()):
        return phone, ("Sorry, you can't join this game.\n\nYour number ends in the same four "
                       "digits as another player's, so I can't tell your texts apart.")

    saved = next((n for n, p in roster.items() if _digits(p) == _digits(phone)), None)
    name = saved or new_name
    if name is None:
        return phone, NAME_HELP
    if saved is None and any(name_key(name) == name_key(other) for other in roster):
        return phone, f"I already know a {name}.\n\nText me a different name with your number."
    try:
        player = await session.join(name, phone)
    except GameError as error:
        return phone, str(error)
    if saved is None:
        roster[player] = phone
        if path is not None:
            try:
                save_roster(path, roster)
            except OSError as error:  # they can still play tonight
                logger.warning("Could not save a new player: %s", error)
    return phone, f"✅ You're in, {player}!\nHead back to the call."


# ---- secret words --------------------------------------------------------------


async def deal_words(session: GameSession, messenger: Messenger) -> list[str]:
    """Send each player their word, all at once. Returns the players who got nothing.

    One failed send does not stop the rest. The host decides what to do about
    the players returned here (for example, wait and call this again for them).
    """

    def collect(game: Game) -> tuple[int, str, dict[str, str]]:
        if game.pair is None:
            raise GameError("No game is running.")
        return (game.game_number, game.pair.category,
                {name: game.word_for(name) for name in game.players})

    number, category, words = await session.run(collect)
    pictures = {word: await draw(word_card, number, category, word, mascot(session))
                for word in sorted(set(words.values()))}
    if None in pictures.values():  # all alike: the odd one out would be a hint
        pictures = dict.fromkeys(pictures)

    async def deal(name: str, word: str) -> bool:
        phone = session.phone_of(name)
        try:
            if phone is None:
                raise LookupError("no phone number")
            await messenger.send_card(phone, pictures[word], word_text(number, category, word))
            return True
        except (ChertError, LookupError) as error:
            # Never log the text: it holds the secret word.
            logger.warning("Could not text %s their word: %s", name, error)
            return False

    sent = await asyncio.gather(*(deal(name, word) for name, word in words.items()))
    return [name for name, ok in zip(words, sent) if not ok]


async def deal_words_or_remove(session: GameSession, messenger: Messenger) -> list[str]:
    """Deal the words, and take anyone who could not be texted out of this game.

    Returns those players so the host can say so out loud. A word can't be read
    on the call instead, because everyone would hear it.

    They sit out this game only: they stay in the session with their phone
    number and score, and are dealt in at the next game, since a failed text
    may just be a brief Chert problem.

    Check `game.phase` afterwards. If the Impostor was the one taken out, or too
    few players are left, the game has already ended (phase REVEAL) and the
    host starts a new one.
    """
    failed = await deal_words(session, messenger)

    def sit_out(game: Game) -> list[str]:
        # Someone who texted LEAVE GAME during the deal is already gone for good.
        out = [name for name in failed if name in game.players]
        for name in out:
            game.remove_player(name)
            game.add_player(name)  # waits for the next game (or joins it, if this one ended)
        return out

    return await session.run(sit_out) if failed else []


# ---- the vote cards ------------------------------------------------------------


async def send_ballots(session: GameSession, messenger: Messenger) -> None:
    """Text everyone who hasn't voted the names they can vote for.

    A player has the same number on every card, so nobody is misunderstood when they
    say one out loud, and it stays theirs if someone leaves. A card that fails is no
    loss: the host asks out loud, and a name works too.
    """

    def number(game: Game) -> list[str]:
        if game.phase is not Phase.VOTING:
            return []
        session.ballot = dict(enumerate(game.players, 1))
        return list(game.pending_voters)

    async def send(voter: str) -> None:
        options = _options(session, voter)
        picture = await draw(vote_card, options, mascot(session))
        phone = session.phone_of(voter)
        if phone is None:
            return
        try:
            await messenger.send_card(phone, picture, vote_text(options))
        except ChertError as error:
            logger.warning("Could not send a player the vote card: %s", error)

    await asyncio.gather(*(send(voter) for voter in await session.run(number)))


def _options(session: GameSession, voter: str) -> list[tuple[int, str]]:
    """Who `voter` can vote for, with the numbers on their card."""
    ballot = session.ballot
    if not set(session.game.players) <= set(ballot.values()):  # none sent yet, or an old game's
        ballot = dict(enumerate(session.game.players, 1))
    return [(number, name) for number, name in ballot.items()
            if name != voter and name in session.game.players]


# ---- incoming texts ------------------------------------------------------------


def is_leave(text: str) -> bool:
    """Only the whole message LEAVE GAME: a plain "leave" could be a real clue."""
    return text.lower().strip(" \t\n.!").split() == ["leave", "game"]


def is_vote_call(text: str) -> bool:
    """Only the whole message VOTE (or LET'S VOTE): talk texted mid-discussion
    that happens to mention voting must not start the vote (CHE-26)."""
    return " ".join(text.lower().replace("\u2019", "'").strip(" \t\n.!").split()) in _VOTE_CALLS


def parse_choice(text: str) -> Choice | None:
    """"Another round" or "Guess the Impostor". None when it is not clear."""
    lowered = text.lower()
    wants_round = any(word in lowered for word in _CONTINUE)
    wants_vote = any(word in lowered for word in _VOTE)
    if wants_round == wants_vote:
        return None
    return Choice.CONTINUE if wants_round else Choice.VOTE


def parse_vote(text: str, players: list[str], voter: str) -> str | None:
    """The one other player named in the text. None if nobody or several are named."""
    named = [
        player
        for player in players
        if name_key(player) != name_key(voter)
        and re.search(rf"(?<!\w){_spaced(player)}(?!\w)", text, re.IGNORECASE)
    ]
    return named[0] if len(named) == 1 else None


def _spaced(name: str) -> str:
    """A pattern for a name that allows any or no spaces between its parts."""
    return r"\s*".join(re.escape(part) for part in name.split())


def parse_number(text: str, options: list[tuple[int, str]]) -> str | None:
    """Whose number on the vote card this is, when it is the whole text: "2", "#2", "2."."""
    found = re.fullmatch(r"#?\s*(\d{1,2})\s*[.!)]?", text.strip())
    return dict(options).get(int(found.group(1))) if found else None


async def handle_text(session: GameSession, sender_last4: str, text: str) -> str | None:
    """Apply one incoming text to the game. Returns the reply to send, if any.

    `ACK` means the text counted: `poll_once` puts a thumbs up on it.

    A text from a number that is not a player is ignored. So is a text that
    arrives when the game is not waiting for anything by text. LEAVE GAME works
    in every phase, and forgets the player's number (CHE-22).
    """
    player = session.player_for_phone(sender_last4)
    if player is None:
        return None
    text = text.strip()
    if is_leave(text):
        await session.leave(player)
        return LEFT_REPLY

    def apply(game: Game) -> str | None:
        if player not in game.players:
            return "You're in from the next game."

        if game.phase is Phase.CLUES:
            if not text or text.lower().strip(".! ") in _ACKS:
                return None
            if game.current_speaker != player:
                return f"It's {game.current_speaker}'s turn.\nSend your clue when it's yours."
            game.record_clue(player, text, source="text")
            return ACK

        if game.phase is Phase.DECISION:
            choice = parse_choice(text)
            if choice is None:
                return "Reply with one word:\n\nROUND for another round\nVOTE to guess the Impostor"
            game.record_decision(player, choice)
            return ACK

        if game.phase is Phase.DISCUSSION:
            if not is_vote_call(text):
                return "Ready to vote?\nText VOTE"
            game.end_discussion()
            return ACK  # the vote card is next

        if game.phase is Phase.VOTING:
            options = _options(session, player)
            target = parse_vote(text, game.players, player) or parse_number(text, options)
            if target is None:
                return vote_text(options)
            game.record_vote(player, target)
            return ACK

        if game.phase is Phase.TIEBREAK:
            options = game.tied_for(player)
            target = parse_vote(text, options, player) or parse_number(
                text, [(n, name) for n, name in _options(session, player) if name in options])
            if target is None:
                return "\n".join(("It's a tie! Reply with one name:", "", *options))
            game.record_pick(player, target)
            return ACK

        return None

    try:
        return await session.run(apply)
    except GameError as error:
        return str(error)


async def poll_once(
    session: GameSession,
    messenger: ChertMessenger,
    roster: dict[str, str] | None = None,
    roster_file: Path | None = None,
    handle=handle_text,
    first=None,
) -> int:
    """Fetch new texts, apply each to the game, send the replies. Returns how many arrived.

    With a `roster` (players.json, maybe still empty), phones that are not
    playing yet can join while the host is still gathering players (LOBBY). New
    players are saved to `roster_file`. `handle` is how the game being played reads
    a player's text. `first(text)` is asked before anything else, and takes the text by
    returning True: "go back" during a sign-up isn't a name (CHE-77).
    """
    texts: list[Inbound] = await messenger.new_inbound()
    replies = []
    for text in texts:
        if first is not None and first(text.text):
            continue
        # Look the number up first: LEAVE GAME removes it, and they still get a goodbye.
        phone = session.phone_of(session.player_for_phone(text.sender_last4) or "")
        gathering = roster is not None and session.game.phase == Phase.LOBBY  # every game has one
        # A full number means a sign-up, even if a player's number ends the same.
        given = parse_signup(text.text)[1] if gathering else None
        if gathering and (not phone or (given and _digits(given) != _digits(phone))):
            phone, reply = await check_in(
                session, roster, text.sender_last4, text.text, roster_file)
        else:
            reply = await handle(session, text.sender_last4, text.text)
        if reply and phone:
            replies.append(_answer(messenger, text, phone, reply))
    # After every text has been applied, so no vote waits for another's reply.
    await asyncio.gather(*replies)
    return len(texts)


async def _answer(messenger: Messenger, text: Inbound, phone: str, reply: str) -> None:
    try:
        if reply == ACK:
            try:
                await messenger.react(text.id)
                return
            except ChertError as error:
                logger.warning("Could not react to a text, so it is answered: %s", error)
        await messenger.send_private(phone, reply)
    except ChertError as error:
        logger.warning("Could not reply to a player: %s", error)


async def poll_forever(
    session: GameSession,
    messenger: ChertMessenger,
    seconds: float = POLL_SECONDS,
    roster: dict[str, str] | None = None,
    roster_file: Path | None = None,
    handle=handle_text,
) -> None:
    """Run alongside the call. Cancel the task to stop. A failed poll is retried next time."""
    await poll_current(lambda: dict(session=session, roster=roster, roster_file=roster_file,
                                    handle=handle), messenger, seconds)


async def poll_current(current, messenger: ChertMessenger, seconds: float = POLL_SECONDS) -> None:
    """`poll_forever` for a call that goes from game to game (CHE-77): `current()` returns what
    `poll_once` needs for the one being played. One poller for the whole call, so a text sent
    while the games change is not lost."""
    await messenger.skip_existing()
    while True:
        try:
            await poll_once(messenger=messenger, **current())
        except ChertError as error:
            logger.warning("Could not check for texts: %s", error)
        await asyncio.sleep(seconds)


# ---- recap ---------------------------------------------------------------------


async def send_recap(session: GameSession, messenger: Messenger, card=recap_card,
                     words=recap_text) -> str:
    """Send each player the recap card (`card`, or `words` if it can't be sent). Returns "private", or "none" if none went out.

    Chert's group chats take plain text only, so the card goes to everyone one to one.
    """
    result = await session.run(lambda game: game.result)
    if result is None:
        raise GameError("There is no finished game to recap.")
    picture, text = await draw(card, result, mascot(session)), words(result)

    async def send(phone: str) -> bool:
        try:
            await messenger.send_card(phone, picture, text)
            return True
        except ChertError as error:
            logger.warning("Could not send a player the recap: %s", error)
            return False

    sent = await asyncio.gather(*(send(phone) for phone in sorted(set(session.phones.values()))))
    return "private" if any(sent) else "none"
