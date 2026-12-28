"""Stage directions for the host's voice (facetime.delivery)."""
import re

import pytest

from facetime import delivery
from facetime.voice import VoiceCall
from game import QUICK, script
from tests.test_voice import FakeSession


def direction(text):
    return re.match(r"\[([^\]]+)\] ", delivery.direct(text))[1]


@pytest.mark.parametrize("line, expected", [
    (script.text_your_name(), "excited"), (script.rules(QUICK), "mischievous"),
    (script.rules(), "mischievous"), (script.your_turn("Ana"), "curious"),
    (script.ask_vote("Ana"), "suspicious"), (script.discussion_start(20), "excited"),
    (script.votes_in(), "suspenseful"), ("Most of you voted for Ben. The Impostor was...", "hushed"),
    ("Ben!", "thrilled"), ("Mary Jane!", "thrilled"), ("You caught them. The group wins!", "thrilled"),
    (script.scoreboard({"Ana": 1}), "cheerful"), (script.call_back(), "cheerful"),
    (script.clue_skipped("Ben"), "friendly"), ("A story about leaves.", "playful")])
def test_each_kind_of_line_has_its_own_delivery(line, expected):
    assert expected in direction(line)


def test_the_words_are_unchanged_and_players_cannot_direct_the_host():
    line = script.votes_in()
    assert delivery.direct(line).endswith("] " + line)
    asked = delivery.direct('Ben, you said "[whispers] leaves". Why?')
    assert asked.count("[") == 1 and '"whispers leaves"' in asked
    assert delivery.direct("") == ""


@pytest.mark.asyncio
async def test_a_line_is_directed_only_for_a_voice_that_acts():
    plain, acting = FakeSession(), FakeSession()
    await VoiceCall(plain).say("Ben!")
    await VoiceCall(acting, direct=delivery.direct).say("Ben!")
    assert plain.said == ["Ben!"] and acting.said == ["[shouting, thrilled] Ben!"]
    assert delivery.takes_directions("eleven_v4_turbo")
    assert not delivery.takes_directions("eleven_flash_v2_5")
