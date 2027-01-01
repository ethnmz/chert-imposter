"""Tests for the host script (CHE-11)."""

import random

import pytest

from game import FULL, QUICK, Choice, Game, Outcome, WordPair
from game import script
from game.script import _Questions
from tests.fake_claude import FakeClaude, api_down

PAIR = WordPair(category="Candy", common="Sour Patch Kids", odd="Swedish Fish")
NAMES = ["Ana", "Ben", "Cy", "Di"]


def after_clues(clues: dict[str, str | None]) -> Game:
    game = Game(random.Random(1))
    for name in NAMES:
        game.add_player(name)
    game.start_game(PAIR)
    game.close_confirmations()
    while game.current_speaker:
        text = clues[game.current_speaker]
        if text is None:
            game.skip_clue(game.current_speaker)
        else:
            game.record_clue(game.current_speaker, text)
    return game


def finished(votes_for: str | None) -> Game:
    game = after_clues({"Ana": "chewy", "Ben": "sweet", "Cy": "red", "Di": "gummy"})
    game.end_interrogation()
    for name in NAMES:
        game.record_decision(name, Choice.VOTE)
    game.end_discussion()
    if votes_for is None:
        game.close_voting()
    else:
        for name in NAMES:
            other = next(n for n in NAMES if n != name)
            game.record_vote(name, votes_for if name != votes_for else other)
    return game


# ---- joins and lists -------------------------------------------------------


def test_names_are_joined_for_speech():
    assert script._join([]) == ""
    assert script._join(["Ana"]) == "Ana"
    assert script._join(["Ana", "Ben"]) == "Ana and Ben"
    assert script._join(["Ana", "Ben", "Cy"], "or") == "Ana, Ben or Cy"


def test_only_round_one_reads_the_order_and_neither_names_the_first_speaker_twice():
    assert script.round_start(1, ["Cy", "Ana"]).endswith("The order is Cy and Ana.")
    later = script.round_start(2, ["Ana", "Cy"])
    assert later.startswith("Round 2.") and "Ana" not in later


def test_no_line_without_a_game_gives_away_a_word():
    lines = [script.RULES, script.welcome(NAMES), script.words_sent(), script.decision_prompt(),
             script.decision_prompt(by_text=True),
             script.discussion_start(), script.discussion_end(), script.play_again_prompt(), script.goodbye()]
    assert all(script._safe(line, PAIR) for line in lines)


def test_round_or_vote_is_asked_once_for_everyone_to_shout():
    """CHE-49: both words the host listens for are in the question."""
    from facetime.answers import count_decisions

    for by_text in (False, True):
        line = script.decision_prompt(by_text)
        assert count_decisions("round") == (1, 0) and count_decisions("vote") == (0, 1)
        assert "Round" in line and "vote" in line and ("text" in line) == by_text
        assert len(line.split()) <= 16


# ---- interrogation ----------------------------------------------------------


@pytest.mark.parametrize("said, repeated", [
    ("Um, flavorful.", "flavorful"), ("Thick.", "Thick"), ("Uh, um... Sonic.", "Sonic"),
    ("Umbrella.", "Umbrella"), ("Ermine", "Ermine"), ("Really?", "Really?"), ("Um.", "Um."), ("...", "..."),
])
def test_the_host_repeats_a_clue_without_the_um_or_the_full_stop(said, repeated):
    assert script.quoted(said) == repeated


@pytest.mark.parametrize("said, kept", [
    ("Um, flavorful.", "flavorful."), ("It's, um, sweet.", "It's sweet."),
    ("Uh... er, sour and, uh, chewy.", "sour and chewy."), ("Cherry, um.", "Cherry"),
    ("Um. Cherry.", "Cherry."), ("Like, sweet.", "sweet."), ("Okay, so, um, cold.", "so cold."),
    ("Um", ""), ("Uh, um...", ""), ("Hmm.", ""), ("Let me think.", ""), ("...", ""),
    # Real words that look like them.
    ("Umbrella", "Umbrella"), ("Hermit", "Hermit"), ("ER", "ER"), ("Uh-oh", "Uh-oh"),
    ("Uh oh", "Uh oh"), ("Uh-huh", "Uh-huh"), ("Drum", "Drum"), ("Well", "Well"),
    ("Like a drink", "Like a drink"), ("So sweet", "So sweet"), ("Sour. Chewy.", "Sour. Chewy."),
    ("Cinq à sept", "Cinq à sept"),
])
def test_thinking_sounds_are_dropped_from_what_was_said(said, kept):
    assert script.without_fillers(said) == kept


def test_a_ready_made_roast_quotes_the_clean_clue():
    for index in range(len(script.ROASTS)):
        line = script.fallback_question({"player": "Ana", "text": "Um, thick.", "round": 1}, index)
        assert '"thick"' in line and "Um" not in line


def test_targets_skipped_then_repeated_then_shortest():
    game = after_clues({"Ana": "chewy", "Ben": None, "Cy": "sugary snack", "Di": "Chewy"})
    picked = [c["player"] for c in script.interrogation_targets(game, limit=3)]
    assert picked[0] == "Ben"
    assert set(picked[1:]) == {"Ana", "Di"}


def test_targets_are_limited_and_only_from_this_round():
    game = after_clues({"Ana": "a", "Ben": "bb", "Cy": "ccc", "Di": "dddd"})
    assert [c["player"] for c in script.interrogation_targets(game)] == ["Ana", "Ben"]


def test_questions_without_claude_use_the_fallback():
    game = after_clues({"Ana": "chewy", "Ben": None, "Cy": "red", "Di": "sweet tooth"})
    questions = script.interrogation_questions(game)
    assert questions == [
        {"player": "Ben", "question": "Ben, that was a lovely pause. Got a clue to go with it?"},
        {"player": "Cy", "question": 'Cy, "red" is doing a lot of nothing for me. What\'s the connection?'},
    ]


def test_claude_never_sees_the_words_or_the_impostor():
    game = after_clues({"Ana": "chewy", "Ben": "sour", "Cy": "red", "Di": "gummy"})
    claude = FakeClaude(_Questions(questions=["Ben, sour how?", "Cy, why red?"]))
    script.interrogation_questions(game, claude)
    prompt = claude.prompt.lower()
    assert "sour patch" not in prompt and "swedish" not in prompt
    assert "candy" in prompt


def test_claude_questions_are_used_when_safe():
    game = after_clues({"Ana": "chewy", "Ben": "sour", "Cy": "red", "Di": "gummy"})
    targets = [c["player"] for c in script.interrogation_targets(game)]
    drafts = [f"{name}, tell us more!" for name in targets]
    questions = script.interrogation_questions(game, FakeClaude(_Questions(questions=drafts)))
    assert [q["question"] for q in questions] == drafts


def test_unsafe_or_misaddressed_claude_questions_fall_back():
    game = after_clues({"Ana": "chewy", "Ben": "sour", "Cy": "red", "Di": "gummy"})
    targets = script.interrogation_targets(game)
    drafts = [f"{targets[0]['player']}, is it Swedish  fish?", "Somebody else, why?"]
    questions = script.interrogation_questions(game, FakeClaude(_Questions(questions=drafts)))
    assert [q["question"] for q in questions] == [script.fallback_question(c, i, script.variety(PAIR)) for i, c in enumerate(targets)]


def test_api_failure_and_short_answers_fall_back():
    game = after_clues({"Ana": "chewy", "Ben": "sour", "Cy": "red", "Di": "gummy"})
    fallback = [script.fallback_question(c, i, script.variety(PAIR)) for i, c in enumerate(script.interrogation_targets(game))]
    assert [q["question"] for q in script.interrogation_questions(game, FakeClaude(api_down()))] == fallback
    short = FakeClaude(_Questions(questions=[]))
    assert [q["question"] for q in script.interrogation_questions(game, short)] == fallback


def test_a_rambling_claude_question_falls_back():
    game = after_clues({"Ana": "chewy", "Ben": "sour", "Cy": "red", "Di": "gummy"})
    targets = script.interrogation_targets(game)
    drafts = [f"{c['player']}, " + "why " * script.MAX_QUESTION_WORDS + "?" for c in targets]
    questions = script.interrogation_questions(game, FakeClaude(_Questions(questions=drafts)))
    assert [q["question"] for q in questions] == [script.fallback_question(c, i, script.variety(PAIR)) for i, c in enumerate(targets)]


@pytest.mark.parametrize("start", range(18))
def test_a_full_game_never_repeats_a_ready_made_roast(start):
    asked = [script.fallback_question({"player": "Ana", "text": "red", "round": r}, i, start)
             for r in (1, 2, 3) for i in (0, 1)]
    silent = [script.fallback_question({"player": "Ana", "text": None, "round": r}, i, start)
              for r in (1, 2, 3) for i in (0, 1)]
    assert len(set(silent)) == 6 and all(q.startswith("Ana, ") and q.endswith("?") for q in silent)
    assert len(set(asked)) == 6
    assert all(q.startswith("Ana, ") and '"red"' in q and q.endswith("?") for q in asked)
    assert len({script.clues_heard(r, start) for r in (1, 2, 3)}) == 3
    assert len({script.comeback(r, start) for r in (1, 2, 3)}) == 3


def test_ready_made_lines_change_between_games_but_not_after_a_restart():
    """With Claude off these are all the host has, and every call is its own game 1."""
    from game.words import WORD_BANK

    clue = {"player": "Ana", "text": "red", "round": 1}
    openers = {script.fallback_question(clue, 0, script.variety(p)) for p in WORD_BANK}
    assert len(openers) >= 12
    pair = WORD_BANK[0]
    swapped = WordPair(pair.category, pair.odd, pair.common)
    assert script.variety(pair) == script.variety(swapped)  # nothing about who has which word
    assert script.variety(None) == 0


def test_claude_is_told_to_roast_the_clue_but_never_the_person_or_a_suspect():
    game = after_clues({"Ana": "chewy", "Ben": "sour", "Cy": "red", "Di": "gummy"})
    claude = FakeClaude(_Questions(questions=[]))
    script.interrogation_questions(game, claude)
    for rule in ("roast", "never the person", "Don't accuse", "Never flirty", "20 words"):
        assert rule in claude.prompt


# ---- reveal ----------------------------------------------------------------


def test_reveal_when_the_crew_wins():
    game = finished(votes_for=None)
    impostor = game.impostor
    game = finished(votes_for=impostor)
    text = script.reveal_facts(game.result)
    assert game.result.outcome is Outcome.CREW_WINS
    assert f"The Impostor was... {impostor}!" in text
    assert "Sour Patch Kids" in text and "Swedish Fish" in text
    assert "group wins" in text
    assert script.winner_caption(game.result) == "THE GROUP WINS"


def test_reveal_when_the_wrong_person_is_voted_out():
    impostor = finished(None).impostor
    wrong = next(n for n in NAMES if n != impostor)
    result = finished(votes_for=wrong).result
    text = script.reveal_facts(result)
    assert f"Most of you voted for {wrong}." in text
    assert f"{impostor} wins!" in text
    assert script.winner_caption(result) == f"{impostor.upper()} WINS"


def test_reveal_with_no_votes_and_with_a_tie():
    assert "Nobody voted" in script.reveal_facts(finished(None).result)
    game = after_clues({"Ana": "chewy", "Ben": "sweet", "Cy": "red", "Di": "gummy"})
    game.end_interrogation()
    for name in NAMES:
        game.record_decision(name, Choice.VOTE)
    game.end_discussion()
    game.record_vote("Ana", "Ben")
    game.record_vote("Ben", "Ana")
    game.close_voting()
    game.close_tiebreak()
    text = script.reveal_facts(game.result)
    assert "It's a tie between" in text and "tie means the Impostor gets away" in text


def test_reveal_when_the_impostor_leaves():
    game = after_clues({"Ana": "chewy", "Ben": "sweet", "Cy": "red", "Di": "gummy"})
    impostor = game.impostor
    game.remove_player(impostor)
    assert script.reveal_facts(game.result).startswith(f"{impostor} left the call")
    assert script.reveal_story(game.result, FakeClaude()) == ""
    assert script.winner_caption(game.result) == "NO WINNER"


def test_story_comes_from_claude_when_it_keeps_the_secret():
    result = finished(None).result
    line = "Four friends walked into this call. Not all of them were honest..."
    claude = FakeClaude(line)
    assert script.reveal_story(result, claude) == line
    assert "do NOT recap" in claude.prompt


@pytest.mark.parametrize("line", [
    "Ana said chewy. Ben said sweet. Somebody was bluffing...",
    "After \"CHEWY!\", nothing made sense...",
])
def test_the_line_before_the_reveal_never_repeats_a_clue(line):
    """CHE-35: the host went back over the clues right before the reveal."""
    result = finished(None).result
    assert script.reveal_story(result, FakeClaude(line)) == script.fallback_story(result)


def test_part_of_a_longer_word_is_not_a_repeated_clue():
    result = finished(None).result  # "red" is a clue
    line = "I tired of this lie hours ago, and I'm bored..."
    assert script.reveal_story(result, FakeClaude(line)) == line


def test_a_rambling_line_is_replaced():
    result = finished(None).result
    assert script.reveal_story(result, FakeClaude("blah " * 80)) == script.fallback_story(result)


def test_a_rematch_gets_a_different_ready_made_line():
    from dataclasses import replace

    result = finished(None).result
    lines = [script.fallback_story(replace(result, game_number=n)) for n in (1, 2, 3)]
    assert len(set(lines)) == 3


def test_story_falls_back_when_it_leaks_a_word_or_fails():
    result = finished(None).result
    assert script.reveal_story(result, FakeClaude("It was Swedish Fish all along!")) == script.fallback_story(result)
    assert script.reveal_story(result, FakeClaude(api_down())) == script.fallback_story(result)
    assert script.reveal_story(result, FakeClaude("cut off", stop_reason="max_tokens")) == script.fallback_story(result)
    assert script.reveal_story(result) == script.fallback_story(result)


def test_scoreboard_is_ranked_by_points_then_name():
    assert script.scoreboard({"cy": 1, "Ana": 2, "Ben": 1}) == "Scores: Ana 2, Ben 1 and cy 1."


def test_join_problems_have_lines():
    assert "full at 8 players" in script.game_full("Eve")
    assert script.name_taken("Ana").startswith("We already have a Ana.")


def test_sat_out_and_redeal_lines():
    assert script.sat_out(["Ana"]) == "I couldn't text Ana, so you'll sit this game out and play the next one."
    assert script.sat_out(["Ana", "Ben"]).startswith("I couldn't text Ana and Ben, so they'll")
    assert script._safe(script.redeal(), PAIR)


# ---- quick game ---------------------------------------------------------------


def quick_after_clues(clues: dict[str, str | None]) -> Game:
    game = Game(random.Random(1), QUICK)
    for name in NAMES:
        game.add_player(name)
    game.start_game(PAIR)
    game.close_confirmations()
    while game.current_speaker:
        game.record_clue(game.current_speaker, clues[game.current_speaker])
    return game


def test_a_quick_game_opens_with_just_the_premise():
    """CHE-31: no rules walkthrough; each step's own line says what to do."""
    quick = script.rules(QUICK)
    assert script.rules(FULL) == script.RULES
    assert len(quick.split()) <= 15 < len(script.RULES.split())
    assert "Impostor" in quick and "secret word" in quick
    assert "another round" not in quick and "seconds" not in quick


def test_a_full_game_opens_with_the_premise_and_the_choice_after_each_round():
    """CHE-32: the full game is the default, so it drops the walkthrough too."""
    full = script.rules(FULL)
    assert full.startswith(script.rules(QUICK).removesuffix(" Let's find them."))
    assert "another round" in full and "guess the Impostor" in full
    assert len(full.split()) <= 30
    # Nothing that has since changed: the talk length, or how votes are given.
    assert "seconds" not in full and "thirty" not in full and "vote" not in full


def test_a_quick_game_asks_one_question_about_the_vaguest_clue():
    game = quick_after_clues({"Ana": "chewy and sour", "Ben": "red", "Cy": "sweet treat", "Di": "gummy"})

    asked = script.interrogation_questions(game)

    assert [q["player"] for q in asked] == ["Ben"]
    assert len(script.interrogation_targets(game, limit=2)) == 2  # an explicit limit still wins


def test_a_full_game_still_asks_two_questions():
    game = after_clues({"Ana": "chewy and sour", "Ben": "red", "Cy": "sweet treat", "Di": "gummy"})
    assert len(script.interrogation_questions(game)) == 2


def test_the_quick_story_is_asked_to_be_shorter():
    game = quick_after_clues({"Ana": "chewy", "Ben": "sweet", "Cy": "red", "Di": "gummy"})
    game.end_interrogation()
    game.end_discussion()
    game.close_voting()
    claude = FakeClaude("Four friends, one round, and somebody sweating.")

    script.reveal_story(game.result, claude)

    assert "under 25 words" in claude.prompt
    full = FakeClaude("A story.")
    script.reveal_story(finished("Ana").result, full)
    assert "under 35 words" in full.prompt


def test_the_last_round_line_fits_a_one_round_game():
    assert "last round" not in script.last_round_done(QUICK.max_rounds)
    assert script.last_round_done() == script.last_round_done(FULL.max_rounds)
    assert "last round" in script.last_round_done()


def test_the_quick_goodbye_asks_for_a_call_back():
    assert "call me back" in script.call_back()
    assert "recap" in script.call_back(recap=True) and "recap" not in script.call_back(recap=False)


def test_the_discussion_tells_players_how_to_call_the_vote_and_the_cap():
    line = script.discussion_start(60)
    assert "let's vote" in line and "VOTE" in line and "60 seconds" in line


def test_the_host_says_whether_the_vote_was_called_or_time_ran_out():
    assert script.discussion_end(called=True).startswith("Vote called.")
    assert script.discussion_end().startswith("Time's up.")


# ---- texted votes and who voted for whom (CHE-29) ----------------------------


def test_the_vote_reveal_groups_voters_by_who_they_picked():
    from types import SimpleNamespace

    result = SimpleNamespace(votes={"Ana": "Cy", "Cy": "Ana", "Ben": "Cy"})
    assert script.votes_reveal(result) == "Ana and Ben voted for Cy. Cy voted for Ana."
    assert script.votes_reveal(SimpleNamespace(votes={})) == ""


def test_with_texted_votes_the_host_does_not_promise_spoken_turns():
    assert script.discussion_end(called=True, by_text=True) == "Vote called."
    assert script.discussion_end(by_text=True) == "Time's up."


# ---- a missed clue doesn't use up the grilling (CHE-30) -----------------------


def test_quick_game_grills_a_heard_clue_when_another_was_missed():
    game = after_clues({"Ana": "chewy", "Ben": None, "Cy": "red", "Di": "sweet tooth"})
    assert [c["player"] for c in script.interrogation_targets(game, limit=1)] == ["Cy"]


def test_one_question_is_about_a_heard_clue_even_if_several_were_missed():
    game = after_clues({"Ana": None, "Ben": None, "Cy": "red", "Di": "chewy"})
    first, second = script.interrogation_targets(game, limit=2)
    assert first["text"] is None and second["player"] == "Cy"


def test_when_every_clue_was_missed_the_skipped_players_are_asked():
    game = after_clues(dict.fromkeys(NAMES))
    assert len(script.interrogation_targets(game, limit=1)) == 1
