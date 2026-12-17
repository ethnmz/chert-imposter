import pytest

from facetime.answers import confirmed, decision, roster_name, spoken_name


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
    ("I vote for Anna", "Ana"), ("Benn", "Ben"),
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
