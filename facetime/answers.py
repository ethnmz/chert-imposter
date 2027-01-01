"""Read short spoken answers deterministically. No model is involved.

Speech-to-text returns natural phrasing ("Yeah.", "Let's guess the impostor",
"I vote for Ana"). Each reader returns None when the answer is missing or
ambiguous, so the host asks again or falls back to text.
"""
import re

YES = {"yes", "yeah", "yep", "yup", "correct", "right", "sure", "affirmative"}
NO = {"no", "nope", "nah", "wrong", "incorrect"}


def words(text: str | None) -> list[str]:
    return re.findall(r"[a-z0-9']+", (text or "").casefold())


def confirmed(text: str | None) -> bool:
    """True only for a clear yes. 'Yes, no, wait' is not clear."""
    w = set(words(text))
    return bool(w & YES) and not w & NO and "not" not in w


def decision(text: str | None) -> str | None:
    """'continue', 'vote', or None when neither or both are asked for."""
    t = " ".join(words(text))
    more = bool(re.search(r"\b(another|again|continue|one more|keep going)\b", t))
    vote = bool(re.search(r"\b(guess|vote|impostor|imposter)\b", t))
    if more == vote:
        return None
    return "continue" if more else "vote"


# "Round or vote?" shouted out (CHE-49). Each phrase is one answer: "another round" and
# "let's vote" count once, "round, round!" twice. Several voices can land in one transcript.
_ROUND_SAID = re.compile(
    r"\b(?:another round|one more round|one more|another one|another|more rounds?|round|"
    r"keep going|continue|again)\b")
_VOTE_SAID = re.compile(r"\b(?:let'?s vote|let'?s guess|vote|voting|guess)\b")
_NOT_THAT = {"no", "not", "don't", "dont", "never", "stop", "enough"}


def count_decisions(text: str | None) -> tuple[int, int]:
    """(rounds, votes): how many times "another round" and "vote" were said in `text`.

    "No more rounds" and "don't vote" don't count, and neither does anything after "no"
    in the same phrase. Plain code: anyone's voice counts, since the call is one track.
    """
    said = " ".join(words((text or "").replace("\u2019", "'")))
    counts = [0, 0]
    for index, pattern in enumerate((_ROUND_SAID, _VOTE_SAID)):
        for match in pattern.finditer(said):
            before = said[:match.start()].split()[-2:]
            if not _NOT_THAT & set(before):
                counts[index] += 1
    return counts[0], counts[1]


# Asking outright. A "no" or "don't" nearby is about something else:
# "I don't know, let's vote". Only putting it off ("let's vote later") cancels it.
_ASK_VOTE = re.compile(r"\b(let'?s|let us|can we)( just| go)? vote\b(?!.*\b(later|after|when|once)\b)")
# These can be turned down ("I'm not ready to vote") or put off ("before we
# start voting"), so the words before them matter.
_MAYBE_VOTE = re.compile(
    r"\b(ready to|time to|start the|start|call the|go to the|we can|we should|should we) vot(e|ing)\b")
_NOT_YET = {"not", "no", "never", "don't", "dont", "isn't", "aren't", "can't", "shouldn't",
            "before", "until", "till", "when", "if", "once", "after"}
_VOTE_FILLER = {"okay", "ok", "alright", "so", "now", "please", "guys", "everyone", "yeah", "yes"}


def calls_vote(text: str | None) -> bool:
    """True when someone in the discussion asks to start the vote: "Let's vote",
    "Okay, ready to vote", or just "Vote". "I'm not ready to vote" is not.

    Each sentence is read on its own, so "No way! Let's vote." counts.
    """
    for sentence in re.split(r"[.!?;]+", (text or "").replace("\u2019", "'")):
        w = words(sentence)
        t = " ".join(w)
        if _ASK_VOTE.search(t) or [x for x in w if x not in _VOTE_FILLER] in (["vote"], ["voting"]):
            return True
        maybe = _MAYBE_VOTE.search(t)
        if maybe and not _NOT_YET & set(t[:maybe.start()].split()[-5:]):
            return True
    return False


def _sound(word: str) -> str:
    """Spelling-tolerant key: speech-to-text writes Ana or Anna, Jon or Jonn."""
    return re.sub(r"(.)\1+", r"\1", word)


def roster_name(text: str | None, roster: list[str]) -> str | None:
    """The one roster name spoken in the answer, or None if zero or several.

    Like the game (docs/RULES.md), names match ignoring case and spaces
    ("maryjane" is "Mary Jane"), and also doubled letters (Ana or Anna).
    """
    tokens = words(text)
    spoken = {_sound("".join(tokens[i:j]))
              for i in range(len(tokens)) for j in range(i + 1, min(i + 4, len(tokens) + 1))}
    hits = {name for name in roster if _sound("".join(words(name))) in spoken}
    return hits.pop() if len(hits) == 1 else None


_NAME_LEAD = re.compile(
    r"(?i)^(?:(?:hi|hey|hello|um|uh|so|okay|ok)\s+)*"
    r"(?:my name is|my name's|i am|i'm|im|it's|its|this is|call me|it is)\s+")


def spoken_name(text: str | None) -> str | None:
    """'Hey, I'm Ana.' -> 'Ana'. One or two words, else None."""
    # Keep the transcript's casing ("DJ"), but capitalize all-lowercase words.
    t = _NAME_LEAD.sub("", " ".join(re.findall(r"[A-Za-z0-9']+", text or "")))
    parts = t.split()
    if not parts or len(parts) > 2 or not all(p.replace("'", "").isalpha() for p in parts):
        return None
    return " ".join(p.capitalize() if p.islower() else p for p in parts)


_NUMBERS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
            "eight": 8, "nine": 9, "ten": 10}


def player_count(text: str | None) -> int | None:
    """'There are four of us' -> 4. None if no number or more than one."""
    found = {int(w) if w.isdigit() else _NUMBERS[w]
             for w in words(text) if w.isdigit() or w in _NUMBERS}
    return found.pop() if len(found) == 1 else None


def play_again(text: str | None) -> bool:
    """True for 'play again' / 'yes'; False for "we're done", 'no' or anything unclear."""
    w = set(words(text))
    stop = {"done", "no", "nope", "stop", "finished", "enough", "bye"}
    return bool(w & ({"again", "another"} | YES)) and not w & stop
