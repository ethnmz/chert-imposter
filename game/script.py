"""What the AI host says, in order (CHE-11).

Every line the host speaks has a plain-code version here, so a game runs end
to end with no AI at all. Claude is used for exactly two things, both optional
and both with a fallback:

- `interrogation_questions`: a roast of a vague clue, ending in a question (CHE-41).
  Claude is shown the category and the clues only, never the secret words or
  who the Impostor is, so it cannot give anything away. Questions are still
  checked in code and dropped if they contain either word.
- `reveal_story`: a one-line teaser that stops just before the reveal and never
  goes back over the clues (CHE-35). The facts (who it was, the words, the scores) always come
  from `reveal_facts`, never from Claude, so the reveal can't be wrong.

The host (CHE-20) decides when to say each line by reading `game.phase`.
Lines are short sentences written to be spoken aloud.
"""

from __future__ import annotations

import logging
import re
import zlib
from typing import TYPE_CHECKING

from pydantic import BaseModel

from game.machine import (
    DISCUSSION_SECONDS,
    TIEBREAK_SECONDS,
    FORMATS,
    FULL,
    MAX_PLAYERS,
    Format,
    Game,
    Outcome,
    Result,
    WordPair,
    name_key,
)

if TYPE_CHECKING:
    import anthropic

log = logging.getLogger(__name__)

MODEL = "claude-opus-5-5"
MAX_QUESTIONS_PER_ROUND = FULL.questions_per_round  # full game; a Game's format sets its own

# ---- start and join ---------------------------------------------------------

# CHE-32: the full game is the default now that calls last 15 minutes, so it
# gets the same treatment as the quick game below (decision 11). The old
# walkthrough also promised 30 s of talk and spoken votes, both out of date.
# The only thing no step's own line sets up is that there can be more rounds.
RULES = ("One of you is the Impostor, with a different secret word. After each round of "
         "clues, you choose: another round, or guess the Impostor. Let's find them.")

# CHE-31: the playtest found the spoken rules redundant. Each step's own line
# says what to do (your word is texted, "Ana, your clue?", "who's the
# Impostor?"), so a quick game opens with just the premise.
QUICK_RULES = "One of you is the Impostor, with a different secret word. Let's find them."


def rules(format: Format = FULL) -> str:
    """What the host says about the game at the start of a call, for the format."""
    if format.max_rounds == 1:
        return QUICK_RULES
    return RULES


def rules_known() -> str:
    """Instead of `rules` when everyone has played on an earlier call (CHE-35)."""
    return "You all know how this works. Let's find the Impostor."


def next_game(number: int) -> str:
    """A rematch in the same call: no rules again (CHE-35)."""
    return f"Game {number}. New words."


def welcome(players: list[str]) -> str:
    if not players:
        return "Hey everyone! I'm your Impostor host. Say your name so I know who's playing."
    return f"Hey everyone! I'm your Impostor host. I've got {_join(players)}. Did I get everyone?"


def text_your_name() -> str:
    """The greeting when players check in by text (players.json holds their numbers)."""
    return ("Hey everyone! I'm your Impostor host. To join, text me at this same number. "
            "If you've played before, just say hi. If you're new, text your first name "
            "and your phone number.")


def still_waiting(players: list[str]) -> str:
    if not players:
        return "I don't have anyone yet. Text me to join. If you're new, send your name and phone number."
    return f"I've got {_join(players)} so far. If you're playing, text me. If you're new, send your name and phone number."


def checked_in(players: list[str]) -> str:
    return f"Great, I've got {_join(players)}."


def too_few_joined(count: int, needed: int) -> str:
    have = "nobody" if count == 0 else f"only {count}"
    return f"I have {have}, and we need at least {needed} to play."


def too_few_checked_in(count: int, needed: int, menu: bool = False) -> str:
    """`menu`: the call goes on at the menu (CHE-77)."""
    after = "Back to the menu!" if menu else "Text me your names, then call me back."
    return f"{too_few_joined(count, needed)} {after}"


ANYONE_ELSE = ("Anyone else playing? Text me at this same number: just say hi if you've played "
               "before, or your first name and phone number if you're new.")


def still_here(players: list[str]) -> str:
    """The sign-up for another game on the same call: nobody has to do it twice (CHE-77)."""
    return f"I've still got {_join(players)}. {ANYONE_ELSE}"


def player_joined_mid_game(name: str) -> str:
    return f"Welcome, {name}! A game's already going, so you'll be dealt in next game."


def game_full(name: str) -> str:
    return f"Sorry {name}, the game is full at {MAX_PLAYERS} players. You can watch this one."


def name_taken(name: str) -> str:
    return f"We already have a {name}. Can you give me a nickname instead?"


def words_sent() -> str:
    return "I just texted you your secret word. Take a look, and keep it to yourself."


def sat_out(names: list[str]) -> str:
    """After `deal_words_or_remove`: players whose word text failed sit out this game."""
    who = _join(names)
    verb = "they'll" if len(names) > 1 else "you'll"
    return f"I couldn't text {who}, so {verb} sit this game out and play the next one."


def redeal() -> str:
    """Said when a text failure ended the game before it started. Never reveal that game:
    nobody played it, and its result would name the player who couldn't be texted."""
    return "Let me deal that again."


# ---- clue rounds ------------------------------------------------------------


def round_start(round_number: int, order: list[str]) -> str:
    """`your_turn` follows at once and names the first speaker, so this doesn't.
    Later rounds skip the order too: each player is called by name (CHE-41)."""
    if round_number == 1:
        return f"Everyone's got their word. The order is {_join(order)}."
    return f"Round {round_number}. Same words, new clues."


def your_turn(name: str) -> str:
    return f"{name}, your clue?"


def clue_skipped(name: str) -> str:
    return f"I didn't catch a clue from {name}. Moving on."


def text_fallback_hint(name: str) -> str:
    return f"{name}, I'm having trouble hearing you. Say it again, or text me your clue."


# ---- mini-round interrogation ---------------------------------------------


class _Questions(BaseModel):
    questions: list[str]


def interrogation_targets(game: Game, limit: int | None = None) -> list[dict]:
    """Which of this round's clues the host asks about, in plain code.

    Vaguest first: a skipped clue, then a clue someone else also gave this
    round, then the shortest. Ties go in speaking order, so it's repeatable.
    Everyone is a candidate, the Impostor included, so being questioned
    means nothing on its own.

    At least one question is about a clue that was heard, if there is one
    (CHE-30): otherwise a missed clue uses up a quick game's only question and
    nobody gets questioned about their clue.
    """
    if limit is None:
        limit = game.format.questions_per_round
    clues = [c for c in game.clues if c["round"] == game.round and c["player"] in game.players]
    said = [name_key(quoted(c["text"])) for c in clues if c["text"]]

    def vagueness(item: tuple[int, dict]) -> tuple[int, int, int]:
        index, clue = item
        if clue["text"] is None:
            return (0, 0, index)
        repeated = said.count(name_key(quoted(clue["text"]))) > 1
        return (1 if repeated else 2, len(quoted(clue["text"])), index)

    ranked = sorted(enumerate(clues), key=vagueness)
    picked = [clue for _, clue in ranked[:limit]]
    if picked and all(c["text"] is None for c in picked):
        heard = next((clue for _, clue in ranked if clue["text"] is not None), None)
        if heard is not None:
            picked[-1] = heard
    return picked


# Said while Claude writes the questions, so the call isn't silent (CHE-41).
# These and the lines below are all the host has when Claude is off, so there are
# enough for a few games: `variety` moves the starting point with each game's words.
# A game repeats none of them, and a saved game picks the same ones again.
# They roast the clues, never one suspect.
CLUES_HEARD = (  # one group per round
    ("Okay. I have notes.", "Well. Those were certainly words.",
     "Right. We need to talk about that."),
    ("Wow. Somehow that round was worse.", "Two rounds in, and I trust nobody.",
     "I gave you a second chance, and you did that with it."),
    ("Three rounds, and I still have questions.", "Last clues, and still a crime scene.",
     "That was the best you had left? Okay."),
)
COMEBACKS = (
    "Sure. That cleared up nothing.",
    "I've heard better alibis from toddlers.",
    "Noted. Judged, but noted.",
    "Bold answer. Wrong tone, but bold.",
    "Okay. Nobody write that down.",
    "I'll allow it. I won't respect it.",
    "That answer had a lot of confidence and no information.",
)
ROASTS = (
    "{player}, you said \"{clue}\". Out loud. To your friends. Why?",
    "{player}, of all the words you know, you picked \"{clue}\". Care to explain?",
    "{player}, \"{clue}\"? My toaster gives better clues. What did you mean?",
    "{player}, \"{clue}\". Did you panic, or was that the plan?",
    "{player}, \"{clue}\" is doing a lot of nothing for me. What's the connection?",
    "{player}, I heard \"{clue}\" and I have concerns. Want to defend it?",
    "{player}, \"{clue}\" could describe half the planet. Can you narrow it down?",
    "{player}, \"{clue}\". That's a clue the way a shrug is an answer. What does it mean?",
    "{player}, walk me through \"{clue}\". Slowly. How did you get there?",
    "{player}, \"{clue}\" raised more questions than it answered. Can you answer one?",
    "{player}, you had all that time and landed on \"{clue}\". What was second place?",
    "{player}, \"{clue}\"? I've read clearer fortune cookies. What were you going for?",
    "{player}, on a scale of one to ten, how proud are you of \"{clue}\", and why?",
    "{player}, explain \"{clue}\" like I'm five. What does it mean?",
    "{player}, \"{clue}\" is either genius or a cry for help. Which one, and why?",
    "{player}, if \"{clue}\" was a hint, I missed it. Who was that for?",
    "{player}, I'm putting \"{clue}\" on trial. What's your defense?",
    "{player}, \"{clue}\". Say more, because that was the bare minimum. What's the link?",
)
SILENT_ROASTS = (
    "{player}, your clue was silence. Want to try an actual word?",
    "{player}, I got nothing from you. Can we have one word now?",
    "{player}, I've had better clues from a dial tone. Can I get one word?",
    "{player}, that was a lovely pause. Got a clue to go with it?",
    "{player}, the group got a clue from everyone but you. What have you got?",
    "{player}, I waited, and nothing. Give me one word. What is it?",
)
MAX_QUESTION_WORDS = 30  # a longer draft from Claude is dropped: it stalls the round


def variety(pair: WordPair | None) -> int:
    """Where a game starts in the ready-made lines. From its words, so it changes between
    games and calls, but a restarted host gets the same number."""
    if pair is None:
        return 0
    return zlib.crc32("/".join(sorted((name_key(pair.common), name_key(pair.odd)))).encode())


def clues_heard(round_number: int, start: int = 0) -> str:
    lines = CLUES_HEARD[(round_number - 1) % len(CLUES_HEARD)]
    return lines[start % len(lines)]


def comeback(round_number: int, start: int = 0) -> str:
    """After the round's last answer. The same whoever answered, so it hints at nobody."""
    return COMEBACKS[(start + round_number - 1) % len(COMEBACKS)]


# Sounds people make while thinking, anywhere in a sentence, with the commas and dots
# round them. "Uh-oh" and "uh-huh" are words.
HESITATION = re.compile(
    r"[\s,\u2026]*(?<![\w'-])(?:u+m+|u+h+m*|e+r+m*|h+m+|a+h+)(?!['-]?\w|\s+oh\b)[\s,.\u2026-]*",
    re.IGNORECASE)
# Words that only buy time, when they are set off at the start: "Like, sweet".
OPENER = re.compile(r"^(?:(?:like|so|well|okay|ok|i mean|you know|let me (?:think|see))"
                    r"\s*[,.\u2026]+\s*)+(?=\w)", re.IGNORECASE)
THINKING = re.compile(r"^let me (?:think|see)\W*$", re.IGNORECASE)


def without_fillers(text: str) -> str:
    """What was said, minus the thinking sounds: "It's, um, sweet." is "It's sweet."
    (CHE-46). Empty if there was nothing else, so the host keeps listening."""
    def drop(match):
        sound = match.group().strip(" ,.\u2026-")
        return match.group() if sound == "ER" else " "  # the hospital, or the show
    kept = OPENER.sub("", HESITATION.sub(drop, text).strip())
    return kept if re.search(r"\w", kept) and not THINKING.match(kept) else ""


def quoted(text: str) -> str:
    """A clue as the host repeats it: "Um, flavorful." is "flavorful". A clue that
    is nothing but "um" (it was texted) stays as it is."""
    return without_fillers(text).strip(" ,.;:…") or text


def fallback_question(clue: dict, index: int = 0, start: int = 0) -> str:
    """A roast that works for any clue. `index`: which question of the round it is.
    `start`: the game's `variety`."""
    lines = SILENT_ROASTS if clue["text"] is None else ROASTS
    line = lines[(start + (clue["round"] - 1) * FULL.questions_per_round + index) % len(lines)]
    return line.format(player=clue["player"], clue=quoted(clue["text"] or ""))


def interrogation_questions(
    game: Game, client: anthropic.Anthropic | None = None, limit: int | None = None
) -> list[dict]:
    """[{"player", "question"}] for the mini-round after the clues.

    With a client, Claude phrases the questions. Anything that fails, or names
    a secret word, falls back to `fallback_question` for that clue.
    """
    targets = interrogation_targets(game, limit)
    start = variety(game.pair)
    questions = [fallback_question(c, i, start) for i, c in enumerate(targets)]
    if client is not None and targets and game.pair is not None:
        drafted = _draft_questions(client, game, targets)
        for i, draft in enumerate(drafted[: len(targets)]):
            if draft and len(draft.split()) <= MAX_QUESTION_WORDS \
                    and _safe(draft, game.pair) and name_key(targets[i]["player"]) in name_key(draft):
                questions[i] = draft
    return [{"player": c["player"], "question": q} for c, q in zip(targets, questions, strict=True)]


def _draft_questions(client: anthropic.Anthropic, game: Game, targets: list[dict]) -> list[str]:
    import anthropic  # only needed when a client is used

    assert game.pair is not None
    round_clues = "\n".join(
        f"- {c['player']}: {quoted(c['text'] or '(no clue)')}" for c in game.clues if c["round"] == game.round
    )
    asks = "\n".join(f"{i + 1}. {c['player']}" for i, c in enumerate(targets))
    prompt = (
        "You're the host of Impostor, a party game on a group FaceTime call with friends: quick, dry "
        "and merciless about bad clues. Everyone has the same secret word except one Impostor, who "
        "has a related word. You don't know the words or who the Impostor is.\n\n"
        f"The category is {game.pair.category}. This round's clues:\n{round_clues}\n\n"
        "For each of these players, write one line: a sharp, funny roast of the clue they gave, then "
        "a short question that makes them defend it. If they gave no clue, roast the silence and ask "
        "for one word now.\n"
        "- Start with the player's name and end with the question. 20 words at most, easy to say out loud.\n"
        "- Be specific to that exact clue. No generic jokes.\n"
        "- Roast the clue, never the person: nothing about looks, family, identity or background. "
        "Never flirty or suggestive.\n"
        "- Go equally hard on everyone. Don't accuse anyone or hint that they are or aren't the "
        "Impostor, and don't guess the secret word.\n\n"
        f"In this order:\n{asks}"
    )
    try:
        response = client.messages.parse(
            model=MODEL,
            max_tokens=2048,
            output_config={"effort": "low"},  # spoken live, between rounds
            messages=[{"role": "user", "content": prompt}],
            output_format=_Questions,
        )
    except anthropic.APIError as error:
        log.warning("Interrogation questions failed: %s", error)
        return []
    if response.stop_reason != "end_turn" or response.parsed_output is None:
        return []
    return [q.strip() for q in response.parsed_output.questions]


def _safe(text: str, pair: WordPair) -> bool:
    """False if the text gives away either secret word."""
    said = name_key(text)
    return name_key(pair.common) not in said and name_key(pair.odd) not in said


# ---- another round or vote -------------------------------------------------


def decision_prompt() -> str:
    return "Okay, what do you want to do: another round, or guess the Impostor?"


def decision_by_text() -> str:
    """After a round when players can text (CHE-29): everyone answers at once, unheard."""
    return "Another round, or guess the Impostor? Text me ROUND or VOTE. A tie means we guess."


def waiting_for_decisions(names: list[str]) -> str:
    """Says who hasn't answered yet, never what anyone answered."""
    return f"Still need a ROUND or VOTE from {_join(names)}."


def last_round_done(max_rounds: int = FULL.max_rounds) -> str:
    """Said instead of decision_prompt after the format's last round, when the game skips the question."""
    if max_rounds == 1:  # quick game: there was only ever one round
        return "Clues are in. Time to find the Impostor."
    return "That was the last round. Time to find the Impostor."


def decision_result(another_round: bool) -> str:
    return "Another round it is." if another_round else "Time to find the Impostor."


# ---- discussion and voting -------------------------------------------------


def discussion_start(seconds: int = DISCUSSION_SECONDS) -> str:
    return (f"Talk it out, then say \"let's vote\" or text me VOTE. "
            f"You've got {seconds} seconds. Go!")


def discussion_warning(seconds_left: int = 10) -> str:
    return f"{seconds_left} seconds left."


def discussion_end(called: bool = False, by_text: bool = False) -> str:
    """`called`: a player called the vote before the cap ran out.
    `by_text`: votes are texted, so `vote_by_text` follows instead of spoken turns."""
    opener = "Vote called." if called else "Time's up."
    if by_text:
        return opener
    return f"{opener} I'll ask each of you for your vote. No reactions until everyone's in."


def vote_by_text() -> str:
    return "Text me the name of the Impostor. Votes are secret until they're all in, so no hints."


def waiting_for_votes(names: list[str]) -> str:
    """Says who hasn't voted yet, never who anyone voted for."""
    return f"Still waiting on a vote from {_join(names)}."


def ask_vote(name: str) -> str:
    return f"{name}, who's the Impostor?"


def vote_unclear(name: str, options: list[str]) -> str:
    return f"Sorry {name}, I didn't catch that. Who do you vote for: {_join(options, 'or')}?"


def no_self_vote(name: str) -> str:
    return f"Nice try, {name}. You can't vote for yourself. Pick someone else."


def votes_in() -> str:
    return "All the votes are in."


def tie_start(tied: list[str], seconds: int = TIEBREAK_SECONDS) -> str:
    """The vote tied (CHE-40): the group talks it out and texts in one name."""
    return (f"It's a tie between {_join(tied)}! You've got {seconds} seconds to agree on one. "
            "It only counts if more than half of you text me the same name. Go!")


def tie_warning(seconds_left: int = 10) -> str:
    return f"Text me the name you agreed on. {seconds_left} seconds left."


def tie_end(accused: list[str]) -> str:
    """`accused`: the one player the group settled on, or everyone still tied."""
    if len(accused) == 1:
        return f"Okay, so it's {accused[0]}."
    return "Time's up, and you couldn't agree on anyone."


def back_for_reveal() -> str:
    """The host restarted after the votes were counted (CHE-45): the reveal is repeated."""
    return "Sorry, I dropped out for a second. I've still got your votes, so here's the reveal."


# ---- reveal ----------------------------------------------------------------


def votes_reveal(result: Result) -> str:
    """Who voted for whom, said just before `reveal_facts`. "" when nobody voted.

    Voters are grouped by who they picked, so it stays short with 8 players.
    """
    voters: dict[str, list[str]] = {}
    for voter, target in result.votes.items():
        voters.setdefault(target, []).append(voter)
    return " ".join(f"{_join(names)} voted for {target}." for target, names in voters.items())


def reveal_facts(result: Result) -> str:
    """The reveal itself. Always plain code, so it is always right."""
    words = f"Everyone else had {result.common_word}. The Impostor had {result.odd_word}."
    if result.outcome is Outcome.IMPOSTOR_LEFT:
        return f"{result.impostor} left the call, and they were the Impostor! {words} No points this game."
    if result.outcome is Outcome.NOT_ENOUGH_PLAYERS:
        return f"Too many people left to keep going. The Impostor was {result.impostor}. {words} No points this game."

    lines = [_vote_summary(result), f"The Impostor was... {result.impostor}!", words]
    if result.outcome is Outcome.CREW_WINS:
        lines.append(f"{result.impostor}, work on that poker face. The group wins!")
    elif not result.votes:
        lines.append("Zero votes. Incredible detective work. The Impostor wins!")
    elif len(result.accused) > 1:
        lines.append("It was a tie, and a tie means the Impostor gets away. The Impostor wins!")
    else:
        lines.append(f"You all turned on {result.accused[0]}, who did nothing. {result.impostor} wins!")
    return " ".join(lines)


def reveal_parts(result: Result) -> tuple[str, str, str] | None:
    """`reveal_facts` in three pieces, so the host can put a drum roll before the
    name and a hit after it: (up to the name, the name, the rest).
    None for a game that ended early, which is told in one go."""
    if result.outcome in (Outcome.IMPOSTOR_LEFT, Outcome.NOT_ENOUGH_PLAYERS):
        return None
    start = f"{_vote_summary(result)} The Impostor was..."
    name = f"{result.impostor}!"
    return start, name, reveal_facts(result)[len(start) + len(name) + 2:]


def _vote_summary(result: Result) -> str:
    if not result.votes:
        return "Nobody voted."
    if len(result.accused) > 1:
        return f"It's a tie between {_join(result.accused)}."
    if result.tied:
        return f"After a tie, you settled on {result.accused[0]}."
    return f"Most of you voted for {result.accused[0]}."


def scoreboard(scores: dict[str, int]) -> str:
    ranked = sorted(scores.items(), key=lambda item: (-item[1], name_key(item[0])))
    parts = [f"{name} {points}" for name, points in ranked]
    return f"Scores: {_join(parts)}."


def winner_caption(result: Result) -> str:
    """Short text for the winner frame on the host's camera."""
    if result.outcome is Outcome.CREW_WINS:
        return "THE GROUP WINS"
    if result.outcome is Outcome.IMPOSTOR_WINS:
        return f"{result.impostor.upper()} WINS"
    return "NO WINNER"


# Said when Claude's teaser can't be used. Picked by game, so a rematch gets a new one.
TEASERS = (
    "{rounds} of clues, some of them criminal, and one terrible liar. Let's see who.",
    "Somebody here has been faking it the whole time. Let's find out who.",
    "One of you had no idea what was going on. More than usual, I mean.",
    "You've made your choice, and I have never seen a group so sure of so little.",
    "The votes are locked, the friendships are not. Here we go.",
    "Somebody got away with it, or somebody is about to be very embarrassed.",
    "I've watched all of you closely, and honestly, you all looked guilty.",
)


def fallback_story(result: Result) -> str:
    rounds = "One round" if result.rounds == 1 else f"{result.rounds} rounds"
    start = variety(WordPair(result.category, result.common_word, result.odd_word))
    return TEASERS[(start + result.game_number - 1) % len(TEASERS)].format(rounds=rounds)


def _repeats_a_clue(text: str, result: Result) -> bool:
    """True if the text says any of the game's clues again, as whole words."""
    clues = (" ".join(re.findall(r"\w+", c["text"].casefold())) for c in result.clues if c["text"])
    said = f" {' '.join(re.findall(r'\w+', text.casefold()))} "
    return any(clue and f" {clue} " in said for clue in clues)


def reveal_story(result: Result, client: anthropic.Anthropic | None = None) -> str:
    """A short teaser about how the game went, ending just before the reveal.

    It never goes back over the clues: players heard them, and the questions
    already roasted them (CHE-35). A draft that repeats one is replaced.
    Say this, then `reveal_facts`. Returns "" for games that ended early.
    """
    if result.outcome in (Outcome.IMPOSTOR_LEFT, Outcome.NOT_ENOUGH_PLAYERS):
        return ""
    if client is None:
        return fallback_story(result)
    import anthropic  # only needed when a client is used

    words = FORMATS.get(result.format, FULL).story_words
    clues = "\n".join(
        f"- Round {c['round']}, {c['player']}: {c['text'] or '(no clue)'}" for c in result.clues
    )
    prompt = (
        "You're the host of Impostor, a party game on a group FaceTime call with friends. "
        "The votes are in and everyone is waiting to hear who the Impostor was. Say 1 or 2 "
        f"spoken sentences, under {words} words in total, that build suspense right before the "
        "reveal: dry, sharp and funny, like a friend who never lets anything go. Joke about how "
        "the whole group played, never about one player, so it doesn't point to anyone. Nothing "
        "about looks, family, identity or background, and never flirty or suggestive.\n\n"
        "Everyone just heard these clues, so do NOT recap them. Don't quote, list, paraphrase or "
        "retell any clue, and don't say who gave which. They're only here so you know how the "
        f"game went:\n{clues}\n\n"
        f"Category: {result.category}. Everyone's word: {result.common_word}. "
        f"The Impostor's word: {result.odd_word}.\n\n"
        "End on a cliffhanger. Don't name any player, don't name either word, and don't say who "
        "won. I'll reveal that right after you. Plain spoken text only, no lists or stage "
        "directions."
    )
    try:
        response = client.messages.create(
            model=MODEL,
            max_tokens=4096,
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.APIError as error:
        log.warning("Reveal story failed: %s", error)
        return fallback_story(result)
    text = " ".join(b.text for b in response.content if b.type == "text").strip()
    pair = WordPair(result.category, result.common_word, result.odd_word)
    if response.stop_reason != "end_turn" or not text or not _safe(text, pair):
        return fallback_story(result)
    if _repeats_a_clue(text, result) or len(text.split()) > words * 1.5:
        log.info("Reveal story dropped: it repeated a clue or ran long")
        return fallback_story(result)
    return text


# ---- play again or leave ---------------------------------------------------


def play_again_prompt() -> str:
    return "Want to play again? Say \"play again\" or \"we're done\"."


def goodbye() -> str:
    return "That's a wrap! I'll text the group a recap. Thanks for playing, I'm heading out."


def back_to_menu(recap: bool = True) -> str:
    """Instead of a goodbye, when the menu comes next (CHE-77)."""
    return "That's a wrap! The recap's in your texts." if recap else "That's a wrap!"


def call_back(recap: bool = True) -> str:
    """Goodbye when another game wouldn't fit in the call, so a rematch is a new call."""
    texted = "The recap's in your texts. " if recap else ""
    return f"That's a wrap! {texted}Want a rematch? Just call me back. Thanks for playing!"


# ---- helpers ---------------------------------------------------------------


def _join(items: list[str], last: str = "and") -> str:
    """'Ana', 'Ana and Ben', 'Ana, Ben and Cy'."""
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} {last} {items[-1]}"
