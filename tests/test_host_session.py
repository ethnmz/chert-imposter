import asyncio
from unittest.mock import AsyncMock

import pytest

import game
from facetime.host import direct, host_session, play, welcome

needs_game = pytest.mark.skipif(not hasattr(game, "Game"), reason="requires CHE-17 Game")
pytestmark = pytest.mark.asyncio


def counting(state):
    """An act like GameSession.run that records how many changes it applied."""
    inner = direct(state)
    calls = []

    async def act(fn):
        calls.append(fn)
        return await inner(fn)
    return act, calls


def script(state, again="no"):
    names = iter(["Hey, I'm Ana", "Ben", "it's Cy"])

    def reply(player, kind, source):
        if kind == "count":
            return "three of us"
        if kind == "name":
            return next(names)
        if kind == "confirmation":
            return "Yeah"
        if kind == "decision":
            return "let's guess the imposter"
        if kind == "vote":
            return "I vote for Ana" if player != "Ana" else "Ben"
        if kind == "again":
            return again
        return "sweet" if kind == "clue" else "it's sugary"
    return reply


@needs_game
async def test_host_session_runs_one_game_through_act_and_ends():
    state = game.Game()
    act, calls = counting(state)
    call = AsyncMock()
    call.receive.side_effect = script(state)

    async def words(g, c, a):
        await a(lambda x: x.close_confirmations())
    pair = AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum"))
    questions = AsyncMock(return_value=[{"player": "Ana", "question": "Ana, why that clue?"}])

    result = await host_session(state, call, questions=questions, pick_pair=pair,
                                deliver_words=words, act=act, sleep=AsyncMock())
    assert state.players == ["Ana", "Ben", "Cy"]
    assert result.votes and result.outcome in ("crew_wins", "impostor_wins")
    assert state.phase == game.Phase.ENDED
    assert len(calls) > 10
    assert "heading out" in call.say.await_args.args[0]


@needs_game
async def test_host_session_play_again_starts_second_game():
    state = game.Game()
    answers = iter(["play again", "we're done"])
    call = AsyncMock()
    base = script(state)
    call.receive.side_effect = lambda p, k, s: next(answers) if k == "again" else base(p, k, s)

    async def words(g, c, a):
        await a(lambda x: x.close_confirmations())
    pair = AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum"))
    recap = AsyncMock()
    result = await host_session(state, call, questions=AsyncMock(return_value=[]),
                                pick_pair=pair, deliver_words=words, recap=recap,
                                sleep=AsyncMock())
    assert result.game_number == 2 and pair.await_count == 2
    said = [c.args[0] for c in call.say.await_args_list]
    assert said.count(game.script.rules(state.format)) == 1  # not again on a rematch (CHE-35)
    assert "Game 2. New words." in said
    assert recap.await_count == 2
    assert "recap" in call.say.await_args.args[0]


@needs_game
async def test_welcome_gives_up_without_a_count():
    state = game.Game()
    call = AsyncMock()
    call.receive.return_value = "lots"
    assert not await welcome(state, call)
    assert state.players == []


@needs_game
async def test_text_clue_landing_first_makes_late_voice_clue_a_no_op():
    state = game.Game()
    for name in ("Ana", "Ben", "Cy"):
        state.add_player(name)
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    state.close_confirmations()
    first = state.current_speaker
    inner = direct(state)
    raced = []

    async def act(fn):
        if not raced:
            # iMessage fallback for the same player is applied just before the voice clue.
            raced.append(True)
            state.record_clue(first, "texted", source="text")
        return await inner(fn)

    call = AsyncMock()
    call.receive.side_effect = script(state)
    await play(state, call, AsyncMock(return_value=[]), AsyncMock(), act=act)
    round1 = [c for c in state.result.clues if c["round"] == 1]
    assert [c["player"] for c in round1].count(first) == 1
    assert next(c for c in round1 if c["player"] == first)["source"] == "text"


@needs_game
async def test_roster_players_are_read_back_and_confirmed():
    state = game.Game()
    for name in ("Ana", "Ben", "Cy"):
        state.add_player(name)
    call = AsyncMock()
    call.receive.return_value = "yes"
    assert await welcome(state, call)
    prompt = call.receive.await_args_list[0]
    assert prompt.args[:2] == (None, "again")
    assert "Did I get everyone?" in call.say.await_args_list[0].args[0]


@needs_game
async def test_wrong_roster_ends_the_session_without_a_game():
    state = game.Game()
    for name in ("Ana", "Ben", "Cy"):
        state.add_player(name)
    call = AsyncMock()
    call.receive.return_value = "no"
    pair = AsyncMock()
    assert await host_session(state, call, pick_pair=pair, deliver_words=AsyncMock()) is None
    pair.assert_not_awaited()
    assert state.phase == game.Phase.ENDED


@needs_game
async def test_resume_in_words_phase_closes_confirmations_and_plays():
    state = game.Game()
    for name in ("Ana", "Ben", "Cy"):
        state.add_player(name)
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    call = AsyncMock()
    call.receive.side_effect = script(state)
    pair, words = AsyncMock(), AsyncMock()
    result = await host_session(state, call, pick_pair=pair, deliver_words=words,
                                questions=AsyncMock(return_value=[]), sleep=AsyncMock())
    pair.assert_not_awaited() and words.assert_not_awaited()
    assert result.game_number == 1 and state.phase == game.Phase.ENDED


@needs_game
async def test_ended_game_is_not_replayed():
    state = game.Game()
    state.end_session()
    call = AsyncMock()
    await host_session(state, call, pick_pair=AsyncMock(), deliver_words=AsyncMock())
    call.say.assert_not_awaited()


@needs_game
async def test_resume_mid_round_asks_the_current_speaker_not_the_first():
    state = game.Game()
    for name in ("Ana", "Ben", "Cy"):
        state.add_player(name)
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    state.close_confirmations()
    first = state.current_speaker
    state.record_clue(first, "sweet")  # the host crashed after the first clue
    call = AsyncMock()
    call.receive.side_effect = script(state)
    await play(state, call, AsyncMock(return_value=[]), AsyncMock())
    said = [c.args[0] for c in call.say.await_args_list]
    assert not any("you're first" in line for line in said[:1])
    asked = [c.args[0] for c in call.receive.await_args_list if c.args[1] == "clue"]
    assert first not in asked[:2]


@needs_game
async def test_resume_in_discussion_restarts_the_timer():
    state = game.Game()
    for name in ("Ana", "Ben", "Cy"):
        state.add_player(name)
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    state.close_confirmations()
    for name in list(state.order):
        state.record_clue(name, "sweet")
    state.end_interrogation()
    for name in state.players:
        state.record_decision(name, game.Choice.VOTE)
    assert state.phase == game.Phase.DISCUSSION
    restored = game.Game.from_dict(state.to_dict())  # the host restarted here
    call = AsyncMock()
    call.receive.side_effect = script(restored)
    timer = AsyncMock()
    result = await play(restored, call, AsyncMock(return_value=[]), timer)
    assert [c.args[0] for c in timer.await_args_list] == [50, 10]
    assert result.votes



def restored_after_clues():
    """A first round with every clue in, saved and reloaded as after a host restart."""
    state = lobby("Ana", "Ben", "Cy")
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    state.close_confirmations()
    for name in list(state.order):
        state.record_clue(name, "sweet")
    assert state.phase == game.Phase.INTERROGATION
    return state


@needs_game
async def test_resume_in_interrogation_asks_only_who_hasnt_answered_then_carries_on():
    state = restored_after_clues()
    state.record_interrogation("Ana", "Why sweet?", "it's sugary")  # restart after Ana
    restored = game.Game.from_dict(state.to_dict())
    call = AsyncMock()
    call.receive.side_effect = script(restored)
    questions = AsyncMock(return_value=[{"player": "Ana", "question": "Why sweet?"},
                                        {"player": "Ben", "question": "And you, Ben?"}])

    result = await host_session(restored, call, pick_pair=AsyncMock(), deliver_words=AsyncMock(),
                                questions=questions, sleep=AsyncMock())

    asked = [c.args[0] for c in call.receive.await_args_list if c.args[1] == "explanation"]
    assert asked == ["Ben"]
    assert [(i["player"], i["round"]) for i in result.interrogations] == [("Ana", 1), ("Ben", 1)]
    assert game.script.decision_prompt() in said_by(call)
    assert result.votes and restored.phase == game.Phase.ENDED


async def silent(player, kind, source):
    await asyncio.Event().wait()


@needs_game
async def test_resume_in_decision_asks_again_and_keeps_what_came_in_before():
    """CHE-33, CHE-49: after a restart the question is asked again, and the texts and
    voices from before it still count."""
    state = restored_after_clues()
    state.end_interrogation()
    state.record_decision("Ana", game.Choice.VOTE)  # texted before the restart
    state.hear_decision(game.Choice.VOTE)  # and someone shouted it
    restored = game.Game.from_dict(state.to_dict())
    call = AsyncMock()
    reply, shouted = script(restored), ["another round"]

    async def receive(player, kind, source):
        if kind != "decision":
            return reply(player, kind, source)
        if shouted:
            return shouted.pop()
        await asyncio.Event().wait()  # then nothing more is said
    call.receive.side_effect = receive

    result = await host_session(restored, call, pick_pair=AsyncMock(), deliver_words=AsyncMock(),
                                questions=AsyncMock(return_value=[]), sleep=AsyncMock())

    said = said_by(call)
    assert said.index(game.script.decision_prompt()) < said.index(game.script.decision_result(False))
    assert result.rounds == 1 and result.votes  # 2 votes from before beat the 1 round heard now


@needs_game
async def test_resume_in_decision_with_texting_ends_once_everyone_has_texted():
    from facetime.host import DECISION_SECONDS

    state = restored_after_clues()
    state.end_interrogation()
    restored = game.Game.from_dict(state.to_dict())
    call = AsyncMock()
    call.receive.side_effect = silent  # nobody speaks
    spent = []

    async def sleep(seconds):
        spent.append(seconds)
        for name in restored.players:
            restored.record_decision(name, game.Choice.CONTINUE)

    async def say(text):
        if text == game.script.decision_result(True):
            raise Decided
    call.say.side_effect = say
    with pytest.raises(Decided):
        await play(restored, call, AsyncMock(return_value=[]), sleep, text_votes=True)
    assert game.script.decision_prompt(by_text=True) in said_by(call)
    assert restored.phase == game.Phase.CLUES and restored.round == 2
    assert spent == [DECISION_SECONDS]


def lobby(*names):
    state = game.Game()
    for name in names:
        state.add_player(name)
    return state


def roster_script(state):
    base = script(state)
    return lambda p, k, s: "yes" if k == "again" and state.phase == game.Phase.LOBBY else base(p, k, s)


@needs_game
async def test_a_deal_ended_by_a_failed_text_is_dealt_again_not_revealed():
    state = lobby("Ana", "Ben", "Cy")
    call = AsyncMock()
    call.receive.side_effect = roster_script(state)
    deals = []

    async def words(g, c, a):
        deals.append(g.game_number)
        if len(deals) == 1:  # the Impostor couldn't be texted: the game ends unplayed
            gone = g.impostor
            await a(lambda x: (x.remove_player(gone), x.add_player(gone)))
        else:
            await a(lambda x: x.close_confirmations())
    pair = AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum"))
    story, recap = AsyncMock(return_value="A story."), AsyncMock()

    result = await host_session(state, call, questions=AsyncMock(return_value=[]),
                                pick_pair=pair, deliver_words=words, story=story, recap=recap,
                                sleep=AsyncMock())
    said = [c.args[0] for c in call.say.await_args_list]
    assert said.count(game.script.redeal()) == 1
    assert len(deals) == 2 and pair.await_count == 2
    assert story.await_count == 1 and recap.await_count == 1  # only the played game
    assert "left the call" not in " ".join(said)
    assert result.votes and sorted(state.players) == ["Ana", "Ben", "Cy"]


@needs_game
async def test_the_host_gives_up_when_every_deal_fails():
    from facetime.host import CANNOT_TEXT, MAX_REDEALS

    state = lobby("Ana", "Ben", "Cy")
    call = AsyncMock()
    call.receive.side_effect = roster_script(state)

    async def words(g, c, a):  # Cy can never be texted, and two can't play
        await a(lambda x: (x.remove_player("Cy"), x.add_player("Cy")))
    pair = AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum"))
    story = AsyncMock()

    result = await host_session(state, call, pick_pair=pair, deliver_words=words, story=story,
                                recap=AsyncMock(), sleep=AsyncMock())
    said = [c.args[0] for c in call.say.await_args_list]
    assert pair.await_count == MAX_REDEALS + 1
    assert CANNOT_TEXT in said and story.await_count == 0
    assert result is None and state.phase == game.Phase.ENDED


@needs_game
async def test_after_the_third_round_the_host_says_it_was_the_last_and_skips_the_question():
    state = lobby("Ana", "Ben", "Cy")
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    state.close_confirmations()
    call = AsyncMock()
    base = script(state)
    call.receive.side_effect = (
        lambda p, k, s: "another round" if k == "decision" else base(p, k, s))

    await play(state, call, AsyncMock(return_value=[]), AsyncMock())
    said = [c.args[0] for c in call.say.await_args_list]
    assert said.count(game.script.decision_prompt()) == game.MAX_ROUNDS - 1
    last = said.index(game.script.last_round_done())
    assert said[last + 1] == game.script.discussion_start(game.DISCUSSION_SECONDS)
    assert state.round == game.MAX_ROUNDS


@needs_game
async def test_a_quick_game_plays_one_round_then_up_to_sixty_seconds_of_talk():
    state = game.Game(format=game.QUICK)
    call = AsyncMock()
    call.receive.side_effect = script(state)
    timer = AsyncMock()

    async def words(g, c, a):
        await a(lambda x: x.close_confirmations())
    pair = AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum"))

    result = await host_session(state, call, pick_pair=pair, deliver_words=words, sleep=timer)
    said = [c.args[0] for c in call.say.await_args_list]
    assert game.script.rules(game.QUICK) in said and game.script.RULES not in said
    assert game.script.decision_prompt() not in said
    assert game.script.last_round_done(1) in said
    assert game.script.discussion_start(60) in said
    assert [c.args[0] for c in timer.await_args_list] == [50, 10]
    assert result.rounds == 1 and result.format == "quick" and result.votes
    assert game.script.play_again_prompt() not in said  # one game per call
    assert said[-1] == game.script.call_back(recap=False)
    assert state.phase == game.Phase.ENDED and pair.await_count == 1


@needs_game
async def test_the_recap_goes_out_before_the_winner_card(monkeypatch):
    import facetime.camera

    order = []

    async def card(room, result):
        order.append("card")
    monkeypatch.setattr(facetime.camera, "show_winner", card)
    state = game.Game(format=game.QUICK)
    call = AsyncMock()
    call.receive.side_effect = script(state)

    async def words(g, c, a):
        await a(lambda x: x.close_confirmations())

    async def recap():
        order.append("recap")
    await host_session(state, call, pick_pair=AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum")),
                       deliver_words=words, recap=recap, room=object(), sleep=AsyncMock())
    said = [c.args[0] for c in call.say.await_args_list]
    assert order == ["recap", "card"]
    assert said[-1] == game.script.call_back(recap=True)


@needs_game
async def test_a_full_game_still_asks_to_play_again():
    state = game.Game(format=game.FULL)
    call = AsyncMock()
    call.receive.side_effect = script(state)

    async def words(g, c, a):
        await a(lambda x: x.close_confirmations())
    recap = AsyncMock()
    await host_session(state, call, pick_pair=AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum")),
                       deliver_words=words, recap=recap, sleep=AsyncMock())
    said = [c.args[0] for c in call.say.await_args_list]
    assert game.script.play_again_prompt() in said and said[-1] == game.script.goodbye()
    assert recap.await_count == 1


def joining(state, at):
    """A sleep that adds players at set moments, as texted check-ins would."""
    clock = {"now": 0.0}

    async def sleep(seconds):
        clock["now"] += seconds
        for moment, name in list(at):
            if moment <= clock["now"]:
                at.remove((moment, name))
                state.add_player(name)
    return sleep


@needs_game
async def test_players_check_in_by_text_and_no_names_are_asked_by_voice():
    state = game.Game()
    call = AsyncMock()
    sleep = joining(state, [(2, "Ana"), (4, "Ben"), (6, "Cy")])

    assert await welcome(state, call, checkin=True, sleep=sleep)

    said = [c.args[0] for c in call.say.await_args_list]
    assert said[0] == game.script.text_your_name()
    assert "I've got Ana, Ben and Cy" in said[1]
    assert said[-1] == game.script.rules(state.format)
    call.receive.assert_not_awaited()


@needs_game
@pytest.mark.parametrize("veterans, skipped", [
    (("ana", "Ben", "Cy", "Dee"), True),  # everyone has played before
    (("Ana", "Ben"), False),  # Cy is new
    ((), False),
])
async def test_the_rules_are_skipped_only_when_everyone_has_played(veterans, skipped):
    state = game.Game()
    call = AsyncMock()
    sleep = joining(state, [(2, "Ana"), (4, "Ben"), (6, "Cy")])

    assert await welcome(state, call, checkin=True, sleep=sleep, veterans=veterans)

    expected = game.script.rules_known() if skipped else game.script.rules(state.format)
    assert call.say.await_args_list[-1].args[0] == expected


@needs_game
async def test_check_in_reminds_once_then_starts_with_whoever_texted():
    state = game.Game()
    call = AsyncMock()
    sleep = joining(state, [(1, "Ana"), (2, "Ben"), (30, "Cy")])

    assert await welcome(state, call, checkin=True, sleep=sleep)

    said = [c.args[0] for c in call.say.await_args_list]
    assert said[1] == game.script.still_waiting(["Ana", "Ben"])
    assert said.count(said[1]) == 1
    assert "I've got Ana, Ben and Cy" in said[2]


@needs_game
async def test_too_few_check_ins_ends_the_session_without_a_game():
    state = game.Game()
    call = AsyncMock()
    pick = AsyncMock()

    result = await host_session(state, call, pick_pair=pick, deliver_words=AsyncMock(),
                                checkin=True, sleep=joining(state, [(1, "Ana")]))

    assert result is None and state.phase == game.Phase.ENDED
    pick.assert_not_awaited()
    assert call.say.await_args_list[-1].args[0] == game.script.too_few_checked_in(1, 3)


# ---- shorter waits at the reveal and exit (CHE-26) ----------------------------------


def timeline(state):
    """A call whose say() yields to the event loop, like real speech, and logs it."""
    events = []
    call = AsyncMock()
    call.receive.side_effect = script(state)

    async def say(text):
        events.append(("say", text))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        events.append(("said", text))
    call.say.side_effect = say
    return call, events


async def quick_session(monkeypatch, *, story=None, recap=None, room=None, box=None):
    import facetime.camera

    state = game.Game(format=game.QUICK)
    call, events = timeline(state)
    if box is not None:
        box[0] = events

    async def card(room, result):
        events.append(("card", "start"))
        for _ in range(5):  # outlasts the goodbye, like the real 10 s card
            await asyncio.sleep(0)
        events.append(("card", "end"))
    monkeypatch.setattr(facetime.camera, "show_winner", card)

    async def words(g, c, a):
        await a(lambda x: x.close_confirmations())
    pair = AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum"))
    await host_session(state, call, pick_pair=pair, deliver_words=words, story=story,
                       recap=recap, room=room, sleep=AsyncMock())
    return state, events


@needs_game
async def test_the_story_is_written_once_while_players_vote(monkeypatch):
    events_ref = {}

    async def story(result):
        events_ref["events"].append(("story", "start"))
        await asyncio.sleep(0)
        return "A story."

    import facetime.camera
    state = game.Game(format=game.QUICK)
    call, events = timeline(state)
    events_ref["events"] = events

    async def words(g, c, a):
        await a(lambda x: x.close_confirmations())
    await host_session(state, call, pick_pair=AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum")),
                       deliver_words=words, story=story, sleep=AsyncMock())
    votes_in = events.index(("say", game.script.votes_in()))
    said = events.index(("said", game.script.votes_in()))
    assert events.index(("story", "start")) < votes_in  # CHE-41: ready by the last vote
    assert events.index(("say", "A story.")) > said
    assert [e for e in events if e[0] == "story"] == [("story", "start")]  # written once


@needs_game
async def test_the_recap_goes_out_after_the_reveal_while_the_scores_are_read(monkeypatch):
    sent, sent_at = [], {}

    async def recap():
        sent_at["start"] = len(events_box[0])
        sent.append("start")
        await asyncio.sleep(0)
        sent.append("done")

    events_box = [[]]
    state, events = await quick_session(monkeypatch, recap=recap, box=events_box)
    said = [text for kind, text in events if kind == "say"]
    facts = said.index(game.script.reveal_parts(state.result)[-1])
    scores = said.index(game.script.scoreboard(state.result.scores))
    assert scores == facts + 1
    assert sent == ["start", "done"]
    # Sent while the scores are read, not after.
    assert sent_at["start"] <= events.index(("said", game.script.scoreboard(state.result.scores)))


@needs_game
async def test_the_recap_never_goes_out_before_the_impostor_is_named(monkeypatch):
    order = []

    async def recap():
        order.append("recap")

    state = game.Game(format=game.QUICK)
    call, events = timeline(state)
    original = call.say.side_effect

    async def say(text):
        order.append(text)
        await original(text)
    call.say.side_effect = say

    async def words(g, c, a):
        await a(lambda x: x.close_confirmations())
    await host_session(state, call, pick_pair=AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum")),
                       deliver_words=words, recap=recap, sleep=AsyncMock())
    assert order.index("recap") > order.index(game.script.reveal_parts(state.result)[-1])


@needs_game
async def test_the_winner_card_stays_up_during_the_goodbye(monkeypatch):
    state, events = await quick_session(monkeypatch, recap=AsyncMock(), room=object())
    line = game.script.call_back(recap=True)
    # The card goes up as the goodbye starts, not 10 s before it.
    assert events.index(("say", line)) < events.index(("card", "start")) < events.index(("said", line))
    assert events[-1] == ("card", "end")  # the session still waits for the card


@needs_game
async def test_the_winner_card_is_shown_during_play_again_in_a_full_game(monkeypatch):
    import facetime.camera

    shown = []

    async def card(room, result):
        shown.append(result.game_number)
    monkeypatch.setattr(facetime.camera, "show_winner", card)
    state = game.Game()
    call, events = timeline(state)

    async def words(g, c, a):
        await a(lambda x: x.close_confirmations())
    await host_session(state, call, pick_pair=AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum")),
                       deliver_words=words, room=object(), sleep=AsyncMock())
    assert shown == [1]
    assert ("say", game.script.play_again_prompt()) in events


# ---- discussion: any player can call the vote, 60 s cap (CHE-26) -----------


def in_discussion():
    state = lobby("Ana", "Ben", "Cy")
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    state.close_confirmations()
    for name in list(state.order):
        state.record_clue(name, "sweet")
    state.end_interrogation()
    state.hear_decision(game.Choice.VOTE)  # guess: a tie or silence means another round
    state.close_decision()
    assert state.phase == game.Phase.DISCUSSION
    return state


async def forever(*_):
    await asyncio.Event().wait()


def talk(state, heard):
    """A call where discussion speech is `heard` in order, then silence."""
    base, lines = script(state), iter(heard)

    async def reply(p, k, s):
        if k != "discussion":
            return base(p, k, s)
        line = next(lines, None)
        if line is None:
            await forever()
        return line
    return reply


@needs_game
async def test_saying_lets_vote_starts_the_vote_before_the_cap():
    state = in_discussion()
    call = AsyncMock()
    call.receive.side_effect = talk(state, ["I think it's Ben", "hmm", "okay let's vote"])

    result = await asyncio.wait_for(  # the cap never runs out: only the voice can end it
        play(state, call, AsyncMock(return_value=[]), forever), 5)
    said = [c.args[0] for c in call.say.await_args_list]
    assert game.script.discussion_end(called=True) in said
    assert game.script.discussion_warning(10) not in said
    assert result.votes
    heard = [c.args for c in call.receive.await_args_list if c.args[1] == "discussion"]
    assert heard[0] == (None, "discussion", "voice")  # anyone may call it, by voice
    assert len(heard) == 3


@needs_game
async def test_a_texted_vote_ends_the_discussion():
    state = in_discussion()
    call = AsyncMock()
    call.receive.side_effect = talk(state, [])

    async def texted_vote():
        await asyncio.sleep(0)
        state.end_discussion()  # imessage.play.handle_text on a VOTE text

    host = asyncio.ensure_future(play(state, call, AsyncMock(return_value=[]), forever))
    await texted_vote()
    result = await asyncio.wait_for(host, 5)
    said = [c.args[0] for c in call.say.await_args_list]
    assert game.script.discussion_end(called=True) in said
    assert said.count(game.script.discussion_end(called=True)) == 1
    assert result.votes


@needs_game
async def test_talk_without_a_vote_call_runs_to_the_cap():
    state = in_discussion()
    call = AsyncMock()
    call.receive.side_effect = talk(state, ["it's Ben", "no way, Cy", "I'm not ready to vote"])
    timer = AsyncMock()

    result = await play(state, call, AsyncMock(return_value=[]), timer)
    said = [c.args[0] for c in call.say.await_args_list]
    assert [c.args[0] for c in timer.await_args_list] == [50, 10]
    start = said.index(game.script.discussion_start(60))
    assert said[start + 1:start + 3] == [game.script.discussion_warning(10),
                                         game.script.discussion_end(called=False)]
    assert result.votes


@needs_game
async def test_a_vote_called_in_the_last_ten_seconds_still_counts():
    state = in_discussion()
    call = AsyncMock()
    timer_calls = []

    async def timer(seconds):
        timer_calls.append(seconds)
        if seconds == 50:
            return  # the first stretch runs out with no call
        await forever()

    async def reply(p, k, s):
        if k != "discussion":
            return script(state)(p, k, s)
        if game.script.discussion_warning(10) in [c.args[0] for c in call.say.await_args_list]:
            return "let's vote"
        return await forever()
    call.receive.side_effect = reply

    await asyncio.wait_for(play(state, call, AsyncMock(return_value=[]), timer), 5)
    said = [c.args[0] for c in call.say.await_args_list]
    assert timer_calls == [50, 10]
    start = said.index(game.script.discussion_start(60))
    assert said[start + 1:start + 3] == [game.script.discussion_warning(10),
                                         game.script.discussion_end(called=True)]


@needs_game
async def test_a_broken_listener_falls_back_to_the_cap():
    state = in_discussion()
    call = AsyncMock()
    base = script(state)

    def reply(p, k, s):
        if k == "discussion":
            raise RuntimeError("Another turn is already active")
        return base(p, k, s)
    call.receive.side_effect = reply
    ran_out = []

    async def timer(seconds):
        for _ in range(5):  # outlast the failing listener
            await asyncio.sleep(0)
        ran_out.append(seconds)

    await play(state, call, AsyncMock(return_value=[]), timer)
    said = [c.args[0] for c in call.say.await_args_list]
    assert ran_out == [50, 10]  # the talk ran its full length
    assert game.script.discussion_end(called=False) in said


# ---- texted votes (CHE-29) ---------------------------------------------------


def in_voting():
    state = in_discussion()
    state.end_discussion()
    return state


def said_by(call):
    return [c.args[0] for c in call.say.await_args_list]


def texting(state, at):
    """A sleep that records votes at set moments, as the text poller would."""
    clock = {"now": 0.0}

    async def sleep(seconds):
        clock["now"] += seconds
        for moment, voter, target in list(at):
            if moment <= clock["now"]:
                at.remove((moment, voter, target))
                state.record_vote(voter, target)
    sleep.clock = clock
    return sleep


@needs_game
async def test_texted_votes_are_never_asked_for_out_loud_and_end_when_all_are_in():
    state, call = in_voting(), AsyncMock()
    sleep = texting(state, [(2, "Ana", "Ben"), (3, "Ben", "Ana"), (4, "Cy", "Ben")])

    result = await play(state, call, sleep=sleep, text_votes=True)

    call.receive.assert_not_awaited()
    said = said_by(call)
    assert said[:2] == [game.script.vote_by_text(), game.script.votes_in()]
    assert sleep.clock["now"] == 4  # no waiting once the last vote lands
    assert result.votes == {"Ana": "Ben", "Ben": "Ana", "Cy": "Ben"}


@needs_game
async def test_a_missing_text_vote_gets_one_reminder_then_counts_as_an_abstention():
    from facetime.host import VOTE_SECONDS

    state, call = in_voting(), AsyncMock()
    sleep = texting(state, [(2, "Ana", "Ben"), (3, "Ben", "Cy")])

    result = await play(state, call, sleep=sleep, text_votes=True)

    said = said_by(call)
    assert said.count(game.script.waiting_for_votes(["Cy"])) == 1
    assert sleep.clock["now"] >= VOTE_SECONDS
    assert result.votes == {"Ana": "Ben", "Ben": "Cy"}


@needs_game
async def test_nobody_hears_a_vote_until_voting_is_over():
    state, call = in_voting(), AsyncMock()
    sleep = texting(state, [(2, "Ana", "Ben"), (3, "Ben", "Ana"), (20, "Cy", "Ben")])

    result = await play(state, call, sleep=sleep, text_votes=True)

    said = said_by(call)
    before = said[:said.index(game.script.votes_in())]
    assert before and not any("voted for" in line or "Ben" in line for line in before)
    who = said.index("Ana and Cy voted for Ben. Ben voted for Ana.")
    assert said.index(game.script.votes_in()) < who
    assert tuple(said[who + 1:who + 4]) == game.script.reveal_parts(result)


@needs_game
async def test_a_called_vote_moves_straight_to_texted_votes():
    state, call = in_discussion(), AsyncMock()
    call.receive.side_effect = talk(state, ["let's vote"])

    async def sleep(seconds):
        if state.phase == game.Phase.VOTING:
            for voter, target in (("Ana", "Ben"), ("Ben", "Ana"), ("Cy", "Ana")):
                state.record_vote(voter, target)
        else:
            await forever()
    await asyncio.wait_for(play(state, call, sleep=sleep, text_votes=True), 5)
    said = said_by(call)
    assert said[said.index("Vote called.") + 1] == game.script.vote_by_text()
    assert {c.args[1] for c in call.receive.await_args_list} == {"discussion"}


# ---- "round or vote?" shouted out, texts count too (CHE-49) -------------------------


class Decided(Exception):
    pass


def in_decision(*names):
    """A first round waiting on its last clue, so `play` reaches the decision next."""
    state = lobby(*(names or ("Ana", "Ben", "Cy")))
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    state.close_confirmations()
    for name in list(state.order)[:-1]:
        state.record_clue(name, "sweet")
    return state


async def decide(state, heard=(), texts=(), text_votes=True):
    """Play from the last clue until the host announces the decision.

    `heard`: what the call's listener transcribes during the window, in order; then
    silence. `texts`: (player, text) that arrive during the window.
    """
    from imessage.play import parse_choice

    spoken = list(heard)
    waits = []

    async def sleep(seconds):
        waits.append(seconds)
        if state.phase == game.Phase.DECISION:
            for player, text in texts:
                state.record_decision(player, parse_choice(text))
        for _ in range(len(spoken) + 3):  # the listener gets its turn during the window
            await asyncio.sleep(0)

    async def receive(player, kind, source):
        if kind == "clue":
            return "sweet"
        if kind == "decision" and spoken:
            return spoken.pop(0)
        await asyncio.Event().wait()

    async def say(text):
        if text in (game.script.decision_result(True), game.script.decision_result(False)):
            raise Decided
    call = AsyncMock()
    call.say.side_effect = say
    call.receive.side_effect = receive
    with pytest.raises(Decided):
        await play(state, call, AsyncMock(return_value=[]), sleep=sleep, text_votes=text_votes)
    return call, waits


def decision_turns(call):
    return [c.args for c in call.receive.await_args_list if c.args[1] == "decision"]


@needs_game
async def test_round_or_vote_is_asked_once_and_everyone_shouts_it():
    from facetime.host import DECISION_SECONDS

    state = in_decision()
    call, waits = await decide(state, heard=["Round!", "another round", "vote"])

    said = said_by(call)
    assert said.count(game.script.decision_prompt(by_text=True)) == 1
    assert not any("round or guess?" in line.lower() for line in said)  # nobody is singled out
    assert all(player is None and source == "voice" for player, _, source in decision_turns(call))
    assert said[-1] == game.script.decision_result(True)
    assert state.phase == game.Phase.CLUES and state.round == 2
    assert DECISION_SECONDS in waits and DECISION_SECONDS == 5
    effects = [c.args[0] for c in call.effect.await_args_list]
    assert effects[effects.index("decide"):].count("clue_in") == 3  # a pop for each


@needs_game
async def test_more_votes_than_rounds_goes_to_the_discussion():
    state = in_decision()
    call, _ = await decide(state, heard=["vote", "let's vote", "one more round"])
    assert said_by(call)[-1] == game.script.decision_result(False)
    assert state.phase == game.Phase.DISCUSSION


@needs_game
async def test_silence_means_another_round():
    state = in_decision()
    call, _ = await decide(state, heard=["um", "what's for dinner"])
    assert said_by(call)[-1] == game.script.decision_result(True)
    assert state.phase == game.Phase.CLUES


@needs_game
async def test_a_tie_means_another_round():
    state = in_decision()
    call, _ = await decide(state, heard=["vote!"], texts=[("Ana", "ROUND")])
    assert state.phase == game.Phase.CLUES and state.round == 2


@needs_game
async def test_voices_and_texts_are_counted_together():
    state = in_decision()
    call, _ = await decide(state, heard=["round", "round, round!"],
                           texts=[("Ana", "VOTE"), ("Ben", "VOTE")])
    assert state.phase == game.Phase.CLUES  # 3 rounds heard beat 2 texted votes


@needs_game
async def test_without_texting_the_host_still_asks_once_out_loud():
    state = in_decision()
    call, _ = await decide(state, heard=["let's vote"], text_votes=False)
    said = said_by(call)
    assert game.script.decision_prompt() in said and "text" not in game.script.decision_prompt()
    assert state.phase == game.Phase.DISCUSSION


@needs_game
async def test_the_window_ends_as_soon_as_everyone_has_texted():
    from facetime.host import collect_decisions

    state = in_decision()
    state.record_clue(state.current_speaker, "sweet")
    state.end_interrogation()
    call = AsyncMock()
    call.receive.side_effect = silent

    async def never(seconds):
        for name in state.players:
            state.record_decision(name, game.Choice.VOTE)
        await asyncio.Event().wait()
    await asyncio.wait_for(collect_decisions(state, call, sleep=never, by_text=True, poll=0.01), 2)
    assert state.phase == game.Phase.DISCUSSION


@needs_game
async def test_a_broken_listener_still_lets_the_texts_decide():
    from facetime.host import collect_decisions

    state = in_decision()
    state.record_clue(state.current_speaker, "sweet")
    state.end_interrogation()
    call = AsyncMock()
    call.receive.side_effect = RuntimeError("speech-to-text is down")

    async def sleep(seconds):
        state.record_decision("Ana", game.Choice.VOTE)
    await collect_decisions(state, call, sleep=sleep, by_text=True)
    state.close_decision()
    assert state.phase == game.Phase.DISCUSSION


# ---- repeating an unfinished reveal (CHE-45) --------------------------------


def counted_then_restarted():
    """Votes counted, then the host died before finishing the reveal."""
    state = in_voting()
    for voter, target in (("Ana", "Ben"), ("Ben", "Ana"), ("Cy", "Ben")):
        state.record_vote(voter, target)
    assert state.phase == game.Phase.REVEAL
    return game.Game.from_dict(state.to_dict()), dict(state.scores)


@needs_game
async def test_a_restart_before_the_reveal_repeats_it_with_the_saved_votes():
    restored, scores = counted_then_restarted()
    call = AsyncMock()
    call.receive.side_effect = script(restored)
    pair, recap = AsyncMock(), AsyncMock()

    result = await host_session(restored, call, pick_pair=pair, deliver_words=AsyncMock(),
                                story=AsyncMock(return_value=""), recap=recap, sleep=AsyncMock())

    said = said_by(call)
    assert said[0] == game.script.back_for_reveal()
    assert game.script.vote_by_text() not in said  # nobody votes again
    assert not any(c.args[1] == "vote" for c in call.receive.await_args_list)
    assert "Ana and Cy voted for Ben. Ben voted for Ana." in said
    assert game.script.scoreboard(scores) in said
    assert result.votes == {"Ana": "Ben", "Ben": "Ana", "Cy": "Ben"}
    assert restored.scores == scores  # the repeat doesn't score twice
    recap.assert_awaited_once()
    assert said.index(game.script.scoreboard(scores)) < said.index(game.script.play_again_prompt())
    pair.assert_not_awaited()  # "play again?" was answered no


@needs_game
async def test_a_finished_reveal_is_not_repeated_after_a_restart():
    state, _ = counted_then_restarted()
    call = AsyncMock()
    call.receive.side_effect = script(state)
    await play(state, call, AsyncMock(return_value=[]), AsyncMock())
    assert state.revealed
    restored = game.Game.from_dict(state.to_dict())  # the host died after the reveal
    call = AsyncMock()
    call.receive.side_effect = script(restored)

    async def words(g, c, a):
        await a(lambda x: x.close_confirmations())
    pair = AsyncMock(return_value=game.WordPair("Tea", "Coffee", "Drinks"))
    result = await host_session(restored, call, pick_pair=pair, deliver_words=words,
                                questions=AsyncMock(return_value=[]), sleep=AsyncMock())

    assert game.script.back_for_reveal() not in said_by(call)
    pair.assert_awaited_once()  # straight on to the next game
    assert result.game_number == 2


@needs_game
async def test_a_restart_during_the_reveal_still_repeats_it():
    state, _ = counted_then_restarted()
    call = AsyncMock()

    async def say(text):
        if text.startswith("Scores"):
            raise ConnectionError("the host died mid-reveal")
    call.say.side_effect = say
    with pytest.raises(ConnectionError):
        await play(state, call, AsyncMock(return_value=[]), AsyncMock())
    assert game.Game.from_dict(state.to_dict()).reveal_pending


# ---- how long check-in lasts (CHE-27) ----------------------------------------


@needs_game
@pytest.mark.parametrize(("joins", "ends"), [
    ([(1, "Ana"), (2, "Ben"), (3, "Cy")], 20),  # a new player may still be typing
    ([(1, "Ana"), (2, "Ben"), (18, "Cy")], 28),  # 10 s after the last one
    ([(1, "Ana"), (2, "Ben"), (3, "Cy"), (19, "Di"), (28, "Eve"), (37, "Fay")], 45),  # the cap
    ([(i + 1, f"P{i}") for i in range(8)], 8),  # full: nobody else can join
])
async def test_check_in_ends_once_nobody_new_is_joining(joins, ends):
    state, spent = game.Game(), []
    inner = joining(state, list(joins))

    async def sleep(seconds):
        spent.append(seconds)
        await inner(seconds)
    assert await welcome(state, AsyncMock(), checkin=True, sleep=sleep)
    assert abs(sum(spent) - ends) <= 1
    assert len(state.players) == len(joins)


@needs_game
async def test_a_hang_up_during_the_goodbye_does_not_wait_for_the_winner_card(monkeypatch):
    import facetime.camera

    goodbye, card = asyncio.Event(), []

    async def show(room, result):
        try:
            await forever()
        finally:
            card.append("stopped")
    monkeypatch.setattr(facetime.camera, "show_winner", show)
    state = game.Game(format=game.QUICK)
    call = AsyncMock()
    call.receive.side_effect = script(state)

    async def say(text):
        if text == game.script.call_back(recap=False):
            await asyncio.sleep(0)
            goodbye.set()
            await forever()
    call.say.side_effect = say

    async def words(g, c, a):
        await a(lambda x: x.close_confirmations())
    host = asyncio.ensure_future(host_session(
        state, call, pick_pair=AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum")),
        deliver_words=words, room=object(), sleep=AsyncMock()))
    await asyncio.wait_for(goodbye.wait(), 5)
    host.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(host, 1)
    await asyncio.sleep(0)
    assert card == ["stopped"]


# ---- 15-minute calls: another game only if it fits (CHE-32) -----------------


def timed_session(state, minutes_per_game, again="play again"):
    """A full game whose every deal moves a fake clock on by `minutes_per_game`."""
    now = [0.0]
    call = AsyncMock()
    base = script(state, again)
    call.receive.side_effect = (  # "yes" confirms the roster in the lobby
        lambda p, k, s: "yes" if k == "again" and state.phase == game.Phase.LOBBY else base(p, k, s))

    async def words(g, c, a):
        now[0] += minutes_per_game * 60
        await a(lambda x: x.close_confirmations())
    pair = AsyncMock(return_value=game.WordPair("Candy", "Mint", "Gum"))
    return call, words, pair, lambda: now[0]


def needed(state):
    from facetime.host import CALL_MARGIN
    return state.format.worst_case_seconds(len(state.players)) + CALL_MARGIN


@needs_game
async def test_with_time_left_for_another_game_the_host_offers_one():
    state = lobby("Ana", "Ben", "Cy")
    call, words, pair, clock = timed_session(state, 5, again="no")
    await host_session(state, call, pick_pair=pair, deliver_words=words, recap=AsyncMock(),
                       sleep=AsyncMock(), call_limit=900, clock=clock)
    said = [c.args[0] for c in call.say.await_args_list]
    assert 900 - 5 * 60 >= needed(state)
    assert game.script.play_again_prompt() in said and said[-1] == game.script.goodbye()


@needs_game
async def test_when_another_game_would_be_cut_off_the_host_says_call_back():
    state = lobby("Ana", "Ben", "Cy")
    call, words, pair, clock = timed_session(state, 9)
    result = await host_session(state, call, pick_pair=pair, deliver_words=words,
                                recap=AsyncMock(), sleep=AsyncMock(), call_limit=900, clock=clock)
    said = [c.args[0] for c in call.say.await_args_list]
    assert 900 - 9 * 60 < needed(state)
    assert game.script.play_again_prompt() not in said
    assert said[-1] == game.script.call_back(recap=True)
    assert state.phase == game.Phase.ENDED and result.game_number == 1 and pair.await_count == 1


@needs_game
async def test_games_continue_only_while_the_next_one_fits():
    state = lobby("Ana", "Ben", "Cy")
    call, words, pair, clock = timed_session(state, 4)  # the group always wants more
    result = await host_session(state, call, pick_pair=pair, deliver_words=words,
                                recap=AsyncMock(), sleep=AsyncMock(), call_limit=900, clock=clock)
    said = [c.args[0] for c in call.say.await_args_list]
    # After 4 minutes another game fits; after 8 it doesn't.
    assert 900 - 4 * 60 >= needed(state) > 900 - 8 * 60
    assert result.game_number == 2 and said.count(game.script.play_again_prompt()) == 1
    assert said[-1] == game.script.call_back(recap=True)


@needs_game
async def test_more_players_need_more_time_for_another_game():
    small, big = lobby("Ana", "Ben", "Cy"), lobby(*"Ana Ben Cy Dee Eli Fay Gus Hal".split())
    assert needed(big) > needed(small)
    for state, minutes, offered in ((small, 6, True), (big, 6, False)):
        call, words, pair, clock = timed_session(state, minutes, again="no")
        await host_session(state, call, pick_pair=pair, deliver_words=words, recap=AsyncMock(),
                           sleep=AsyncMock(), call_limit=900, clock=clock)
        said = [c.args[0] for c in call.say.await_args_list]
        assert (game.script.play_again_prompt() in said) is offered


@needs_game
async def test_without_a_call_limit_the_host_always_offers_another_game():
    state = lobby("Ana", "Ben", "Cy")
    call, words, pair, clock = timed_session(state, 60, again="no")  # an hour-long game
    await host_session(state, call, pick_pair=pair, deliver_words=words, recap=AsyncMock(),
                       sleep=AsyncMock(), clock=clock)
    assert game.script.play_again_prompt() in [c.args[0] for c in call.say.await_args_list]


# ---- pacing (CHE-41) -----------------------------------------------------------


@needs_game
async def test_the_host_talks_while_the_questions_are_written_and_answers_back_once():
    state = game.Game()
    for name in ("Ana", "Ben", "Cy"):
        state.add_player(name)
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    state.close_confirmations()
    order, events = list(state.order), []

    async def questions(g):
        events.append("drafting")
        await asyncio.sleep(0.01)
        events.append("drafted")
        return [{"player": p, "question": f"{p}, why?"} for p in order[:2]]

    async def say(text):
        events.append(text)
        await asyncio.sleep(0)
    call = AsyncMock()
    call.say.side_effect = say
    call.receive.side_effect = script(state)
    await play(state, call, questions, AsyncMock())

    reaction = events.index(game.script.clues_heard(1, game.script.variety(state.pair)))
    assert events[reaction - 1] == "drafting" or events[reaction + 1] == "drafting"
    assert reaction < events.index("drafted") < events.index(f"{order[0]}, why?")
    assert events.count(game.script.comeback(1, game.script.variety(state.pair))) == 1
    assert events.index(game.script.comeback(1, game.script.variety(state.pair))) > events.index(f"{order[1]}, why?")


@needs_game
async def test_no_comeback_for_a_player_the_host_did_not_hear():
    state = game.Game()
    for name in ("Ana", "Ben", "Cy"):
        state.add_player(name)
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    state.close_confirmations()
    heard = script(state)

    async def receive(player, kind, source):
        return None if kind == "explanation" else heard(player, kind, source)
    call = AsyncMock()
    call.receive.side_effect = receive
    ask_first = AsyncMock(side_effect=lambda g: [{"player": g.order[0], "question": "Why?"}])
    await play(state, call, ask_first, AsyncMock())
    assert game.script.comeback(1, game.script.variety(state.pair)) not in [c.args[0] for c in call.say.await_args_list]


@needs_game
async def test_the_early_story_does_not_close_the_voting_or_count_as_a_result():
    from facetime.host import story_so_far

    state = game.Game()
    for name in ("Ana", "Ben", "Cy"):
        state.add_player(name)
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    state.close_confirmations()
    while state.current_speaker:
        state.record_clue(state.current_speaker, "sweet")
    state.end_interrogation()
    state.hear_decision(game.Choice.VOTE)  # guess: a tie or silence means another round
    state.close_decision()
    state.end_discussion()
    before = state.to_dict()

    early = story_so_far(state)

    assert early.impostor == state.impostor and len(early.clues) == 3
    assert state.to_dict() == before and state.phase == game.Phase.VOTING


@needs_game
async def test_no_story_when_the_impostor_leaves_during_the_vote():
    state = game.Game()
    for name in ("Ana", "Ben", "Cy", "Di"):
        state.add_player(name)
    state.start_game(game.WordPair("Candy", "Mint", "Gum"))
    state.close_confirmations()
    call = AsyncMock()
    call.receive.side_effect = script(state)

    async def sleep(seconds):
        await asyncio.sleep(0)
        if state.phase == game.Phase.VOTING:
            state.remove_player(state.impostor)
    result = await play(state, call, AsyncMock(return_value=[]), sleep,
                        story=AsyncMock(return_value="A story."), text_votes=True)
    said = [c.args[0] for c in call.say.await_args_list]
    assert result.outcome == game.Outcome.IMPOSTOR_LEFT
    assert "A story." not in said and any("left the call" in line for line in said)


# ---- breaking a tie by text (CHE-40) ------------------------------------------


def in_tiebreak():
    """Everyone has one vote each."""
    state = in_voting()
    for voter, target in (("Ana", "Ben"), ("Ben", "Cy"), ("Cy", "Ana")):
        state.record_vote(voter, target)
    assert state.phase == game.Phase.TIEBREAK
    return state


def picking(state, at):
    """A sleep that records texted picks at set moments, once there is a tie."""
    clock = {"now": 0.0}

    async def sleep(seconds):
        if state.phase != game.Phase.TIEBREAK:
            return
        clock["now"] += seconds
        for moment, player, pick in list(at):
            if moment <= clock["now"]:
                at.remove((moment, player, pick))
                state.record_pick(player, pick)
    sleep.clock = clock
    return sleep


@needs_game
async def test_a_tie_is_settled_as_soon_as_most_have_texted_the_same_name():
    state, call = in_voting(), AsyncMock()
    state.record_vote("Ana", "Ben")
    state.record_vote("Ben", "Cy")

    picks = picking(state, [(6, "Ana", "Cy"), (8, "Ben", "Cy")])

    async def sleep(seconds):
        if state.phase == game.Phase.VOTING:
            state.record_vote("Cy", "Ana")
        else:
            await picks(seconds)

    result = await play(state, call, sleep=sleep, text_votes=True)

    said = said_by(call)
    start = said.index(game.script.votes_in())
    assert said[start + 1:start + 3] == [game.script.tie_start(state.tied),
                                         "Okay, so it's Cy."]
    assert picks.clock["now"] == 8  # no waiting once they agree
    assert result.accused == ["Cy"] and len(result.tied) == 3
    call.receive.assert_not_awaited()


@needs_game
async def test_without_agreement_the_tie_ends_after_thirty_seconds_with_one_warning():
    state, call = in_tiebreak(), AsyncMock()  # also what a restart mid-tiebreak looks like
    sleep = picking(state, [(3, "Ana", "Cy")])

    result = await play(state, call, sleep=sleep, text_votes=True)

    said = said_by(call)
    assert said[:3] == [game.script.tie_start(list(state.order)), game.script.tie_warning(10),
                        "Time's up, and you couldn't agree on anyone."]
    assert sleep.clock["now"] == game.TIEBREAK_SECONDS
    assert result.outcome == game.Outcome.IMPOSTOR_WINS and len(result.accused) == 3


@needs_game
async def test_without_texting_a_tie_stands():
    state, call = in_tiebreak(), AsyncMock()
    result = await play(state, call, sleep=AsyncMock())
    assert result.outcome == game.Outcome.IMPOSTOR_WINS
    assert not any("agree" in line for line in said_by(call))


@needs_game
async def test_the_impostor_leaving_mid_tiebreak_skips_the_groups_pick():
    state, call = in_tiebreak(), AsyncMock()

    async def sleep(seconds):
        if state.phase == game.Phase.TIEBREAK:
            state.remove_player(state.impostor)
    result = await play(state, call, sleep=sleep, text_votes=True)
    assert result.outcome == game.Outcome.IMPOSTOR_LEFT
    assert not any(line.startswith(("Okay, so it's", "Time's up")) for line in said_by(call))


@needs_game
async def test_the_early_story_copes_with_a_vote_that_is_tied_so_far():
    from facetime.host import story_so_far

    state = in_voting()
    state.record_vote("Ana", "Ben")
    state.record_vote("Ben", "Ana")
    assert story_so_far(state).clues == state.clues
    assert state.phase == game.Phase.VOTING


# ---- the vote cards (CHE-76) -------------------------------------------------


@needs_game
async def test_the_vote_cards_go_out_while_the_host_asks():
    state, call, order = in_voting(), AsyncMock(), []

    async def ballot():
        order.append("cards")

    async def say(text):
        await asyncio.sleep(0)
        order.append(text)
    call.say.side_effect = say
    sleep = texting(state, [(1, "Ana", "Ben"), (1, "Ben", "Ana"), (1, "Cy", "Ben")])

    await play(state, call, sleep=sleep, text_votes=True, ballot=ballot)

    assert order[:2] == ["cards", game.script.vote_by_text()] and order.count("cards") == 1


@needs_game
@pytest.mark.parametrize("trouble", ["breaks", "hangs"])
async def test_vote_cards_that_go_wrong_never_hold_up_the_vote(trouble):
    state, call = in_voting(), AsyncMock()

    async def ballot():
        if trouble == "breaks":
            raise RuntimeError("no")
        await asyncio.Event().wait()
    sleep = texting(state, [(1, "Ana", "Ben"), (1, "Ben", "Ana"), (1, "Cy", "Ben")])

    result = await asyncio.wait_for(
        play(state, call, sleep=sleep, text_votes=True, ballot=ballot), 5)

    assert result.votes == {"Ana": "Ben", "Ben": "Ana", "Cy": "Ben"}
