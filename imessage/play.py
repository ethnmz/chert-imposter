"""The game's iMessage side (CHE-18): secret words, text fallback, group recap.

Plain code only. Wording lives in the `*_text` functions so it is easy to edit.

    await deal_words_or_remove(session, messenger)   # game.phase is WORDS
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
from game import Choice, Game, GameError, Outcome, Phase, Result, name_key
from imessage.client import ChertError, ChertMessenger, Inbound

logger = logging.getLogger(__name__)

POLL_SECONDS = 3.0
MAX_QUOTE = 80  # characters of a player's answer quoted in the recap

# A late "ok" must not be taken as a clue.
_ACKS = {"ok", "okay", "k", "kk", "got it", "gotit", "yes", "yep", "yup", "y", "ready", "done", "👍",
         "thanks", "thx", "ty"}
_CONTINUE = ("another", "again", "round", "continue", "more")
_VOTE = ("vote", "guess")
_VOTE_CALLS = {"vote", "vote now", "let's vote", "lets vote"}

LEFT_REPLY = "You're out of the game. Thanks for playing!"


# ---- wording -----------------------------------------------------------------


def word_text(game_number: int, category: str, word: str) -> str:
    """Every player gets exactly this format, so the Impostor's text looks the same."""
    return (
        f"Impostor, game {game_number}\n"
        f"Category: {category}\n"
        f"Your word: {word}\n"
        "Keep it secret. If you have to go, text LEAVE GAME."
    )


def recap_text(result: Result) -> str:
    lines = [f"Impostor, game {result.game_number} recap", _headline(result)]
    lines.append(
        f"Words: {result.common_word} (everyone else) and {result.odd_word} (the Impostor)."
    )

    for number in range(1, result.rounds + 1):
        clues = [
            f"{c['player']}: {c['text'] if c['text'] else '(no clue)'}"
            for c in result.clues
            if c["round"] == number
        ]
        if clues:
            lines.append(f"Round {number} clues: " + ", ".join(clues))

    if result.votes:
        lines.append("Votes: " + ", ".join(f"{v} → {t}" for v, t in result.votes.items()))
    if highlight := _highlight(result):
        lines.append("Highlight: " + highlight)

    lines.append(_scoreboard(result))
    return "\n".join(lines)


def _headline(result: Result) -> str:
    if result.outcome is Outcome.CREW_WINS:
        return f"The group wins! {result.impostor} was the Impostor and got caught."
    if result.outcome is Outcome.IMPOSTOR_WINS:
        return f"The Impostor wins! It was {result.impostor}. {_how_they_got_away(result)}"
    if result.outcome is Outcome.IMPOSTOR_LEFT:
        return f"Game over: {result.impostor} was the Impostor and left the call. No points."
    return f"Game over: not enough players left. {result.impostor} was the Impostor. No points."


def _how_they_got_away(result: Result) -> str:
    if not result.votes:
        return "Nobody voted."
    if len(result.accused) > 1:
        return f"The vote was a tie between {_names(result.accused)}."
    return f"Most votes went to {result.accused[0]}."


def _highlight(result: Result) -> str | None:
    """Up to two moments: how the vote went, then something a player said."""
    return " ".join(filter(None, (_vote_highlight(result), _clue_highlight(result)))) or None


def _vote_highlight(result: Result) -> str | None:
    if not result.votes:
        return None
    right = [voter for voter, target in result.votes.items() if target == result.impostor]
    if not right:
        return f"Nobody voted for {result.impostor}."
    if len(right) == len(result.votes):
        return f"Everyone who voted picked {result.impostor}."
    if len(right) == 1:
        return f"Only {right[0]} saw through {result.impostor}."
    return f"{len(right)} of {len(result.votes)} votes went to {result.impostor}."


def _clue_highlight(result: Result) -> str | None:
    """Two players with the same clue, else how the Impostor (or anyone) explained theirs."""
    said: dict[str, tuple[str, list[str]]] = {}  # clue, ignoring case -> (as said, players)
    for clue in result.clues:
        if clue["text"]:
            _, players = said.setdefault(name_key(clue["text"].strip(" .!?")), (clue["text"], []))
            if clue["player"] not in players:
                players.append(clue["player"])
    text, players = max(said.values(), key=lambda item: len(item[1]), default=("", []))
    if len(players) > 1:
        return f"{_names(players)} gave the same clue: {_quote(text)}."

    answered = [i for i in result.interrogations if i["answer"]]
    if not answered:
        return None
    pick = next((i for i in answered if i["player"] == result.impostor), answered[0])
    return f"{pick['player']} explained: {_quote(pick['answer'])}."


def _quote(text: str) -> str:
    """Spoken answers can run long, so keep quotes to about one line of a text."""
    text = " ".join(text.split()).rstrip(".")
    if len(text) > MAX_QUOTE:
        text = text[:MAX_QUOTE].rsplit(" ", 1)[0] + "…"
    return f"“{text}”"


def _names(names: list[str]) -> str:
    if len(names) < 2:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def _scoreboard(result: Result) -> str:
    """Running totals for this call. Scores start again on the next call."""
    title = "Scoreboard"
    if result.game_number > 1:
        title += f" after {result.game_number} games"
    if not any(result.scores.values()):
        return f"{title}: no points yet."
    # Same order as the host reads them out (`script.scoreboard`).
    ranked = sorted(result.scores.items(), key=lambda item: (-item[1], name_key(item[0])))
    return f"{title}: " + ", ".join(f"{name} {score}" for name, score in ranked)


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

NAME_HELP = "Text me your first name and your phone number together, like: Ana 555 123 4567."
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
        return phone, ("Your number ends in the same four digits as another player's, "
                       "so I can't tell your texts apart. Sorry, you can't join this game.")

    saved = next((n for n, p in roster.items() if _digits(p) == _digits(phone)), None)
    name = saved or new_name
    if name is None:
        return phone, NAME_HELP
    if saved is None and any(name_key(name) == name_key(other) for other in roster):
        return phone, f"I already know a {name}. Text me a different name with your number."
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
    return phone, f"You're in, {player}. Head back to the call."


# ---- secret words --------------------------------------------------------------


async def deal_words(session: GameSession, messenger: Messenger) -> list[str]:
    """Text each player their word. Returns the players who could not be texted.

    One failed text does not stop the rest. The host decides what to do about
    the players returned here (for example, wait and call this again for them).
    """

    def collect(game: Game) -> list[tuple[str, str]]:
        if game.pair is None:
            raise GameError("No game is running.")
        return [
            (name, word_text(game.game_number, game.pair.category, game.word_for(name)))
            for name in game.players
        ]

    failed = []
    for name, text in await session.run(collect):
        phone = session.phone_of(name)
        try:
            if phone is None:
                raise LookupError("no phone number")
            await messenger.send_private(phone, text)
        except (ChertError, LookupError) as error:
            # Never log the text: it holds the secret word.
            logger.warning("Could not text %s their word: %s", name, error)
            failed.append(name)
    return failed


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


def _others(game: Game, player: str) -> str:
    return ", ".join(name for name in game.players if name != player)


async def handle_text(session: GameSession, sender_last4: str, text: str) -> str | None:
    """Apply one incoming text to the game. Returns the reply to send, if any.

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
                return f"It's {game.current_speaker}'s turn. Send your clue when it's yours."
            game.record_clue(player, text, source="text")
            return "Clue received."

        if game.phase is Phase.DECISION:
            choice = parse_choice(text)
            if choice is None:
                return "Reply ROUND for another round, or VOTE to guess the Impostor."
            game.record_decision(player, choice)
            return "Counted."

        if game.phase is Phase.DISCUSSION:
            if not is_vote_call(text):
                return "Text VOTE when you're ready to vote."
            game.end_discussion()
            return f"Vote called. Now text me one name: {_others(game, player)}."

        if game.phase is Phase.VOTING:
            target = parse_vote(text, game.players, player)
            if target is None:
                return f"Reply with one name: {_others(game, player)}."
            game.record_vote(player, target)
            return "Vote received."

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
) -> int:
    """Fetch new texts, apply each to the game, send the replies. Returns how many arrived.

    With a `roster` (players.json, maybe still empty), phones that are not
    playing yet can join while the host is still gathering players (LOBBY). New
    players are saved to `roster_file`.
    """
    texts: list[Inbound] = await messenger.new_inbound()
    for text in texts:
        # Look the number up first: LEAVE GAME removes it, and they still get a goodbye.
        phone = session.phone_of(session.player_for_phone(text.sender_last4) or "")
        gathering = roster is not None and session.game.phase is Phase.LOBBY
        # A full number means a sign-up, even if a player's number ends the same.
        given = parse_signup(text.text)[1] if gathering else None
        if gathering and (not phone or (given and _digits(given) != _digits(phone))):
            phone, reply = await check_in(
                session, roster, text.sender_last4, text.text, roster_file)
        else:
            reply = await handle_text(session, text.sender_last4, text.text)
        if reply and phone:
            try:
                await messenger.send_private(phone, reply)
            except ChertError as error:
                logger.warning("Could not reply to a player: %s", error)
    return len(texts)


async def poll_forever(
    session: GameSession,
    messenger: ChertMessenger,
    seconds: float = POLL_SECONDS,
    roster: dict[str, str] | None = None,
    roster_file: Path | None = None,
) -> None:
    """Run alongside the call. Cancel the task to stop. A failed poll is retried next time."""
    await messenger.skip_existing()
    while True:
        try:
            await poll_once(session, messenger, roster, roster_file)
        except ChertError as error:
            logger.warning("Could not check for texts: %s", error)
        await asyncio.sleep(seconds)


# ---- recap ---------------------------------------------------------------------


async def send_recap(session: GameSession, messenger: Messenger) -> str:
    """Send the recap to the group chat. Returns "group", "private" or "none".

    If the group text is refused (group texting off, a phone not joined), each
    player gets the recap privately instead. If Chert's answer was uncertain
    (502) the recap may already be out, so nothing more is sent.
    """
    result = await session.run(lambda game: game.result)
    if result is None:
        raise GameError("There is no finished game to recap.")
    text = recap_text(result)
    phones = sorted(set(session.phones.values()))

    if len(phones) >= 2:
        try:
            await messenger.send_group(phones, text)
            return "group"
        except ChertError as error:
            logger.warning("Group recap failed: %s", error)
            if error.status >= 500:
                return "none"

    sent = 0
    for phone in phones:
        try:
            await messenger.send_private(phone, text)
            sent += 1
        except ChertError as error:
            logger.warning("Could not send a player the recap: %s", error)
    return "private" if sent else "none"
