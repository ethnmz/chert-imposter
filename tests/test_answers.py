import pytest

from facetime.answers import calls_vote, confirmed, count_decisions, decision, roster_name, spoken_name


@pytest.mark.parametrize("text,ok", [
    ("yes", True), ("Yeah.", True), ("Yep, that's right!", True), ("Correct", True),
    ("No.", False), ("Yes, no, wait", False), ("not right", False), ("", False),
    (None, False), ("Ana", False),
])
def test_confirmed(text, ok):
    assert confirmed(text) is ok


@pytest.mark.parametrize("text,choice", [
    ("Another round", "continue"), ("Let's go again!", "continue"), ("one more", "continue"),
    ("Guess the Impostor.", "vote"), ("let's vote", "vote"), ("guess the imposter", "vote"),
    ("Another round, no, guess", None), ("pizza", None), (None, None),
])
def test_decision(text, choice):
    assert decision(text) == choice


@pytest.mark.parametrize("text,name", [
    ("Ana", "Ana"), ("I vote for ana.", "Ana"), ("Definitely Mary Jo", "Mary Jo"),
    ("Ana or Ben", None), ("nobody", None), ("Anabelle", None), (None, None),
    ("I vote for Anna", "Ana"), ("Benn", "Ben"), ("maryjo", "Mary Jo"), ("Mary  jo!", "Mary Jo"),
])
def test_roster_name(text, name):
    assert roster_name(text, ["Ana", "Ben", "Mary Jo"]) == name


@pytest.mark.parametrize("text,name", [
    ("Ana", "Ana"), ("Hey, I'm ana.", "Ana"), ("My name is Mary Jo", "Mary Jo"),
    ("um, it's Ben", "Ben"), ("call me DJ", "DJ"), ("", None), (None, None),
    ("I don't really know what to say here", None), ("R2D2", None),
])
def test_spoken_name(text, name):
    assert spoken_name(text) == name


@pytest.mark.parametrize("text,count", [
    ("four", 4), ("There are 5 of us.", 5), ("three people", 3),
    ("three or four", None), ("lots", None), (None, None),
])
def test_player_count(text, count):
    from facetime.answers import player_count
    assert player_count(text) == count


@pytest.mark.parametrize("text,again", [
    ("play again", True), ("Yes!", True), ("another one", True),
    ("we're done", False), ("no", False), ("again? no, we're done", False), (None, False),
])
def test_play_again(text, again):
    from facetime.answers import play_again
    assert play_again(text) is again


# ---- calling the vote by voice (CHE-26) -------------------------------------


@pytest.mark.parametrize("heard", ["Let's vote.", "lets vote", "Okay, I'm ready to vote", "Vote!",
                                   "Time to vote", "can we start voting", "let's vote for Ben"])
def test_these_call_the_vote(heard):
    assert calls_vote(heard)


@pytest.mark.parametrize("heard", [None, "", "I'm not ready to vote", "don't vote yet",
                                   "I'd vote for Ben", "the vote is going to be close",
                                   "Ben said sweet, that's weird", "no, let's vote later"])
def test_these_do_not(heard):
    assert not calls_vote(heard)


@pytest.mark.parametrize("text", [
    "No way! Let's vote.", "I don't think it's Ben. Okay, let's vote.", "I don't know, let's vote",
    "Let\u2019s vote", "can we vote", "we should vote", "vote now please", "Okay, vote!",
    "It isn't me. I'm ready to vote."])
def test_a_no_about_something_else_does_not_hide_a_vote_call(text):
    from facetime.answers import calls_vote
    assert calls_vote(text)


@pytest.mark.parametrize("text", [
    "I'm not ready to vote", "let's vote after Cy talks", "I don't think we should vote", "don't start voting", "let's not vote yet",
    "before we start voting, Ben, why red?", "wait until we're ready to vote", "I vote for Ben",
    "No.", "", None])
def test_talk_about_voting_does_not_call_the_vote(text):
    from facetime.answers import calls_vote
    assert not calls_vote(text)


# ---- "round or vote?" shouted out (CHE-49) ------------------------------------


@pytest.mark.parametrize("said, counted", [
    ("Round!", (1, 0)), ("another round", (1, 0)), ("one more round please", (1, 0)),
    ("round, round!", (2, 0)), ("again", (1, 0)), ("keep going", (1, 0)),
    ("Vote", (0, 1)), ("let's vote", (0, 1)), ("Let’s vote, let’s vote!", (0, 2)),
    ("guess the impostor", (0, 1)), ("I think we should vote", (0, 1)),
    ("round! vote! round!", (2, 1)),  # several voices in one transcript
    ("no more rounds", (0, 0)), ("don't vote", (0, 0)), ("um", (0, 0)), ("", (0, 0)), (None, (0, 0)),
])
def test_counting_round_and_vote(said, counted):
    assert count_decisions(said) == counted
