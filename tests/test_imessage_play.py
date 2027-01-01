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
    ACK,
    deal_words,
    deal_words_or_remove,
    handle_text,
    LEFT_REPLY,
    is_leave,
    load_roster,
    parse_choice,
    parse_number,
    parse_vote,
    poll_once,
    recap_text,
    send_ballots,
    send_recap,
    vote_text,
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
        self.cards: list[tuple[str, bytes | None]] = []
        self.reactions: list[str] = []
        self.refuse_reactions: ChertError | None = None

    async def send_private(self, phone: str, text: str) -> None:
        if phone in self.refuse_private:
            raise self.refuse_private[phone]
        self.private.append((phone, text))

    async def send_card(self, phone: str, picture: bytes | None, text: str) -> None:
        """`private` keeps the card's text, so a test can read what the player was told."""
        await self.send_private(phone, text)
        self.cards.append((phone, picture))

    async def react(self, message_id: str, reaction: str = "like") -> None:
        if self.refuse_reactions:
            raise self.refuse_reactions
        self.reactions.append(message_id)

    async def send_group(self, phones: list[str], text: str) -> None:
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
    game.hear_decision(Choice.VOTE)  # guess: a tie or silence means another round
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
    game = session.game
    for name, (_, text) in zip(PHONES, messenger.private):
        word = game.word_for(name)
        assert text == word_text(1, "Candy", word)
        assert text.split("\n")[2] == f"👉 {word}"
        assert "impostor" not in text.lower() and "LEAVE GAME" in text
    pictures = {}
    for name, (phone, picture) in zip(PHONES, messenger.cards):
        assert phone == PHONES[name] and picture.startswith(b"\xff\xd8")  # a JPEG
        pictures.setdefault(game.word_for(name), set()).add(picture)
    assert len(pictures) == 2 and all(len(same) == 1 for same in pictures.values())


@pytest.mark.parametrize("on_tile, name", [(None, "Mellow"), ("egg", "Professor Egg"), ("?", "Mellow")])
def test_every_card_has_whoever_is_on_the_tile(on_tile, name, monkeypatch):
    seen = []
    for kind in ("prompt_card", "choice_card", "result_card"):
        monkeypatch.setattr(play.cards, kind,
                            lambda *_, who, kind=kind, **__: seen.append((kind, who.name)) or b"card")
    for phase, send in ((Phase.WORDS, deal_words), (Phase.VOTING, send_ballots),
                        (Phase.REVEAL, send_recap)):
        session = new_session(phase)
        session.mascot = on_tile
        run(send(session, FakeMessenger()))
    assert set(seen) == {("prompt_card", name), ("choice_card", name), ("result_card", name)}


def test_if_one_word_cannot_be_drawn_everyone_gets_text(monkeypatch):
    """Otherwise the only player with a plain text would know they're the odd one out."""
    session, messenger = new_session(), FakeMessenger()
    draw = play.cards.prompt_card

    def fussy(label, text, **options):
        if text == PAIR.odd:
            raise play.cards.CannotDraw("no")
        return draw(label, text, **options)
    monkeypatch.setattr(play.cards, "prompt_card", fussy)

    assert run(deal_words(session, messenger)) == []
    assert [picture for _, picture in messenger.cards] == [None] * 4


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


def test_a_reply_to_the_word_text_is_not_needed_and_changes_nothing():
    session = new_session()
    before = session.game.to_dict()

    for name in PHONES:
        assert run(handle_text(session, last4(name), "ok")) is None

    assert session.game.to_dict() == before


def test_a_text_from_an_unknown_number_is_ignored():
    session = new_session()

    assert run(handle_text(session, "9999", "ok")) is None
    assert session.game.confirmed == set()


def test_the_current_speaker_can_text_their_clue():
    session = new_session(Phase.CLUES)
    speaker = session.game.current_speaker

    reply = run(handle_text(session, last4(speaker), "  chewy  "))

    assert reply == ACK
    assert session.game.clues == [{"round": 1, "player": speaker, "text": "chewy", "source": "text"}]


def test_a_clue_from_someone_else_is_turned_away():
    session = new_session(Phase.CLUES)
    speaker = session.game.current_speaker
    other = next(name for name in PHONES if name != speaker)

    reply = run(handle_text(session, last4(other), "chewy"))

    assert reply == f"It's {speaker}'s turn.\nSend your clue when it's yours."
    assert session.game.clues == []


@pytest.mark.parametrize("late", ["ok", "OK!", "Got it.", "👍", "Thanks!", ""])
def test_an_ok_to_the_word_text_is_not_taken_as_a_clue(late):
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

    assert reply == ACK
    assert session.game.decisions == {"Ana": Choice.CONTINUE}


def test_an_unclear_decision_gets_instructions():
    session = new_session(Phase.DECISION)

    reply = run(handle_text(session, last4("Ana"), "idk"))

    assert reply == "Reply with one word:\n\nROUND for another round\nVOTE to guess the Impostor"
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

    assert reply == ACK
    assert session.game.votes == {"Ana": "Ben"}


def test_an_unclear_vote_lists_the_other_players():
    session = new_session(Phase.VOTING)

    reply = run(handle_text(session, last4("Ana"), "no idea"))

    assert reply == vote_text([(2, "Ben"), (3, "Cy"), (4, "Di")])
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
    session, messenger = new_session(Phase.VOTING), FakeMessenger()
    messenger.inbox = [
        Inbound("m1", last4("Ana"), "Cy", "2026-12-17T01:00:01Z"),
        Inbound("m2", "9999", "who is this", "2026-12-17T01:00:02Z"),
        Inbound("m3", last4("Ben"), "Cy", "2026-12-17T01:00:03Z"),
    ]

    count = run(poll_once(session, messenger))

    assert count == 3
    assert session.game.votes == {"Ana": "Cy", "Ben": "Cy"}
    assert messenger.reactions == ["m1", "m3"]  # a thumbs up on each vote, no new texts
    assert messenger.private == []


def test_a_thumbs_up_that_fails_is_sent_as_a_text():
    session, messenger = new_session(Phase.VOTING), FakeMessenger()
    messenger.refuse_reactions = ChertError(429, "rate_limited", "Slow down.")
    messenger.inbox = [Inbound("m1", last4("Ana"), "Cy", "2026-12-17T01:00:01Z")]

    run(poll_once(session, messenger))

    assert session.game.votes == {"Ana": "Cy"}
    assert messenger.private == [(PHONES["Ana"], ACK)]


def test_a_reply_that_fails_does_not_stop_the_other_texts():
    session, messenger = new_session(Phase.VOTING), FakeMessenger()
    messenger.refuse_reactions = ChertError(429, "rate_limited", "Slow down.")
    messenger.refuse_private[PHONES["Ana"]] = ChertError(429, "rate_limited", "Slow down.")
    messenger.inbox = [
        Inbound("m1", last4("Ana"), "Cy", "2026-12-17T01:00:01Z"),
        Inbound("m2", last4("Ben"), "Cy", "2026-12-17T01:00:02Z"),
    ]

    run(poll_once(session, messenger))

    assert session.game.votes == {"Ana": "Cy", "Ben": "Cy"}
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

    assert run(handle_text(session, last4(speaker), "leave")) == ACK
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

    assert messenger.private[0] == (PHONES["Ana"], LEFT_REPLY)
    phones = [phone for phone, _ in messenger.cards]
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


def test_the_recap_after_a_played_game():
    session = new_session(Phase.REVEAL)
    impostor = session.game.result.impostor

    lines = recap_text(session.game.result).split("\n")

    assert lines[:2] == ["🎉 The group wins!", f"{impostor} was the Impostor"]
    assert lines[3:5] == ["Everyone: Sour Patch Kids", "Impostor: Swedish Fish"]
    assert lines[-1] == f"4. {impostor}  0"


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


@pytest.mark.parametrize("outcome, headline", [
    (Outcome.CREW_WINS, ["🎉 The group wins!", "Cy was the Impostor"]),
    (Outcome.IMPOSTOR_WINS, ["🎉 The Impostor wins!", "It was Cy"]),
    (Outcome.IMPOSTOR_LEFT, ["👋 Game over", "Cy was the Impostor and left. No points."]),
    (Outcome.NOT_ENOUGH_PLAYERS,
     ["👋 Not enough players", "Cy was the Impostor. No points."]),
])
def test_the_recap_is_only_the_result_words_and_scores(outcome, headline):
    """Even when the game has clues, votes and answers, none of them are texted."""
    asked = [{"round": 1, "player": "Cy", "question": "Why?", "answer": "It's the color"}]
    text = recap_text(a_result(outcome=outcome, interrogations=asked))
    assert text.split("\n") == [
        *headline, "", "Everyone: Sour Patch Kids", "Impostor: Swedish Fish", "",
        "Scores", "🥇 Ana  1", "🥇 Ben  1", "🥉 Cy  0"]


@pytest.mark.parametrize("votes, accused", [
    ({"Ana": "Ben", "Ben": "Cy", "Cy": "Ana"}, ["Ana", "Ben", "Cy"]),  # a tie
    ({"Ana": "Ben", "Ben": "Ana", "Cy": "Ana"}, ["Ana"]),  # the wrong player
    ({}, []),  # nobody voted
])
def test_the_recap_leaves_out_how_the_impostor_got_away(votes, accused):
    text = recap_text(a_result(outcome=Outcome.IMPOSTOR_WINS, votes=votes, accused=accused))
    assert text.split("\n")[:2] == ["🎉 The Impostor wins!", "It was Cy"]


def test_the_scoreboard_counts_the_games_in_this_call():
    text = recap_text(a_result(game_number=3, scores={"cy": 2, "Ben": 2, "Ana": 3}))
    assert text.split("\n")[-4:] == ["Scores after 3 games", "🥇 Ana  3", "🥈 Ben  2", "🥈 cy  2"]


def test_the_scoreboard_before_anyone_scores():
    text = recap_text(a_result(outcome=Outcome.IMPOSTOR_LEFT, votes={}, accused=[],
                               scores={"Ana": 0, "Ben": 0, "Cy": 0}))
    assert text.split("\n")[-1] == "No points yet."


def test_the_recap_when_the_impostor_leaves():
    session = new_session(Phase.CLUES)
    impostor = session.game.impostor
    run(session.leave(impostor))

    assert session.game.result.outcome is Outcome.IMPOSTOR_LEFT
    assert f"{impostor} was the Impostor and left. No points." in recap_text(
        session.game.result
    )


def test_every_player_gets_the_recap_card_privately():
    session, messenger = new_session(Phase.REVEAL), FakeMessenger()

    assert run(send_recap(session, messenger)) == "private"

    assert messenger.group == []  # Chert's group chats can't take a picture
    assert messenger.private == [
        (phone, recap_text(session.game.result)) for phone in sorted(PHONES.values())]
    assert len({picture for _, picture in messenger.cards}) == 1


def test_a_recap_that_fails_for_one_player_still_reaches_the_rest():
    session, messenger = new_session(Phase.REVEAL), FakeMessenger()
    refused = ChertError(403, "recipient_not_verified", "Not joined.")
    messenger.refuse_private[PHONES["Ana"]] = refused
    assert run(send_recap(session, messenger)) == "private"
    assert len(messenger.private) == 3

    messenger.refuse_private = dict.fromkeys(PHONES.values(), refused)
    assert run(send_recap(session, messenger)) == "none"


@pytest.mark.parametrize("outcome", list(Outcome))
def test_every_ending_has_a_recap_card(outcome):
    assert play.recap_card(a_result(outcome=outcome)).startswith(b"\xff\xd8")


def test_a_recap_card_that_cannot_be_drawn_goes_out_as_text():
    session, messenger = new_session(Phase.REVEAL), FakeMessenger()
    session.game.result = a_result(common_word="寿司")
    assert run(send_recap(session, messenger)) == "private"
    assert [picture for _, picture in messenger.cards] == [None] * 4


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
    game.hear_decision(Choice.VOTE)  # guess: a tie or silence means another round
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


def text_in(session, roster, *texts, path=None):
    """Poll these (sender last 4, text) pairs during check-in. Returns the replies."""
    messenger = FakeMessenger()
    messenger.inbox = [
        Inbound(f"m{i}", sender, text, f"2026-12-27T01:00:{i:02}Z")
        for i, (sender, text) in enumerate(texts)
    ]
    run(poll_once(session, messenger, roster, path))
    return messenger.private


@pytest.mark.parametrize("text", ["hi", "Annie", "join ABC123", "👍"])
def test_a_saved_player_joins_under_their_saved_name_with_any_text(text):
    session = lobby_session()

    assert text_in(session, dict(PHONES), (last4("Ana"), text)) == [
        (PHONES["Ana"], "✅ You're in, Ana!\nHead back to the call.")]
    assert session.phones == {"Ana": PHONES["Ana"]}


def test_a_new_player_signs_up_once_and_is_known_on_the_next_call(tmp_path):
    path = tmp_path / "players.json"
    roster = load_roster(path)
    assert roster == {}

    replies = text_in(lobby_session(), roster, ("4567", "I'm eve, my number is (555) 123-4567"),
                      path=path)

    assert replies == [("+15551234567", "✅ You're in, Eve!\nHead back to the call.")]
    assert load_roster(path) == {"Eve": "+15551234567"}
    assert path.stat().st_mode & 0o077 == 0
    assert list(tmp_path.iterdir()) == [path]

    next_call = lobby_session()
    text_in(next_call, load_roster(path), ("4567", "hi"))
    assert next_call.game.players == ["Eve"]


@pytest.mark.parametrize(("text", "expected"), [
    ("Ana 555 123 4567", ("Ana", "+15551234567")),
    ("555-123-4567 Ana", ("Ana", "+15551234567")),
    ("Mary Jo, +44 7700 900123", ("Mary Jo", "+447700900123")),
    ("my name is ana and my phone number is 1 (555) 123-4567", ("Ana", "+15551234567")),
    ("Ana and 5551234567", ("Ana", "+15551234567")),
    ("5551234567", (None, "+15551234567")),
    ("Ana", (None, None)),
    ("Ana 123 4567", (None, None)),
])
def test_parse_signup(text, expected):
    assert play.parse_signup(text) == expected


def test_a_number_that_is_not_the_senders_is_ignored(tmp_path):
    session, roster, path = lobby_session(), {}, tmp_path / "players.json"

    assert text_in(session, roster, ("9999", "Eve 555 123 4567"), path=path) == []
    assert session.game.players == [] and roster == {} and not path.exists()


def test_a_new_player_who_leaves_something_out():
    session, roster = lobby_session(), {}

    # A name alone can't be answered: Chert hides the number.
    assert text_in(session, roster, ("4567", "Eve")) == []
    assert text_in(session, roster, ("4567", "5551234567")) == [("+15551234567", play.NAME_HELP)]
    assert session.game.players == [] and roster == {}


def test_a_new_player_cannot_take_a_saved_name():
    session, roster = lobby_session(), dict(PHONES)

    replies = text_in(session, roster, ("4567", "ana 5551234567"), ("4567", "Ana B 5551234567"))

    assert "different name" in replies[0][1]
    assert session.game.players == ["Ana B"]
    assert roster == {**PHONES, "Ana B": "+15551234567"}


def test_a_saved_player_who_texts_their_number_again_is_not_saved_twice():
    session, roster = lobby_session(), {"Ana": "+1 (555) 123-0001"}

    replies = text_in(session, roster, ("0001", "Annie 555 123 0001"), ("0001", "555 123 0001"))

    assert len(replies) == 1  # already in: the second text is not taken for someone else
    assert session.game.players == ["Ana"] and roster == {"Ana": "+1 (555) 123-0001"}


def test_two_phones_with_the_same_last_four_cannot_both_play():
    session = lobby_session()

    replies = text_in(session, dict(PHONES), ("0001", "hi"), ("0001", "Twin 555 999 0001"))

    assert session.game.players == ["Ana"]
    assert replies[1][0] == "+15559990001" and "same four digits" in replies[1][1]


def test_leave_game_does_not_check_anyone_in():
    session = lobby_session()
    assert text_in(session, dict(PHONES), (last4("Ana"), "LEAVE GAME")) == []
    assert session.game.players == []


def test_a_player_still_joins_when_the_file_cannot_be_written(tmp_path):
    session = lobby_session()
    text_in(session, {}, ("4567", "Eve 5551234567"), path=tmp_path / "missing" / "players.json")
    assert session.game.players == ["Eve"]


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
    assert reply == ACK  # the vote card comes next


@pytest.mark.parametrize("text", ["I think Ben is the impostor", "don't vote yet", "vote Ben", "Ben"])
def test_other_texts_during_discussion_do_not_start_the_vote(text):
    session = new_session(Phase.DISCUSSION)
    reply = run(handle_text(session, last4("Ana"), text))
    assert session.game.phase is Phase.DISCUSSION
    assert reply == "Ready to vote?\nText VOTE"


def test_a_stranger_cannot_call_the_vote():
    session = new_session(Phase.DISCUSSION)
    assert run(handle_text(session, "9999", "VOTE")) is None
    assert session.game.phase is Phase.DISCUSSION


def test_a_late_vote_text_after_the_cap_is_read_as_a_ballot_not_a_trigger():
    session = new_session(Phase.VOTING)
    reply = run(handle_text(session, last4("Ana"), "VOTE"))
    assert session.game.phase is Phase.VOTING and "Ana" not in session.game.votes
    assert reply == vote_text([(2, "Ben"), (3, "Cy"), (4, "Di")])


# ---- breaking a tie by text (CHE-40) ---------------------------------------------


def tied_session():
    """Ana and Ben tie, two votes each."""
    session = new_session(Phase.VOTING)
    for voter, target in (("Ana", "Ben"), ("Ben", "Ana"), ("Cy", "Ben"), ("Di", "Ana")):
        run(handle_text(session, last4(voter), target))
    assert session.game.phase is Phase.TIEBREAK
    return session


def test_the_group_texts_in_who_they_agreed_on():
    session = tied_session()
    reply = run(handle_text(session, last4("Cy"), "we pick Ana"))
    assert reply == ACK
    assert session.game.phase is Phase.TIEBREAK
    run(handle_text(session, last4("Di"), "ana"))
    run(handle_text(session, last4("Ben"), "Ana!"))
    assert session.game.phase is Phase.REVEAL
    assert session.game.result.accused == ["Ana"]


@pytest.mark.parametrize("name, text, options", [
    ("Cy", "Di", "Ana\nBen"),  # not one of the tied players
    ("Cy", "Ana or Ben", "Ana\nBen"),
    ("Ana", "Ana", "Ben"),  # yourself
])
def test_an_unclear_pick_lists_who_can_be_picked(name, text, options):
    session = tied_session()
    reply = run(handle_text(session, last4(name), text))
    assert reply == f"It's a tie! Reply with one name:\n\n{options}"
    assert session.game.picks == {}


# ---- the vote cards (CHE-76) -----------------------------------------------------


def test_everyone_gets_a_vote_card_without_themselves_on_it():
    session, messenger = new_session(Phase.VOTING), FakeMessenger()

    run(send_ballots(session, messenger))

    sent = dict(messenger.private)
    assert sent[PHONES["Ana"]] == vote_text([(2, "Ben"), (3, "Cy"), (4, "Di")])
    assert sent[PHONES["Cy"]] == vote_text([(1, "Ana"), (2, "Ben"), (4, "Di")])
    assert len({picture for _, picture in messenger.cards}) == 4


def test_a_player_who_already_voted_gets_no_vote_card():
    session, messenger = new_session(Phase.VOTING), FakeMessenger()
    run(handle_text(session, last4("Ana"), "Cy"))
    run(send_ballots(session, messenger))
    assert {phone for phone, _ in messenger.cards} == {PHONES[n] for n in ("Ben", "Cy", "Di")}


def test_no_vote_cards_go_out_once_the_vote_is_over():
    messenger = FakeMessenger()
    run(send_ballots(new_session(Phase.REVEAL), messenger))
    assert messenger.cards == []


def test_a_vote_card_that_fails_does_not_stop_the_others():
    session, messenger = new_session(Phase.VOTING), FakeMessenger()
    messenger.refuse_private[PHONES["Ana"]] = ChertError(429, "rate_limited", "Slow down.")
    run(send_ballots(session, messenger))
    assert len(messenger.cards) == 3


@pytest.mark.parametrize("text", ["3", " #3 ", "3."])
def test_a_vote_can_be_a_number_from_the_card(text):
    session = new_session(Phase.VOTING)
    run(send_ballots(session, FakeMessenger()))
    assert run(handle_text(session, last4("Ana"), text)) == ACK
    assert session.game.votes == {"Ana": "Cy"}


@pytest.mark.parametrize("text", ["1", "9", "0"])  # themselves, or nobody
def test_a_number_that_is_not_on_the_card_gets_the_list(text):
    session = new_session(Phase.VOTING)
    assert run(handle_text(session, last4("Ana"), text)).startswith("🗳 Who's the Impostor?")
    assert session.game.votes == {}


def test_the_numbers_stay_put_when_someone_leaves_during_the_vote():
    session = new_session(Phase.VOTING)
    run(send_ballots(session, FakeMessenger()))
    leaver = next(p for p in ("Ana", "Ben") if p != session.game.impostor)
    voter = "Ben" if leaver == "Ana" else "Ana"
    run(session.leave(leaver))
    run(handle_text(session, last4(voter), "4"))
    assert session.game.votes == {voter: "Di"}


def test_numbers_from_an_older_game_are_not_used_for_new_players():
    session = new_session(Phase.VOTING)
    session.ballot = {1: "Zoe", 2: "Ana"}
    run(handle_text(session, last4("Ana"), "2"))
    assert session.game.votes == {"Ana": "Ben"}


def test_a_number_works_in_a_tiebreak_only_for_the_tied_players():
    session = tied_session()
    assert run(handle_text(session, last4("Cy"), "4")).startswith("It's a tie!")
    assert run(handle_text(session, last4("Cy"), "1")) == ACK
    assert session.game.picks == {"Cy": "Ana"}


def test_a_number_inside_a_sentence_is_not_a_vote():
    options = [(2, "Ben")]
    assert parse_number("2", options) == "Ben"
    assert parse_number("2 people lied", options) is None
