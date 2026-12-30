"""The CHE-22 group call probe must not print anything private."""
import json

import pytest

from tools.group_call_probe import hide_numbers, phone, shape


@pytest.mark.parametrize("typed", ["2125550100", "(212) 555-0100", "+1 212 555 0100", "12125550100"])
def test_phone_accepts_common_ways_to_type_a_number(typed):
    assert phone(typed) == "+12125550100"


@pytest.mark.parametrize("typed", ["", "123", "0125550100", "442071234567", "ana@example.com"])
def test_phone_rejects_anything_else(typed):
    assert phone(typed) is None


def test_shape_keeps_the_structure_and_hides_the_rest():
    message = {
        "type": "roster", "version": 1, "observed_at_ms": 1798581000176,
        "participants": [{"id": "p1", "handle": "•••0100", "joined": True, "count": 2125550100}],
        "Ana": {"state": "Ana"}, "active_speaker_id": None,
    }
    assert shape(message) == {
        "type": "roster", "version": 1, "observed_at_ms": 1798581000176,
        "participants": [{"id": "p1", "handle": "<text>", "joined": True, "count": "<number>"}],
        "<hidden>": {"state": "<text>"}, "active_speaker_id": None,
    }
    assert "0100" not in json.dumps(shape(message)) and "Ana" not in json.dumps(shape(message))


def test_hide_numbers():
    assert hide_numbers("Verify +1 (212) 555-0100 first") == "Verify <number>first"
