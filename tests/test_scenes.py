"""What the host's tile shows at each moment of a game (facetime.scenes)."""
import asyncio
import random

import pytest

from facetime import visualizer
from facetime.scenes import Director
from game import FULL, QUICK, Choice, Game, Phase, WordPair, script

PAIR = WordPair(category="Candy", common="Mint", odd="Gum")
NAMES = ["Ana", "Ben", "Cy", "Di"]


class Clock:
    def __init__(self):
        self.now = 50.0

    def __call__(self):
        return self.now


class Quiet:
    """A call that says nothing and never hears anything."""

    def __init__(self):
        self.said, self.during = [], None

    async def say(self, text):
        self.said.append(text)
        if self.during:
            self.during(text)

    async def receive(self, player, kind, source):
        if self.during:
            self.during((player, kind, source))
        return None


def table(format=FULL, upto=Phase.CLUES, names=NAMES):
    """A game played forward to `upto` with everyone voting for the first non-Impostor."""
    game = Game(random.Random(3), format=format)
    for name in names:
        game.add_player(name)
    if upto is Phase.LOBBY:
        return game
    game.start_game(PAIR)
    if upto is Phase.WORDS:
        return game
    for name in names:
        game.confirm_word(name)
    if upto is Phase.CLUES:
        return game
    while game.current_speaker:
        game.record_clue(game.current_speaker, "a clue")
    if upto is Phase.INTERROGATION:
        return game
    game.end_interrogation()
    if upto is Phase.DECISION:
        return game
    if game.phase is Phase.DECISION:
        for name in names:
            game.record_decision(name, Choice.VOTE)
    if upto is Phase.DISCUSSION:
        return game
    game.end_discussion()
    if upto is Phase.VOTING:
        return game
    crew = [name for name in game.players if name != game.impostor]
    for name in game.players:
        game.record_vote(name, crew[0] if name != crew[0] else crew[1])
    if upto is Phase.REVEAL:
        return game
    game.end_session()
    return game


def directed(game):
    clock = Clock()
    director = Director(game, clock)
    quiet = Quiet()
    return director, director.watch(quiet), quiet, clock


def test_check_in_shows_a_phone_and_counts_who_has_texted():
    game = Game(random.Random(3))
    director, call, *_ = directed(game)
    assert director.scene() == visualizer.Scene()  # nobody has been asked to text yet
    asyncio.run(call.say(script.text_your_name()))
    assert director.scene() == visualizer.Scene(icon="phone", dots=(0, 3))
    game.add_player("Ana")
    game.add_player("Ben")
    assert director.scene().dots == (2, 3)
    game.add_player("Cy")
    game.add_player("Di")  # more than a game needs: a dot of their own
    assert director.scene().dots == (4, 4)
    asyncio.run(call.say(script.checked_in(list(game.players)) + " One at a time."))
    assert director.scene() == visualizer.Scene()  # check-in is over: the mascot is back


def test_too_few_players_ends_the_check_in_screen():
    director, call, *_ = directed(Game(random.Random(3)))
    asyncio.run(call.say(script.text_your_name()))
    asyncio.run(call.say(script.still_waiting([])))
    assert director.scene().icon == "phone"
    asyncio.run(call.say(script.too_few_checked_in(0, 3)))
    assert director.scene().icon is None


def test_a_rehearsal_lobby_shows_the_mascot_listening_for_names():
    director, call, quiet, _ = directed(Game(random.Random(3)))
    assert director.scene() == visualizer.Scene()
    seen = []
    quiet.during = lambda what: seen.append(director.scene())
    asyncio.run(call.receive(None, "name", "voice"))
    assert seen == [visualizer.Scene(face="listening")]


def test_dealt_words_show_an_envelope():
    assert directed(table(upto=Phase.WORDS))[0].scene() == visualizer.Scene(icon="envelope")


def test_texted_votes_show_how_many_are_in_and_never_whose():
    game = table(upto=Phase.VOTING)
    director, call, *_ = directed(game)
    assert director.scene().dots is None
    asyncio.run(call.say(script.vote_by_text()))
    assert (director.scene().icon, director.scene().dots) == ("question", (0, 4))
    game.record_vote("Ana", "Ben")
    assert director.scene().dots == (1, 4) and director.scene().name is None
    game.close_voting()
    assert director.scene().dots is None


@pytest.mark.parametrize("by_text", [False, True])
def test_round_or_vote_shows_two_ways_and_listens_to_everyone(by_text):
    """CHE-49: everyone shouts it at once, so no name goes on a card."""
    game = table(upto=Phase.DECISION)
    director, call, _, _ = directed(game)
    assert director.scene().face == "plain"
    asyncio.run(call.say(script.decision_prompt(by_text)))
    scene = director.scene()
    assert (scene.icon, scene.face, scene.name, scene.dots) == ("two ways", "listening", None, None)
    game.hear_decision(Choice.VOTE)
    game.close_decision()
    assert director.scene().icon != "two ways"


def test_listening_for_lets_vote_keeps_the_countdown_up():
    game = table(format=QUICK, upto=Phase.DISCUSSION)
    director, call, quiet, _ = directed(game)
    asyncio.run(call.say(script.discussion_start(game.format.discussion_seconds)))
    seen = []
    quiet.during = lambda what: seen.append(director.scene())
    asyncio.run(call.receive(None, "discussion", "voice"))
    assert seen[0].icon == "ring" and seen[0].name is None


@pytest.mark.parametrize("phase, kind, source, label, icon", [
    (Phase.CLUES, "clue", "voice", "Your clue", None),
    (Phase.CLUES, "clue", "text", "Say it or text it", None),
    (Phase.INTERROGATION, "explanation", "voice", "Question", None),
    (Phase.VOTING, "vote", "voice", "Your vote", "question"),
    (Phase.VOTING, "vote", "text", "Text your vote", "question"),
])
def test_a_players_turn_puts_their_name_on_a_card(phase, kind, source, label, icon):
    game = table(upto=phase)
    director, call, quiet, _ = directed(game)
    seen = []
    quiet.during = lambda what: seen.append(director.scene())
    asyncio.run(call.receive("Ben", kind, source))
    assert (seen[0].name, seen[0].label, seen[0].icon) == ("Ben", label, icon)
    assert director.scene().name is None  # the card goes once the turn is over


def test_between_turns_each_phase_has_its_own_look():
    assert directed(table(upto=Phase.CLUES))[0].scene() == visualizer.Scene()
    assert directed(table(upto=Phase.INTERROGATION))[0].scene().face == "thinking"
    assert directed(table(upto=Phase.DECISION))[0].scene().icon == "two ways"
    assert directed(table(upto=Phase.VOTING))[0].scene().icon == "question"


def test_a_player_who_left_gets_no_card():
    game = table(upto=Phase.CLUES)
    director, call, quiet, _ = directed(game)
    seen = []
    quiet.during = lambda what: seen.append(director.scene())
    asyncio.run(call.receive("Zed", "clue", "voice"))
    assert seen[0].name is None


def test_the_countdown_starts_when_the_host_says_go_and_runs_down():
    game = table(format=QUICK, upto=Phase.DISCUSSION)
    director, call, _, clock = directed(game)
    seconds = game.format.discussion_seconds
    assert director.scene() == visualizer.Scene()  # "Clues are in" comes first
    asyncio.run(call.say(script.last_round_done(1)))
    assert director.scene() == visualizer.Scene()
    asyncio.run(call.say(script.discussion_start(seconds)))
    start = director.scene()
    assert (start.icon, start.left, start.seconds, start.shake) == ("ring", 1.0, seconds, False)
    clock.now += seconds / 2
    assert director.scene().left == pytest.approx(0.5)
    clock.now += seconds / 2 - 3
    late = director.scene()
    assert late.seconds == 3 and late.shake
    clock.now += 60
    assert (director.scene().left, director.scene().seconds) == (0.0, 0)
    game.end_discussion()
    assert director.scene().icon == "question"


def test_the_reveal_goes_tick_then_suspense_then_exclamation_then_joy():
    game = table(upto=Phase.REVEAL)
    director, call, quiet, _ = directed(game)
    seen = {}
    quiet.during = lambda what: seen.setdefault(what, director.scene())
    start, name, rest = script.reveal_parts(game.result)

    async def run():
        await call.say(script.votes_in())
        await call.say("A story about clues.")
        for piece in (start, name, rest):
            await call.say(piece)
        await call.say(script.scoreboard(game.result.scores))
        await call.receive(None, "again", "voice")
    asyncio.run(run())
    assert seen[script.votes_in()].icon == "tick"
    assert seen["A story about clues."] == visualizer.Scene(face="suspicious", shake=True)
    assert seen[start] == visualizer.Scene(face="suspicious", shake=True)
    assert seen[name].icon == seen[rest].icon == "exclamation"
    assert (seen[name].face, seen[rest].face) == ("surprised", "happy")
    assert seen[script.scoreboard(game.result.scores)] == visualizer.Scene(face="happy", hop=True)
    assert seen[(None, "again", "voice")].icon == "again"


def test_the_drum_roll_is_a_waiting_dot_for_as_long_as_it_lasts():
    game = table(upto=Phase.REVEAL)
    director, call, quiet, _ = directed(game)
    seen = []

    async def effect(name):
        seen.append(director.scene())
    quiet.effect = effect
    asyncio.run(call.effect("drumroll"))
    asyncio.run(call.effect("reveal"))
    assert (seen[0].icon, seen[0].hold, seen[0].hush) == ("waiting", True, True)
    assert (seen[1].icon, seen[1].hold) == ("exclamation", False)


def test_a_deal_that_never_started_is_not_shown_as_a_reveal():
    game = table(upto=Phase.WORDS)
    game.remove_player(game.impostor)  # ends the game before a clue
    assert game.phase is Phase.REVEAL
    assert directed(game)[0].scene() == visualizer.Scene()


def test_goodbye_is_happy_after_a_game_and_sad_when_nobody_played():
    assert directed(table(upto=Phase.ENDED))[0].scene().face == "happy"
    game = Game(random.Random(3))
    game.end_session()
    assert directed(game)[0].scene().face == "sad"


def test_watching_passes_lines_and_answers_through_untouched():
    class Echo(Quiet):
        extra = "kept"

        async def receive(self, player, kind, source):
            return f"{player} {kind} {source}"
    director = Director(table(), Clock())
    echo = Echo()
    call = director.watch(echo)

    async def run():
        await call.say("Hello")
        return await call.receive("Ana", "clue", "voice")
    assert asyncio.run(run()) == "Ana clue voice"
    assert echo.said == ["Hello"] and call.extra == "kept"


def test_a_call_that_fails_does_not_leave_a_card_up():
    class Broken(Quiet):
        async def receive(self, player, kind, source):
            raise TimeoutError
    director = Director(table(), Clock())
    with pytest.raises(TimeoutError):
        asyncio.run(director.watch(Broken()).receive("Ana", "clue", "voice"))
    assert director.scene() == visualizer.Scene()


def test_every_scene_the_director_makes_can_be_drawn():
    painter = visualizer.Painter()
    for phase in Phase:
        scene = directed(table(upto=phase))[0].scene()
        assert scene.icon is None or scene.icon in visualizer.ICONS
        assert scene.face in visualizer.FACES
        painter.picture(visualizer.Mascot(480, 270, icon=scene.icon, grown=1.0), scene=scene)


def last_clue_in(names=NAMES, clues=("Um, cold.", "sticky", "chewy", None)):
    """A game whose first round has just been said, in speaking order."""
    game = table(names=names)
    for clue in clues:
        player = game.current_speaker
        game.record_clue(player, clue) if clue else game.skip_clue(player)
    return game


def test_after_a_round_everyones_clue_is_shown_for_a_moment():
    game = last_clue_in()
    director, call, _, clock = directed(game)
    assert director.scene().clues == ()
    asyncio.run(call.say(script.clues_heard(1, script.variety(game.pair))))
    shown = director.scene()
    assert shown.name is None and shown.clues == tuple(
        zip([clue["player"] for clue in game.clues], ["cold", "sticky", "chewy", "no clue"]))
    clock.now += 5.1
    assert director.scene().clues == ()


def test_the_clues_make_way_for_a_players_name():
    game = last_clue_in()
    director, call, quiet, _ = directed(game)
    asyncio.run(call.say(script.clues_heard(1, script.variety(game.pair))))
    seen = []
    quiet.during = lambda what: seen.append(director.scene())
    asyncio.run(call.receive("Ben", "explanation", "voice"))
    assert (seen[0].name, seen[0].clues) == ("Ben", ())


def test_with_nobody_questioned_the_clues_stay_up_into_the_decision_but_not_the_next_round():
    game = last_clue_in()
    director, call, *_ = directed(game)
    asyncio.run(call.say(script.clues_heard(1, script.variety(game.pair))))
    game.end_interrogation()
    assert game.phase is Phase.DECISION and len(director.scene().clues) == 4
    for name in NAMES:
        game.record_decision(name, Choice.CONTINUE)
    assert game.phase is Phase.CLUES and director.scene().clues == ()


def test_the_clues_never_cover_the_countdown():
    game = last_clue_in()
    director, call, *_ = directed(game)
    asyncio.run(call.say(script.clues_heard(1, script.variety(game.pair))))
    game.end_interrogation()
    for name in NAMES:
        game.record_decision(name, Choice.VOTE)
    asyncio.run(call.say(script.discussion_start(game.format.discussion_seconds)))
    assert director.scene().icon == "ring" and director.scene().clues == ()


def test_she_reacts_to_a_clue_the_same_way_whoever_gave_it():
    faces = {}
    for seed_name in NAMES:  # the same game, with a different Impostor each time
        game = table()
        game.impostor = seed_name
        director, call, quiet, clock = directed(game)
        quiet.effect = lambda name: asyncio.sleep(0)
        seen = faces.setdefault(seed_name, [])
        for _ in range(3):
            game.record_clue(game.current_speaker, "a clue")
            asyncio.run(call.effect("clue_in"))
            seen.append(director.scene().face)
            clock.now += 2
            assert director.scene() == visualizer.Scene()  # over before long
    assert len({tuple(seen) for seen in faces.values()}) == 1
    assert "plain" not in faces["Ana"]


def test_a_missed_clue_gets_a_look_until_the_next_player_is_asked():
    game = table()
    director, call, quiet, _ = directed(game)
    player = game.current_speaker
    game.skip_clue(player)
    asyncio.run(call.say(script.clue_skipped(player)))
    assert director.scene().face == "unimpressed"
    asyncio.run(call.say(script.your_turn(game.current_speaker)))
    assert director.scene().face == "plain"


def test_she_is_smug_as_she_asks_and_laughs_after_the_answers():
    game = last_clue_in()
    director, call, quiet, _ = directed(game)
    seen = []
    quiet.during = lambda what: seen.append(director.scene().face)
    asyncio.run(call.say("Cold? What did you mean?"))
    asyncio.run(call.say(script.comeback(1, script.variety(game.pair))))
    assert seen == ["smug", "laughing"]


def test_the_last_seconds_make_her_nervous():
    game = table(format=QUICK, upto=Phase.DISCUSSION)
    director, call, _, clock = directed(game)
    seconds = game.format.discussion_seconds
    asyncio.run(call.say(script.discussion_start(seconds)))
    assert director.scene().face == "plain"
    clock.now += seconds - 3
    assert director.scene().face == "nervous"


def test_a_big_groups_clues_come_a_few_at_a_time_and_nobody_is_left_out():
    names = NAMES + ["Eve"]
    game = last_clue_in(names, ("a", "b", "c", "d", "e"))
    director, call, _, clock = directed(game)
    asyncio.run(call.say(script.clues_heard(1, script.variety(game.pair))))
    first = director.scene().clues
    clock.now += 3.1
    second = director.scene().clues
    assert (len(first), len(second)) == (3, 2)
    assert [clue for _, clue in first + second] == ["a", "b", "c", "d", "e"]
    clock.now += 3
    assert director.scene().clues == ()


def test_a_tie_shows_the_countdown_once_the_host_has_said_so():
    game = table(upto=Phase.VOTING)
    a, b, c, d = game.players
    for voter, target in ((a, b), (b, a), (c, a), (d, b)):
        game.record_vote(voter, target)
    assert game.phase is Phase.TIEBREAK
    director, call, quiet, clock = directed(game)
    seen = []
    quiet.during = lambda what: seen.append(director.scene())
    asyncio.run(call.say(script.votes_in()))
    asyncio.run(call.say(script.tie_start(game.tied)))
    assert [scene.icon for scene in seen] == ["tick", None]
    clock.now += 10
    scene = director.scene()
    assert (scene.icon, scene.seconds, scene.face) == ("ring", 20, "suspicious")
    clock.now += 16
    assert director.scene().face == "nervous" and director.scene().shake
