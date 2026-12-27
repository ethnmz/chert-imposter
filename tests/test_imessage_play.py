"""Tests for the game's iMessage side (CHE-18). No network: the messenger is faked."""

import asyncio
import json
import random

import pytest

from app.session import GameSession
from game import Choice, Game, GameError, Outcome, Phase, Result, WordPair
from imessage import play
from imessage.client import ChertError, Inbound
from imessage.play import (
    MAX_QUOTE,
    deal_words,
    deal_words_or_remove,
    handle_text,
    CONFIRMED_REPLY,
    LEFT_REPLY,
    is_leave,
    load_roster,
    parse_choice,
    parse_vote,
    poll_once,
    recap_text,
    send_recap,
    word_text,
)

PAIR = WordPair(category="Candy", common="Sour Patch Kids", odd="Swedish Fish")
PHONES = {
    "Ana": "+15551230001",
    "Ben": "+15551230002",
    "Cy": "+15551230003",
    "Di": "+15551230004",
}


class FakeMessenger:
    def __init__(self) -> None:
        self.private: list[tuple[str, str]] = []
        self.group: list[tuple[list[str], str]] = []
        self.inbox: list[Inbound] = []
        self.refuse_private: dict[str, ChertError] = {}
        self.refuse_group: ChertError | None = None

    async def send_private(self, phone: str, text: str) -> None:
        if phone in self.refuse_private:
            raise self.refuse_private[phone]
        self.private.append((phone, text))

    async def send_group(self, phones: list[str], text: str) -> None:
        if self.refuse_group:
            raise self.refuse_group
        self.group.append((phones, text))

    async def new_inbound(self) -> list[Inbound]:
        texts, self.inbox = self.inbox, []
        return texts


def run(coroutine):
    return asyncio.run(coroutine)


def do(session: GameSession, action) -> None:
    run(session.run(action))


def last4(name: str) -> str:
    return PHONES[name][-4:]


def new_session(phase: Phase = Phase.WORDS) -> GameSession:
    """A four-player game, moved forward to the phase asked for."""
    session = GameSession(Game(random.Random(7)))
    for name, phone in PHONES.items():
        run(session.join(name, phone))
    game = session.game
    game.start_game(PAIR)
    if phase is Phase.WORDS:
        return session
    game.close_confirmations()
    if phase is Phase.CLUES:
        return session
    for name in list(game.order):
        game.record_clue(name, f"{name}'s clue")
    game.end_interrogation()
    if phase is Phase.DECISION:
        return session
    game.close_decision()
    if phase is Phase.DISCUSSION:
        return session
    game.end_discussion()
    if phase is Phase.VOTING:
        return session
    for name in game.players:
        target = game.impostor if name != game.impostor else next(p for p in game.players if p != name)
        game.record_vote(name, target)
    assert game.phase is Phase.REVEAL
    return session


# ---- secret words --------------------------------------------------------------


def test_every_player_gets_a_word_in_the_same_format():
    session, messenger = new_session(), FakeMessenger()

    failed = run(deal_words(session, messenger))

    assert failed == []
    assert [phone for phone, _ in messenger.private] == list(PHONES.values())
    words = {}
    for name, (_, text) in zip(PHONES, messenger.private):
        lines = text.split("\n")
        assert lines[0] == "Impostor, game 1"
        assert lines[1] == "Category: Candy"
        assert lines[2].startswith("Your word: ")
        assert lines[3] == "Keep it secret. Reply OK when you have it."
        assert "impostor" not in "\n".join(lines[1:]).lower()
        words[name] = lines[2].removeprefix("Your word: ")
    impostor = session.game.impostor
    assert words[impostor] == PAIR.odd
    assert {word for name, word in words.items() if name != impostor} == {PAIR.common}


def test_a_refused_text_is_reported_and_the_others_still_go_out():
    session, messenger = new_session(), FakeMessenger()
    messenger.refuse_private[PHONES["Ben"]] = ChertError(403, "recipient_not_verified", "Not joined.")

    failed = run(deal_words(session, messenger))

    assert failed == ["Ben"]
    assert len(messenger.private) == 3


def test_a_player_without_a_phone_is_reported():
    session, messenger = new_session(), FakeMessenger()
    del session.phones["Cy"]

    assert run(deal_words(session, messenger)) == ["Cy"]


def test_a_failed_word_text_does_not_log_the_word(caplog):
    session, messenger = new_session(), FakeMessenger()
    messenger.refuse_private[PHONES["Ben"]] = ChertError(403, "recipient_not_verified", "Not joined.")

    run(deal_words(session, messenger))

    assert PAIR.common not in caplog.text and PAIR.odd not in caplog.text


def test_words_cannot_be_dealt_before_a_game_starts():
    session = GameSession()
    run(session.join("Ana", PHONES["Ana"]))

    with pytest.raises(GameError):
        run(deal_words(session, FakeMessenger()))


# ---- incoming texts ------------------------------------------------------------


def test_any_reply_confirms_the_word():
    session = new_session()

    reply = run(handle_text(session, last4("Ana"), "ok"))

    assert reply == CONFIRMED_REPLY
    assert session.game.confirmed == {"Ana"}


def test_the_last_confirmation_starts_the_clues():
    session = new_session()

    for name in PHONES:
        run(handle_text(session, last4(name), "👍"))

    assert session.game.phase is Phase.CLUES


def test_a_text_from_an_unknown_number_is_ignored():
    session = new_session()

    assert run(handle_text(session, "9999", "ok")) is None
    assert session.game.confirmed == set()


def test_the_current_speaker_can_text_their_clue():
    session = new_session(Phase.CLUES)
    speaker = session.game.current_speaker

    reply = run(handle_text(session, last4(speaker), "  chewy  "))

    assert reply == "Clue received."
    assert session.game.clues == [{"round": 1, "player": speaker, "text": "chewy", "source": "text"}]


def test_a_clue_from_someone_else_is_turned_away():
    session = new_session(Phase.CLUES)
    speaker = session.game.current_speaker
    other = next(name for name in PHONES if name != speaker)

    reply = run(handle_text(session, last4(other), "chewy"))

    assert reply == f"It's {speaker}'s turn. Send your clue when it's yours."
    assert session.game.clues == []


@pytest.mark.parametrize("late", ["ok", "OK!", "Got it.", "👍", ""])
def test_a_late_confirmation_is_not_taken_as_a_clue(late):
    session = new_session(Phase.CLUES)

    reply = run(handle_text(session, last4(session.game.current_speaker), late))

    assert reply is None
    assert session.game.clues == []


@pytest.mark.parametrize(
    ("text", "choice"),
    [
        ("Another round", Choice.CONTINUE),
        ("ROUND", Choice.CONTINUE),
        ("let's go again", Choice.CONTINUE),
        ("Guess the Impostor", Choice.VOTE),
        ("vote", Choice.VOTE),
        ("vote for another round", None),
        ("hmm", None),
        ("", None),
    ],
)
def test_parse_choice(text, choice):
    assert parse_choice(text) == choice


def test_a_texted_decision_is_counted():
    session = new_session(Phase.DECISION)

    reply = run(handle_text(session, last4("Ana"), "another round"))

    assert reply == "Counted."
    assert session.game.decisions == {"Ana": Choice.CONTINUE}


def test_an_unclear_decision_gets_instructions():
    session = new_session(Phase.DECISION)

    reply = run(handle_text(session, last4("Ana"), "idk"))

    assert reply == "Reply ROUND for another round, or VOTE to guess the Impostor."
    assert session.game.decisions == {}


@pytest.mark.parametrize(
    ("text", "target"),
    [
        ("Ben", "Ben"),
        ("i vote for ben!", "Ben"),
        ("it's Di, obviously", "Di"),
        ("Ana", None),  # yourself
        ("Ben or Cy", None),
        ("Benny", None),
        ("nobody", None),
    ],
)
def test_parse_vote(text, target):
    assert parse_vote(text, list(PHONES), voter="Ana") == target


def test_a_texted_vote_is_recorded():
    session = new_session(Phase.VOTING)

    reply = run(handle_text(session, last4("Ana"), "I think it's Ben"))

    assert reply == "Vote received."
    assert session.game.votes == {"Ana": "Ben"}


def test_an_unclear_vote_lists_the_other_players():
    session = new_session(Phase.VOTING)

    reply = run(handle_text(session, last4("Ana"), "no idea"))

    assert reply == "Reply with one name: Ben, Cy, Di."
    assert session.game.votes == {}


def test_a_text_after_the_reveal_changes_nothing():
    session = new_session(Phase.REVEAL)
    before = session.game.to_dict()

    assert run(handle_text(session, last4("Ana"), "Ben")) is None
    assert session.game.to_dict() == before


def test_a_player_who_joined_mid_game_is_told_to_wait():
    session = new_session(Phase.CLUES)
    run(session.join("Eve", "+15551230005"))

    assert run(handle_text(session, "0005", "chewy")) == "You're in from the next game."
    assert session.game.clues == []


def test_poll_once_applies_each_text_and_replies_to_the_sender():
    session, messenger = new_session(), FakeMessenger()
    messenger.inbox = [
        Inbound("m1", last4("Ana"), "ok", "2026-12-17T01:00:01Z"),
        Inbound("m2", "9999", "who is this", "2026-12-17T01:00:02Z"),
        Inbound("m3", last4("Ben"), "got it", "2026-12-17T01:00:03Z"),
    ]

    count = run(poll_once(session, messenger))

    assert count == 3
    assert session.game.confirmed == {"Ana", "Ben"}
    assert messenger.private == [
        (PHONES["Ana"], CONFIRMED_REPLY),
        (PHONES["Ben"], CONFIRMED_REPLY),
    ]


def test_a_reply_that_fails_does_not_stop_the_other_texts():
    session, messenger = new_session(), FakeMessenger()
    messenger.refuse_private[PHONES["Ana"]] = ChertError(429, "rate_limited", "Slow down.")
    messenger.inbox = [
        Inbound("m1", last4("Ana"), "ok", "2026-12-17T01:00:01Z"),
        Inbound("m2", last4("Ben"), "ok", "2026-12-17T01:00:02Z"),
    ]

    run(poll_once(session, messenger))

    assert session.game.confirmed == {"Ana", "Ben"}
    assert [phone for phone, _ in messenger.private] == [PHONES["Ben"]]


# ---- leaving by text (CHE-22) ---------------------------------------------------


@pytest.mark.parametrize("text", ["LEAVE GAME", "leave game", "  Leave   game. ", "Leave game!\n"])
def test_leave_game_is_recognized(text):
    assert is_leave(text)


@pytest.mark.parametrize("text", ["leave", "game", "I had to leave", "don't leave game", "leave game now", ""])
def test_other_texts_are_not_a_leave(text):
    assert not is_leave(text)


def test_leave_on_its_own_is_still_a_clue():
    session = new_session(Phase.CLUES)
    speaker = session.game.current_speaker

    assert run(handle_text(session, last4(speaker), "leave")) == "Clue received."
    assert speaker in session.game.players


@pytest.mark.parametrize(
    "phase", [Phase.WORDS, Phase.CLUES, Phase.DECISION, Phase.VOTING, Phase.REVEAL]
)
def test_a_player_can_leave_in_any_phase(phase):
    session = new_session(phase)
    leaver = next(p for p in session.game.players if p != session.game.impostor)

    assert run(handle_text(session, last4(leaver), "LEAVE GAME")) == LEFT_REPLY

    assert leaver not in session.game.players
    assert session.phone_of(leaver) is None
    assert session.game.phase is phase


def test_the_current_speaker_leaving_passes_the_turn():
    session = new_session(Phase.CLUES)
    game = session.game
    while game.current_speaker == game.impostor:
        game.record_clue(game.current_speaker, "soft")
    speaker = game.current_speaker

    run(handle_text(session, last4(speaker), "leave game"))

    assert game.phase is Phase.CLUES and game.current_speaker != speaker


def test_the_impostor_leaving_ends_the_game():
    session = new_session(Phase.CLUES)

    run(handle_text(session, last4(session.game.impostor), "leave game"))

    assert session.game.result.outcome is Outcome.IMPOSTOR_LEFT


def test_leaving_with_three_players_ends_the_game():
    session = new_session(Phase.CLUES)
    others = [p for p in session.game.players if p != session.game.impostor]

    run(handle_text(session, last4(others[0]), "leave game"))
    run(handle_text(session, last4(others[1]), "leave game"))

    assert session.game.result.outcome is Outcome.NOT_ENOUGH_PLAYERS


def test_a_player_waiting_for_the_next_game_can_leave():
    session = new_session(Phase.CLUES)
    run(session.join("Eve", "+15551230005"))

    assert run(handle_text(session, "0005", "leave game")) == LEFT_REPLY
    assert session.game.waiting == []


def test_leave_game_from_an_unknown_number_is_ignored():
    session = new_session(Phase.CLUES)

    assert run(handle_text(session, "9999", "LEAVE GAME")) is None
    assert session.game.players == list(PHONES)


def test_someone_who_leaves_gets_a_goodbye_then_no_recap():
    session, messenger = new_session(Phase.REVEAL), FakeMessenger()
    messenger.inbox = [
        Inbound("m1", last4("Ana"), "LEAVE GAME", "2026-12-20T01:00:01Z"),
        Inbound("m2", last4("Ana"), "hello?", "2026-12-20T01:00:02Z"),
    ]

    run(poll_once(session, messenger))
    run(send_recap(session, messenger))

    assert messenger.private == [(PHONES["Ana"], LEFT_REPLY)]
    [(phones, _)] = messenger.group
    assert PHONES["Ana"] not in phones and len(phones) == 3


def test_leaving_while_the_words_go_out_does_not_break_the_deal():
    session = new_session()
    leaver = [p for p in session.game.players if p != session.game.impostor][-1]

    class LeavesMidDeal(FakeMessenger):
        async def send_private(self, phone: str, text: str) -> None:
            if session.phone_of(leaver):
                await handle_text(session, last4(leaver), "LEAVE GAME")
            await super().send_private(phone, text)

    sitting_out = run(deal_words_or_remove(session, LeavesMidDeal()))

    assert sitting_out == []  # they left, so the host must not say they'll play the next one
    assert leaver not in session.game.players + session.game.waiting
    assert session.game.phase is Phase.WORDS


# ---- recap ---------------------------------------------------------------------


def test_the_recap_names_the_impostor_words_clues_votes_and_scores():
    session = new_session(Phase.REVEAL)
    result = session.game.result
    impostor = result.impostor

    lines = recap_text(result).split("\n")

    assert lines[0] == "Impostor, game 1 recap"
    assert lines[1] == f"The group wins! {impostor} was the Impostor and got caught."
    assert lines[2] == "Words: Sour Patch Kids (everyone else) and Swedish Fish (the Impostor)."
    assert lines[3].startswith("Round 1 clues: ")
    assert all(f"{name}: {name}'s clue" in lines[3] for name in PHONES)
    assert lines[4].startswith("Votes: ") and lines[4].count("→") == 4
    assert lines[5] == f"Highlight: 3 of 4 votes went to {impostor}."
    assert lines[6].startswith("Scoreboard: ")
    assert lines[6].endswith(f"{impostor} 0")


def test_the_recap_shows_a_skipped_clue_and_an_impostor_win():
    session = new_session(Phase.CLUES)
    game = session.game
    impostor = game.impostor
    for index, name in enumerate(list(game.order)):
        game.skip_clue(name) if index == 0 else game.record_clue(name, "soft")
    game.end_interrogation()
    game.close_decision()
    game.end_discussion()
    game.close_voting()

    text = recap_text(game.result)

    assert f"The Impostor wins! It was {impostor}. Nobody voted." in text
    assert f"{game.order[0]}: (no clue)" in text
    assert "Votes:" not in text
    same = game.order[1:]
    assert f"Highlight: {same[0]}, {same[1]} and {same[2]} gave the same clue: “soft”." in text
    assert text.split("\n")[-1].startswith(f"Scoreboard: {impostor} 1")


def a_result(**changes) -> Result:
    """A finished game where Cy, the Impostor, was caught."""
    fields = dict(
        game_number=1, outcome=Outcome.CREW_WINS, impostor="Cy", category="Candy",
        common_word="Sour Patch Kids", odd_word="Swedish Fish", rounds=1,
        votes={"Ana": "Cy", "Ben": "Cy", "Cy": "Ana"}, accused=["Cy"],
        clues=[{"round": 1, "player": p, "text": t, "source": "voice"}
               for p, t in (("Ana", "Sour"), ("Ben", "Chewy"), ("Cy", "Red"))],
        interrogations=[], scores={"Ana": 1, "Ben": 1, "Cy": 0},
    )
    return Result(**{**fields, **changes})


def test_the_recap_names_everyone_in_a_tie():
    text = recap_text(a_result(
        outcome=Outcome.IMPOSTOR_WINS, accused=["Ana", "Ben", "Cy"],
        votes={"Ana": "Ben", "Ben": "Cy", "Cy": "Ana"},
    ))
    assert "The Impostor wins! It was Cy. The vote was a tie between Ana, Ben and Cy." in text


def test_the_recap_says_who_was_wrongly_accused():
    text = recap_text(a_result(
        outcome=Outcome.IMPOSTOR_WINS, accused=["Ana"],
        votes={"Ana": "Ben", "Ben": "Ana", "Cy": "Ana"},
    ))
    assert "It was Cy. Most votes went to Ana." in text
    assert "Highlight: Nobody voted for Cy." in text


def test_the_same_clue_twice_is_a_highlight_ignoring_case_and_punctuation():
    clues = [{"round": 1, "player": p, "text": t, "source": "voice"}
             for p, t in (("Ana", "Sour."), ("Ben", "sour"), ("Cy", "Red"))]
    assert "Ana and Ben gave the same clue: “Sour”." in recap_text(a_result(clues=clues))


def test_one_player_repeating_their_own_clue_is_not_a_highlight():
    clues = [{"round": n, "player": "Ana", "text": "Sour", "source": "voice"} for n in (1, 2)]
    assert "same clue" not in recap_text(a_result(rounds=2, clues=clues))


def test_the_impostors_explanation_is_quoted_first():
    asked = [{"round": 1, "player": p, "question": "Why?", "answer": a}
             for p, a in (("Ana", "It makes my face pucker"), ("Cy", "It's  the color."))]
    text = recap_text(a_result(interrogations=asked))
    assert "Cy explained: “It's the color”." in text and "pucker" not in text


def test_an_unanswered_question_is_not_quoted():
    asked = [{"round": 1, "player": "Cy", "question": "Why?", "answer": ""}]
    assert "explained" not in recap_text(a_result(interrogations=asked))


def test_a_long_explanation_is_cut_at_a_word():
    asked = [{"round": 1, "player": "Cy", "question": "Why?", "answer": "candy " * 40}]
    quote = recap_text(a_result(interrogations=asked)).split("“")[1].split("”")[0]
    assert len(quote) <= MAX_QUOTE + 1 and quote.endswith("candy…")


def test_the_scoreboard_counts_the_games_in_this_call():
    text = recap_text(a_result(game_number=3, scores={"cy": 2, "Ben": 2, "Ana": 3}))
    assert text.split("\n")[-1] == "Scoreboard after 3 games: Ana 3, Ben 2, cy 2"


def test_the_scoreboard_before_anyone_scores():
    text = recap_text(a_result(outcome=Outcome.IMPOSTOR_LEFT, votes={}, accused=[],
                               scores={"Ana": 0, "Ben": 0, "Cy": 0}))
    assert text.split("\n")[-1] == "Scoreboard: no points yet."


def test_the_recap_when_the_impostor_leaves():
    session = new_session(Phase.CLUES)
    impostor = session.game.impostor
    run(session.leave(impostor))

    assert session.game.result.outcome is Outcome.IMPOSTOR_LEFT
    assert f"{impostor} was the Impostor and left the call. No points." in recap_text(
        session.game.result
    )


def test_the_recap_goes_to_one_group_chat():
    session, messenger = new_session(Phase.REVEAL), FakeMessenger()

    how = run(send_recap(session, messenger))

    assert how == "group"
    assert messenger.private == []
    phones, text = messenger.group[0]
    assert phones == sorted(PHONES.values())
    assert text == recap_text(session.game.result)


def test_a_refused_group_text_falls_back_to_private_texts():
    session, messenger = new_session(Phase.REVEAL), FakeMessenger()
    messenger.refuse_group = ChertError(409, "shared_groups_disabled", "Off.")

    how = run(send_recap(session, messenger))

    assert how == "private"
    assert [phone for phone, _ in messenger.private] == sorted(PHONES.values())


def test_an_uncertain_group_send_is_not_followed_by_more_texts():
    session, messenger = new_session(Phase.REVEAL), FakeMessenger()
    messenger.refuse_group = ChertError(502, "shared_group_outcome_unconfirmed", "Unknown.")

    how = run(send_recap(session, messenger))

    assert how == "none"
    assert messenger.private == []


def test_there_is_no_recap_before_the_reveal():
    with pytest.raises(GameError):
        run(send_recap(new_session(Phase.VOTING), FakeMessenger()))


# ---- roster --------------------------------------------------------------------


def test_load_roster_reads_names_and_phones(tmp_path):
    path = tmp_path / "players.json"
    path.write_text(json.dumps(PHONES))

    assert load_roster(path) == PHONES


@pytest.mark.parametrize("content", ['["+15551230001"]', '{"Ana": 5551230001}'])
def test_load_roster_rejects_the_wrong_shape(tmp_path, content):
    path = tmp_path / "players.json"
    path.write_text(content)

    with pytest.raises(ValueError):
        load_roster(path)


def test_word_text_is_the_same_shape_for_both_words():
    common, odd = word_text(2, "Candy", PAIR.common), word_text(2, "Candy", PAIR.odd)

    assert common.replace(PAIR.common, "X") == odd.replace(PAIR.odd, "X")


@pytest.mark.parametrize("text", ["Mary Jane", "i vote maryjane", "MARY  JANE!"])
def test_a_vote_for_a_two_word_name_matches_however_it_is_spaced(text):
    assert parse_vote(text, ["Ana", "Mary Jane", "Ben"], voter="Ana") == "Mary Jane"


# ---- a word text that can't be delivered ---------------------------------------


def test_a_player_who_cannot_be_texted_is_removed_from_the_game():
    session, messenger = new_session(), FakeMessenger()
    out = next(name for name in PHONES if name != session.game.impostor)
    messenger.refuse_private[PHONES[out]] = ChertError(403, "recipient_not_verified", "Not joined.")

    removed = run(deal_words_or_remove(session, messenger))

    assert removed == [out]
    assert out not in session.game.players
    assert session.game.waiting == [out]
    assert session.phone_of(out) == PHONES[out]
    assert session.game.phase is Phase.WORDS
    assert len(messenger.private) == 3


def test_a_player_who_sat_out_is_dealt_in_at_the_next_game():
    session, messenger = new_session(), FakeMessenger()
    out = next(name for name in PHONES if name != session.game.impostor)
    messenger.refuse_private[PHONES[out]] = ChertError(502, "upstream_error", "Try again.")
    run(deal_words_or_remove(session, messenger))
    assert run(handle_text(session, PHONES[out][-4:], "ok")) == "You're in from the next game."

    game = session.game
    game.close_confirmations()
    while game.current_speaker:
        game.skip_clue(game.current_speaker)
    game.end_interrogation()
    game.close_decision()
    game.end_discussion()
    game.close_voting()
    game.start_game(PAIR)
    messenger.refuse_private.clear()

    assert run(deal_words_or_remove(session, messenger)) == []
    assert out in game.players


def test_nobody_is_removed_when_every_text_goes_out():
    session, messenger = new_session(), FakeMessenger()

    assert run(deal_words_or_remove(session, messenger)) == []
    assert len(session.game.players) == 4


def test_removing_the_impostor_ends_the_game_with_no_points():
    session, messenger = new_session(), FakeMessenger()
    impostor = session.game.impostor
    messenger.refuse_private[PHONES[impostor]] = ChertError(403, "recipient_not_verified", "Not joined.")

    removed = run(deal_words_or_remove(session, messenger))

    assert removed == [impostor]
    assert session.game.phase is Phase.REVEAL
    assert session.game.result.outcome is Outcome.IMPOSTOR_LEFT
    assert set(session.game.result.scores.values()) == {0}
    assert impostor in session.game.players  # back in for the next game


def test_removing_too_many_players_ends_the_game():
    session, messenger = new_session(), FakeMessenger()
    crew = [name for name in PHONES if name != session.game.impostor]
    for name in crew[:2]:
        messenger.refuse_private[PHONES[name]] = ChertError(403, "recipient_not_verified", "Not joined.")

    removed = run(deal_words_or_remove(session, messenger))

    assert removed == crew[:2]
    assert session.game.result.outcome is Outcome.NOT_ENOUGH_PLAYERS


# ---- check-in by text ----------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("Ana", "Ana"),
        ("  ana. ", "Ana"),
        ("I'm Ana", "Ana"),
        ("my name is mary jo!", "Mary Jo"),
        ("it's DJ", "DJ"),
        ("McKay", "McKay"),
    ],
)
def test_a_name_is_read_from_a_check_in_text(text, name):
    assert play.texted_name(text) == name


@pytest.mark.parametrize(
    "text",
    ["", "ok", "join ABC123", "JOIN", "leave game", "12345", "👍",
     "hello there how are you", "a" * 21],
)
def test_texts_that_are_not_a_name(text):
    assert play.texted_name(text) is None


def lobby_session() -> GameSession:
    return GameSession(Game(random.Random(7)))


def test_players_join_by_texting_their_name_before_the_first_game():
    session, messenger = lobby_session(), FakeMessenger()
    messenger.inbox = [
        Inbound("m1", last4("Ana"), "Annie", "2026-12-20T01:00:01Z"),
        Inbound("m2", last4("Ben"), "i'm ben", "2026-12-20T01:00:02Z"),
        Inbound("m3", "9999", "Mallory", "2026-12-20T01:00:03Z"),
    ]

    run(poll_once(session, messenger, PHONES))

    assert session.game.players == ["Annie", "Ben"]  # the texted name wins over the file's
    assert session.phone_of("Annie") == PHONES["Ana"]
    assert messenger.private == [
        (PHONES["Ana"], "You're in, Annie. Head back to the call."),
        (PHONES["Ben"], "You're in, Ben. Head back to the call."),
    ]


def test_an_unclear_check_in_text_gets_instructions():
    session, messenger = lobby_session(), FakeMessenger()
    messenger.inbox = [Inbound("m1", last4("Ana"), "join ABC123", "2026-12-20T01:00:01Z")]

    run(poll_once(session, messenger, PHONES))

    assert session.game.players == []
    assert messenger.private == [(PHONES["Ana"], play.NAME_HELP)]


def test_a_name_already_taken_is_turned_away_and_can_be_retried():
    session, messenger = lobby_session(), FakeMessenger()
    messenger.inbox = [
        Inbound("m1", last4("Ana"), "Sam", "2026-12-20T01:00:01Z"),
        Inbound("m2", last4("Ben"), "sam", "2026-12-20T01:00:02Z"),
        Inbound("m3", last4("Ben"), "Sam B", "2026-12-20T01:00:03Z"),
    ]

    run(poll_once(session, messenger, PHONES))

    assert session.game.players == ["Sam", "Sam B"]
    assert "different name" in messenger.private[1][1]


def test_nobody_joins_by_text_once_a_game_is_running():
    session, messenger = new_session(Phase.CLUES), FakeMessenger()
    run(session.leave("Di"))
    messenger.inbox = [Inbound("m1", last4("Di"), "Di", "2026-12-20T01:00:01Z")]

    run(poll_once(session, messenger, PHONES))

    assert "Di" not in session.game.players
    assert messenger.private == []


def test_two_listed_phones_with_the_same_last_four_cannot_check_in():
    roster = {"Ana": "+15551230001", "Twin": "+15559990001"}
    assert play.roster_phone(roster, "0001") is None
    assert play.roster_phone(roster, "01") is None
    assert play.roster_phone({"Ana": "+15551230001"}, "0001") == "+15551230001"


# ---- calling the vote during discussion (CHE-26) ----------------------------


@pytest.mark.parametrize("text", ["VOTE", "vote", " Vote! ", "let's vote", "Let\u2019s vote.", "vote now"])
def test_texting_vote_during_discussion_starts_the_vote(text):
    session = new_session(Phase.DISCUSSION)
    reply = run(handle_text(session, last4("Ana"), text))
    assert session.game.phase is Phase.VOTING
    assert reply.startswith("Vote called")


@pytest.mark.parametrize("text", ["I think Ben is the impostor", "don't vote yet", "vote Ben", "Ben"])
def test_other_texts_during_discussion_do_not_start_the_vote(text):
    session = new_session(Phase.DISCUSSION)
    reply = run(handle_text(session, last4("Ana"), text))
    assert session.game.phase is Phase.DISCUSSION
    assert reply == "Text VOTE when you're ready to vote."


def test_a_stranger_cannot_call_the_vote():
    session = new_session(Phase.DISCUSSION)
    assert run(handle_text(session, "9999", "VOTE")) is None
    assert session.game.phase is Phase.DISCUSSION


def test_a_late_vote_text_after_the_cap_is_read_as_a_ballot_not_a_trigger():
    session = new_session(Phase.VOTING)
    reply = run(handle_text(session, last4("Ana"), "VOTE"))
    assert session.game.phase is Phase.VOTING and "Ana" not in session.game.votes
    assert reply.startswith("Reply with one name")
